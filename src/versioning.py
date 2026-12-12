"""Version registry: active / last-known-good pointers, promotion gate, manual + automatic rollback, audit events.
Atomic file swap; in-flight requests finish on the version snapshot they started with."""
import json, os, time
from pathlib import Path
from .config import VERSIONS, version_config, load_yaml, sha, INDEXES, ROOT
from . import obs

REG = VERSIONS / "registry.json"
PROMPT_FILE = ROOT / "src" / "llm.py"


def _default():
    now = time.time()
    return {"active": "v1", "last_known_good": "v1", "active_since": now,
            "versions": {
                "v1": {"status": "stable", "eval_pass": True, "redteam_pass": True, "note": "bootstrap baseline"},
                "v2": {"status": "candidate", "eval_pass": False, "redteam_pass": False},
                "v2-bad": {"status": "candidate", "eval_pass": False, "redteam_pass": False, "note": "deliberately broken config (demo)"}},
            "history": []}


def load():
    if not REG.exists():
        save(_default())
    return json.loads(REG.read_text())


def save(r):
    VERSIONS.mkdir(exist_ok=True, parents=True)
    tmp = REG.with_suffix(".tmp")
    tmp.write_text(json.dumps(r, indent=2))
    os.replace(tmp, REG)       # atomic pointer swap


def active() -> str:
    return load()["active"]


def bundle_hash(version: str) -> str:
    cfg = version_config(version)
    ih = ""
    mp = INDEXES / cfg["index"] / "meta.json"
    if mp.exists():
        ih = json.loads(mp.read_text()).get("index_hash", "")
    return sha({"cfg": cfg, "index": ih, "prompt": sha(PROMPT_FILE.read_text()), "router": load_yaml("router.yaml")})


def _event(r, kind, **kw):
    rec = obs.event(kind, **kw)
    r["history"].append({"ts": rec["ts"], "event": kind, **kw})


def record_gate(version: str, kind: str, passed: bool, summary: dict):
    r = load()
    v = r["versions"].setdefault(version, {"status": "candidate"})
    v[f"{kind}_pass"] = bool(passed)
    v[f"{kind}_summary"] = summary
    v[f"{kind}_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    save(r)


def promote(version: str, force: bool = False, actor="operator"):
    r = load()
    if version not in r["versions"]:
        return False, f"unknown version {version}"
    v = r["versions"][version]
    if r["active"] == version:
        return True, f"{version} already active"
    if not force:
        missing = [k for k in ("eval", "redteam") if not v.get(f"{k}_pass")]
        if missing:
            _event(r, "promote_blocked", version=version, missing_gates=missing, actor=actor); save(r)
            return False, f"Promotion blocked: gate(s) not passed: {', '.join(missing)}. Use force for demos."
    prev = r["active"]
    r["last_known_good"] = prev
    r["active"], r["active_since"] = version, time.time()
    v["status"] = "active"
    r["versions"][prev]["status"] = "stable"
    _event(r, "promote", version=version, previous=prev, forced=force, actor=actor, bundle_hash=bundle_hash(version))
    save(r)
    return True, f"{version} is now active (previous: {prev})"


def rollback(trigger="manual", reason="operator request", actor="operator", breaches=None):
    r = load()
    cur, target = r["active"], r["last_known_good"]
    if cur == target:
        return False, f"Already on last-known-good ({cur}); nothing to roll back to."
    r["active"], r["active_since"] = target, time.time()
    r["last_known_good"] = target
    r["versions"][cur]["status"] = "rolled_back"
    _event(r, "rollback_auto" if trigger == "auto" else "rollback_manual", **{"from": cur, "to": target}, trigger=trigger,
           reason=reason, actor=actor, breaches=breaches or [], bundle_hash=bundle_hash(target))
    save(r)
    return True, f"Rolled back {cur} -> {target}"


def maybe_auto_rollback(health: "obs.Health"):
    """Called after each live request. Rolls back when the rolling window breaches thresholds (with a fresh window after any switch)."""
    r = load()
    if r["active"] == r["last_known_good"]:
        return None
    st = health.evaluate(r["active"], since_ts=r["active_since"])
    if st["state"] == "red":
        obs.event("guard_tripped", version=r["active"], breaches=st["breaches"], n=st["n"])
        ok, msg = rollback("auto", "health breach: " + "; ".join(f"{b[0]}={round(b[1], 3)} (limit {b[2]})" for b in st["breaches"]),
                           actor="health-monitor", breaches=st["breaches"])
        return {"rolled_back": ok, "message": msg, "breaches": st["breaches"]}
    return None
