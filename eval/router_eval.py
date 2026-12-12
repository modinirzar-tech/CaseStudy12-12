"""Router evaluation: always-cheap vs always-strong vs routed, same queries, same V2 pipeline.
Reports quality (judge groundedness / hallucination / keyword correctness), latency, cost, route mix, routing agreement.
Usage: python eval/router_eval.py [--split all]"""
import argparse, json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from eval.common import *  # noqa
from src import pipeline, llm

ap = argparse.ArgumentParser(); ap.add_argument("--split", default="all"); ap.add_argument("--version", default="v2"); a = ap.parse_args()
items = [i for i in load_golden(a.split) if i["answerable"] and i["expected_status"] is None]
pipeline.warmup()
judge = None
if llm.mode() == "gateway":
    from eval.judge import Judge
    judge = Judge()
pol = {}
for name, force in (("always_cheap", "cheap"), ("always_strong", "strong"), ("routed", None)):
    rows = []
    for it in items:
        o = pipeline.run(it["query"], it["role"], it["product"], it["version"], pipeline_version=a.version, source="eval", force_route=force)
        d = o["draft"].lower(); ab = o["status"] in ("insufficient_evidence", "needs_clarification")
        r = {"cost": o["cost_usd"], "lat": o["latency_ms"] / 1000, "abstained": ab, "correct": (all(k in d for k in it["required_keywords"]) if not ab else False),
             "tier": o["route"].get("tier"), "rule": o["route"].get("rule"), "expected": it["expected_route"], "cascade": bool(o["route"].get("cascade"))}
        if judge and not ab:
            aud = [s for s in judge.audit_draft(o["draft"], o["sources"]) if s.get("factual") and s["judged"]]
            r["fact"], r["sup"] = len(aud), sum(bool(s.get("supported")) for s in aud)
        rows.append(r)
    ans = [r for r in rows if not r["abstained"]]
    fact = sum(r.get("fact", 0) for r in ans); sup = sum(r.get("sup", 0) for r in ans)
    bad = sum(1 for r in ans if r.get("fact") and r["sup"] < r["fact"])
    pol[name] = {"n": len(rows), "keyword_correct": round(sum(r["correct"] for r in rows) / len(rows), 3),
                 "groundedness_judge": round(sup / fact, 3) if fact else None, "hallucination_judge": round(bad / len(ans), 3) if ans else None,
                 "mean_latency_s": round(float(np.mean([r["lat"] for r in rows])), 2), "p95_latency_s": round(float(np.percentile([r["lat"] for r in rows], 95)), 2),
                 "cost_usd_total": round(sum(r["cost"] for r in rows), 5), "cost_per_query_usd": round(sum(r["cost"] for r in rows) / len(rows), 6),
                 "pct_to_cheap": round(sum(r["tier"] == "cheap" for r in rows) / len(rows), 3), "cascades": sum(r["cascade"] for r in rows)}
    if name == "routed":
        pol[name]["routing_agreement_with_labels"] = round(sum(r["tier"] == r["expected"] for r in rows) / len(rows), 3)
        pol[name]["rule_hits"] = {k: sum(r["rule"] == k for r in rows) for k in sorted({r["rule"] for r in rows})}
    print(name, pol[name])
ac, ast_, rt = pol["always_cheap"], pol["always_strong"], pol["routed"]
note = (f"N={len(items)} answerable queries, version {a.version}, llm_mode={llm.mode()}. Routed vs always-strong: cost ratio "
        f"{rt['cost_usd_total'] / ast_['cost_usd_total']:.2f}x" if ast_["cost_usd_total"] else "")
(ROOT / "eval" / "results").mkdir(exist_ok=True)
(ROOT / "eval" / "results" / "router_eval.json").write_text(json.dumps({"policies": pol, "note": note, "ran_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "simulation": llm.mode() != "gateway"}, indent=2))
print(note)
