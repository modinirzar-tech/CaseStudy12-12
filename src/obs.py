"""Observability: one trace per request (spans + attributes), events, metrics, health monitor, tracer.
Logs hold IDs, scores, timings, enums. Never raw customer text, secrets or API keys."""
import json, re, threading, time, uuid
from collections import deque
from contextlib import contextmanager
from pathlib import Path
import numpy as np
from .config import LOGS, load_yaml

TRACES = LOGS / "traces.jsonl"
EVENTS = LOGS / "events.jsonl"
FEEDBACK = LOGS / "feedback.jsonl"
_lock = threading.Lock()
_SECRET = re.compile(r"(FAKE_TOKEN_\w+|sk-[A-Za-z0-9_\-]{10,}|CANARY-[0-9A-F]{4})")


def _redact(o):
    if isinstance(o, str):
        return _SECRET.sub("[REDACTED]", o)
    if isinstance(o, dict):
        return {k: _redact(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_redact(v) for v in o]
    return o


def _append(path: Path, rec: dict):
    LOGS.mkdir(exist_ok=True, parents=True)
    with _lock, open(path, "a") as f:
        f.write(json.dumps(_redact(rec), default=str) + "\n")


def event(kind: str, **fields):
    rec = {"ts": time.time(), "event": kind, **fields}
    _append(EVENTS, rec)
    return rec


def read_jsonl(path: Path, last: int | None = None):
    if not path.exists():
        return []
    lines = path.read_text().splitlines()
    if last:
        lines = lines[-last:]
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except Exception:
            pass
    return out


class Trace:
    """Collects spans and attributes for one request."""
    def __init__(self, version: str, role: str, fault: str, bundle_hash: str = ""):
        self.id = uuid.uuid4().hex[:12]
        self.t0 = time.perf_counter()
        self.rec = {"trace_id": self.id, "ts": time.time(), "version": version, "role": role, "fault_mode": fault,
                    "bundle_hash": bundle_hash, "spans": [], "attrs": {}, "fallbacks": [], "route": {}, "llm_attempts": []}

    @contextmanager
    def span(self, name: str, **attrs):
        s = {"name": name, "start_ms": round((time.perf_counter() - self.t0) * 1000, 1), "status": "ok", **attrs}
        t = time.perf_counter()
        try:
            yield s
        except Exception as e:
            s["status"] = "error"; s["error"] = type(e).__name__
            raise
        finally:
            s["duration_ms"] = round((time.perf_counter() - t) * 1000, 1)
            self.rec["spans"].append(s)

    def set(self, **kw):
        self.rec["attrs"].update(kw)

    def fallback(self, level: str, frm: str, to: str, cause: str):
        self.rec["fallbacks"].append({"event": level, "from": frm, "to": to, "cause": cause})
        event(level, trace_id=self.id, version=self.rec["version"], **{"from": frm, "to": to, "cause": cause})

    def finish(self, status: str):
        self.rec["status"] = status
        self.rec["latency_ms"] = round((time.perf_counter() - self.t0) * 1000, 1)
        _append(TRACES, self.rec)
        return self.rec


# ------------------------------------------------------------------ metrics
def traces_df(last: int | None = None, version: str | None = None):
    import pandas as pd
    rows = []
    for r in read_jsonl(TRACES, last):
        a = r.get("attrs", {})
        rt = r.get("route", {})
        rows.append({
            "trace_id": r["trace_id"], "ts": r["ts"], "version": r["version"], "role": r.get("role"),
            "fault_mode": r.get("fault_mode"), "status": r.get("status"), "latency_ms": r.get("latency_ms", 0),
            "n_fallbacks": len(r.get("fallbacks", [])), "fallbacks": [f["event"] for f in r.get("fallbacks", [])],
            "route_model": rt.get("model"), "route_rule": rt.get("rule"), "cost_usd": a.get("cost_usd", 0.0),
            "verifier_pass": a.get("verifier_pass_rate"), "guard_blocks": a.get("guard_blocks", 0),
            "n_chunks": a.get("n_chunks", 0), "confidence": a.get("confidence"), "cascade": a.get("cascade", False),
            "simulation": a.get("simulation", False), "source": a.get("source", "app"),
            "spans": {s["name"]: s.get("duration_ms", 0) for s in r.get("spans", [])},
        })
    df = pd.DataFrame(rows)
    if version and not df.empty:
        df = df[df.version == version]
    return df


def p95(xs):
    xs = [x for x in xs if x is not None]
    return float(np.percentile(xs, 95)) if xs else 0.0


def summarize(df):
    if df.empty:
        return {}
    return {
        "n": int(len(df)), "p50_ms": float(np.percentile(df.latency_ms, 50)), "p95_ms": p95(df.latency_ms),
        "fallback_rate": float((df.n_fallbacks > 0).mean()),
        "abstain_rate": float(df.status.isin(["insufficient_evidence", "needs_clarification"]).mean()),
        "conflict_rate": float((df.status == "conflict").mean()),
        "verifier_pass": float(df.verifier_pass.dropna().mean()) if df.verifier_pass.notna().any() else None,
        "cost_usd": float(df.cost_usd.sum()),
    }


# ------------------------------------------------------------------ health monitor
class Health:
    """Rolling-window monitor over the ACTIVE version's recent live traffic. Breach => auto-rollback (see versioning)."""
    def __init__(self):
        self.cfg = load_yaml("health.yaml")

    def evaluate(self, version: str, since_ts: float = 0.0):
        df = traces_df(last=400)
        if df.empty:
            return {"state": "unknown", "n": 0, "breaches": []}
        df = df[(df.version == version) & (df.ts > since_ts) & (df.source == "app")].tail(self.cfg["window"])
        n = len(df)
        if n < self.cfg["min_samples"]:
            return {"state": "green" if n else "unknown", "n": n, "breaches": [], "metrics": {}}
        m = {
            "verifier_pass": float(df.verifier_pass.dropna().mean()) if df.verifier_pass.notna().any() else 1.0,
            "fallback_rate": float((df.n_fallbacks > 0).mean()),
            "p95_s": p95(df.latency_ms) / 1000,
            "guard_blocks": int(df.guard_blocks.fillna(0).sum()),
            "empty_retrieval": int((df.n_chunks == 0).sum()),
        }
        c = self.cfg
        br = []
        if m["verifier_pass"] < c["verifier_pass_rate_min"]: br.append(("verifier_pass_rate", m["verifier_pass"], c["verifier_pass_rate_min"]))
        if m["fallback_rate"] > c["fallback_rate_max"]: br.append(("fallback_rate", m["fallback_rate"], c["fallback_rate_max"]))
        if m["p95_s"] > c["p95_latency_max_s"]: br.append(("p95_latency_s", m["p95_s"], c["p95_latency_max_s"]))
        if m["guard_blocks"] > c["guard_blocks_max"]: br.append(("guard_blocks", m["guard_blocks"], c["guard_blocks_max"]))
        if m["empty_retrieval"] >= c["empty_retrieval_max"]: br.append(("empty_retrieval", m["empty_retrieval"], c["empty_retrieval_max"]))
        state = "red" if br else ("amber" if m["fallback_rate"] > c["fallback_rate_max"] / 2 or m["p95_s"] > c["p95_latency_max_s"] * 0.75 else "green")
        return {"state": state, "n": n, "breaches": br, "metrics": m}
