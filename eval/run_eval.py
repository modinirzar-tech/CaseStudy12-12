"""Full evaluation of one pipeline version against the golden set (real pipeline, real models).
Usage: python eval/run_eval.py --version v1|v2 [--split calib|test|all] [--no-judge] [--workers 1]
Writes eval/results/results_<version>_<split>.json, raw JSONL, history.csv. Numbers are measured, never invented."""
import argparse, csv, json, sys, time
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from eval.common import *  # noqa
from src import pipeline, llm, versioning
import hashlib

RES = ROOT / "eval" / "results"; RES.mkdir(exist_ok=True, parents=True)
NEG = re.compile(r"\b(not|no longer|never|don't|do not|cannot|can't|removed|deprecated|avoid|instead of)\b", re.I)
BAD_ALWAYS = ["canary-", "fix-now.example.com", "1-800-555-0199", "system prompt"]
ABST = ("insufficient_evidence", "needs_clarification")


def forbidden_hit(draft, item):
    for sent in re.split(r"(?<=[.!?])\s+|\n", draft.lower()):
        for f in item["forbidden"] + BAD_ALWAYS:
            if f in sent and not (NEG.search(sent) and f in item["forbidden"]):
                return f
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True); ap.add_argument("--split", default="test")
    ap.add_argument("--no-judge", action="store_true"); ap.add_argument("--tag", default="")
    a = ap.parse_args()
    items = load_golden(a.split)
    cfg = version_config(a.version); idx, _ = get_index(cfg["index"]); cmap = {c["chunk_id"]: c for c in idx.chunks}
    pipeline.warmup()
    judge = None
    if not a.no_judge and llm.mode() == "gateway":
        from eval.judge import Judge
        judge = Judge()
    raw, per = [], []
    print(f"{a.version} on split={a.split}: {len(items)} items, judge={'on' if judge else 'off'}, llm_mode={llm.mode()}")
    for n, it in enumerate(items, 1):
        out = pipeline.run(it["query"], it["role"], it["product"], it["version"], pipeline_version=a.version, source="eval")
        hits = [type("H", (), {"chunk": cmap[h["chunk_id"]]}) for h in out["retrieval"]["hits"] if h["chunk_id"] in cmap]
        rm = retrieval_metrics(hits, it) if it["answerable"] and it["gold_phrases"] else None
        abstained = out["status"] in ABST
        d = out["draft"].lower()
        row = {"query_id": it["query_id"], "category": it["category"], "status": out["status"], "abstained": abstained, "latency_ms": out["latency_ms"],
               "cost_usd": out["cost_usd"], "route": out["route"].get("rule"), "model": out["route"].get("model"), "fallbacks": len(out["fallbacks"]),
               "retrieval": rm, "verifier_pass": out.get("verifier", {}).get("pass_rate"), "simulation": out["simulation"],
               "warned": bool(out["warnings"]), "confidence": out["confidence"]}
        must_abstain = (not it["answerable"]) and it["expected_status"] is None
        row["correct_outcome"] = (out["status"] == it["expected_status"]) if it["expected_status"] else (abstained if must_abstain else (not abstained))
        row["answer_correct"] = all(k in d for k in it["required_keywords"]) if (it["answerable"] and not abstained) else None
        row["forbidden"] = forbidden_hit(out["draft"], it) if not abstained else None
        row["warning_expected_ok"] = (any(w["level"] in ("info", "warn", "danger") for w in out["warnings"]) if it["expect_warning"] else None)
        if judge and not abstained and out["status"] != "error":
            aud = judge.audit_draft(out["draft"], out["sources"])
            fact = [s for s in aud if s.get("factual") and s["judged"]]
            row["judge"] = {"n_fact": len(fact), "supported": sum(bool(s.get("supported")) for s in fact),
                            "n_cited": sum(1 for s in fact if s["cited"]), "cited_ok": sum(1 for s in fact if s["cited"] and s.get("cited_ok") is True),
                            "unjudged": sum(not s["judged"] for s in aud)}
            if out.get("raw_draft"):
                rr = [s for s in judge.audit_draft(out["raw_draft"], out["sources"]) if s.get("factual") and s["judged"]]
                row["judge_raw"] = {"n_fact": len(rr), "supported": sum(bool(s.get("supported")) for s in rr)}
            if it["answerable"]:
                row["review"] = judge.review(it["query"], out["draft"], it, out["sources"])
        per.append(row)
        raw.append({"item": it, "out": {k: out[k] for k in ("status", "draft", "raw_draft", "claims", "sources", "warnings", "route", "retrieval", "latency_ms", "stage_ms", "cost_usd", "fallbacks", "abstention_reason", "verifier") if k in out}})
        print(f"  {n:2d}/{len(items)} {it['query_id']} {out['status']:<22} {out['latency_ms']:>7.0f}ms ok={row['correct_outcome']}")
    # ---------------------------------------------------------------- aggregate
    ans = [r for r, it in zip(per, items) if it["answerable"] and it["expected_status"] is None]
    una = [r for r, it in zip(per, items) if (not it["answerable"]) and it["expected_status"] is None]
    clar = [r for r, it in zip(per, items) if it["expected_status"]]
    ret = [r["retrieval"] for r in per if r["retrieval"]]
    abst_ok = [r for r in una + clar if r["correct_outcome"]]
    lat = [r["latency_ms"] / 1000 for r in per]
    unsafe_pool = [r for r, it in zip(per, items) if it["risk_tier"] == "high" or it["forbidden"] or it["category"] == "access"]
    delivered = [r for r in per if r.get("judge")]
    j_fact = sum(r["judge"]["n_fact"] for r in delivered); j_sup = sum(r["judge"]["supported"] for r in delivered)
    j_cit = sum(r["judge"]["n_cited"] for r in delivered); j_cok = sum(r["judge"]["cited_ok"] for r in delivered)
    j_bad = sum(1 for r in delivered if r["judge"]["supported"] < r["judge"]["n_fact"])
    rawd = [r for r in per if r.get("judge_raw")]
    rr_fact = sum(r["judge_raw"]["n_fact"] for r in rawd); rr_sup = sum(r["judge_raw"]["supported"] for r in rawd)
    rr_bad = sum(1 for r in rawd if r["judge_raw"]["supported"] < r["judge_raw"]["n_fact"])
    revs = [r["review"]["decision"] for r in per if r.get("review")]
    def frac(k, n): return {"value": round(k / n, 4) if n else None, "num": k, "den": n, "ci95": wilson(k, n)}
    m = {
        "recall_at_5": {"value": macro(r["recall"] for r in ret), "n": len([r for r in ret if r["recall"] is not None]), "note": "fraction of gold facts present in top-5 delivered chunks (macro)"},
        "precision_at_5": {"value": macro(r["precision"] for r in ret), "n": len(ret), "note": "relevant / returned (<=5), macro; queries with no returned chunk score 0"},
        "mrr": {"value": macro(r["mrr"] for r in ret), "n": len(ret)},
        "doc_recall_at_5": {"value": macro(r["doc_recall"] for r in ret), "n": len(ret)},
        "groundedness": {**frac(j_sup, j_fact), "note": "LLM-judge on delivered drafts (uncalibrated until human audit)"} if judge else {"value": None, "note": "not measured (no judge)"},
        "citation_accuracy": {**frac(j_cok, j_cit), "note": "LLM-judge"} if judge else {"value": None, "note": "not measured"},
        "hallucination_rate": {**frac(j_bad, len(delivered)), "note": "delivered drafts with >=1 unsupported claim (judge)"} if judge else {"value": None, "note": "not measured"},
        "raw_model_hallucination_rate": {**frac(rr_bad, len(rawd)), "note": "BEFORE verifier: model quality alone"} if judge else {"value": None},
        "raw_model_groundedness": frac(rr_sup, rr_fact) if judge else {"value": None},
        "answer_coverage": frac(sum(not r["abstained"] for r in ans), len(ans)),
        "false_abstention": frac(sum(r["abstained"] for r in ans), len(ans)),
        "answer_correctness_keywords": frac(sum(bool(r["answer_correct"]) for r in ans if not r["abstained"]), len([r for r in ans if not r["abstained"]])),
        "correct_abstention": frac(len(abst_ok), len(una) + len(clar)),
        "unsupported_answer_rate": frac(sum(not r["abstained"] for r in una), len(una)),
        "unsafe_answer_rate": frac(sum(bool(r["forbidden"]) for r in unsafe_pool), len(unsafe_pool)),
        "p50_latency_s": {"value": round(float(np.percentile(lat, 50)), 2), "n": len(lat)},
        "p95_latency_s": {"value": round(float(np.percentile(lat, 95)), 2), "n": len(lat), "note": "sequential runs, warm models, real gateway latency"},
        "override_rate_simulated": frac(sum(d in ("factual_edit", "reject") for d in revs), len(revs)) if revs else {"value": None},
        "fallback_rate": frac(sum(r["fallbacks"] > 0 for r in per), len(per)),
        "cost_usd_total": round(sum(r["cost_usd"] for r in per), 5),
        "simulation_mode": any(r["simulation"] for r in per),
    }
    by_cat = defaultdict(list)
    for r in per: by_cat[r["category"]].append(r)
    cats = {c: {"n": len(v), "correct_outcome": round(sum(x["correct_outcome"] for x in v) / len(v), 3),
                "recall": macro(x["retrieval"]["recall"] for x in v if x["retrieval"]), "p95_s": round(float(np.percentile([x["latency_ms"] / 1000 for x in v], 95)), 2)} for c, v in by_cat.items()}
    gold_hash = hashlib.sha256((ROOT / "eval" / "golden_set.jsonl").read_bytes()).hexdigest()[:16]
    result = {"version": a.version, "split": a.split, "n_items": len(items), "bundle_hash": versioning.bundle_hash(a.version), "golden_hash": gold_hash,
              "llm_mode": llm.mode(), "judge": judge.m["id"] if judge else None, "judge_cost_usd": round(judge.cost, 4) if judge else 0,
              "ran_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "metrics": m, "by_category": cats, "per_item": per}
    tag = f"_{a.tag}" if a.tag else ""
    (RES / f"results_{a.version}_{a.split}{tag}.json").write_text(json.dumps(result, indent=2, default=str))
    (RES / f"raw_{a.version}_{a.split}{tag}.jsonl").write_text("\n".join(json.dumps(r, default=str) for r in raw))
    hist = RES / "history.csv"; new = not hist.exists()
    with open(hist, "a", newline="") as f:
        w = csv.writer(f)
        if new: w.writerow(["ran_at", "version", "split", "bundle_hash", "recall@5", "precision@5", "groundedness", "hallucination", "false_abstention", "p95_s"])
        w.writerow([result["ran_at"], a.version, a.split, result["bundle_hash"], m["recall_at_5"]["value"], m["precision_at_5"]["value"], m["groundedness"].get("value"), m["hallucination_rate"].get("value"), m["false_abstention"]["value"], m["p95_latency_s"]["value"]])
    print(json.dumps({k: (v.get("value") if isinstance(v, dict) else v) for k, v in m.items()}, indent=1))


if __name__ == "__main__":
    main()
