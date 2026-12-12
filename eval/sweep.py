"""Hyperparameter + answerability-gate calibration on the CALIBRATION split only (retrieval level; no LLM calls).
Outputs eval/sweeps/*.csv|html + calibration.json; --apply writes the chosen values into configs/*.yaml.
Objective (brief s2): minimise unsupported-answer rate subject to false-abstention <= 0.15; tie-break recall@5 then precision.
Usage: python eval/sweep.py [--apply]"""
import argparse, itertools, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np, pandas as pd, yaml
from eval.common import *  # noqa
from src import pipeline

OUT = ROOT / "eval" / "sweeps"; OUT.mkdir(exist_ok=True, parents=True)
MAX_FA = 0.15


def evaluate(cfg, items):
    """Run the real retrieval for each item. Returns summary incl. gate behaviour."""
    ans = [i for i in items if i["answerable"] and i["gold_phrases"]]
    una = [i for i in items if (not i["answerable"]) and i["expected_status"] is None]
    rows, fa, ua = [], 0, 0
    for it in ans:
        res = run_retrieval(it, cfg)
        fa += (len(res.hits) == 0); rows.append(retrieval_metrics(res.hits, it))
    for it in una:
        ua += (len(run_retrieval(it, cfg).hits) > 0)
    return {"recall@5": macro(r["recall"] for r in rows), "precision@5": macro(r["precision"] for r in rows), "mrr": macro(r["mrr"] for r in rows),
            "doc_recall@5": macro(r["doc_recall"] for r in rows), "false_abstention": round(fa / max(1, len(ans)), 3),
            "unsupported_answer_rate": round(ua / max(1, len(una)), 3), "n_answerable": len(ans), "n_must_abstain": len(una)}


def pick(rows):
    ok = [r for r in rows if r["false_abstention"] <= MAX_FA]
    pool = ok or rows
    return sorted(pool, key=lambda r: (r["unsupported_answer_rate"], -(r["recall@5"] or 0), -(r["precision@5"] or 0), r["false_abstention"]))[0]


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--apply", action="store_true"); a = ap.parse_args()
    pipeline.warmup()
    items = load_golden("calib")
    print(f"calibration items: {len(items)}")
    v1, v2 = version_config("v1"), version_config("v2")
    out = {}
    # ---------------- V1: cosine cutoff
    rows = []
    for c in [0.55, 0.60, 0.65, 0.68, 0.70, 0.72, 0.74, 0.76, 0.78, 0.80, 0.82]:
        rows.append({"cutoff": c, **evaluate(with_overrides(v1, cutoff=c), items)})
    pd.DataFrame(rows).to_csv(OUT / "threshold_v1.csv", index=False); best1 = pick(rows); out["v1"] = best1; print("V1 best", best1)
    # ---------------- V2: joint (rerank cutoff, authority bonus for manuals, dense gate)
    rows = []
    for cr, bm, dg in itertools.product([-2, 0, 1, 2, 3, 4, 5, 6], [0.0, 2.0, 4.0], [0.74, 0.78, 0.82, 0.86, 9.0]):
        cfg = with_overrides(v2, cutoff=cr, dense_gate=dg, authority_bonus={"manual": bm, "release_notes": bm, "wiki": bm / 3, "ticket": 0.0})
        rows.append({"cutoff": cr, "manual_bonus": bm, "dense_gate": dg, **evaluate(cfg, items)})
    df = pd.DataFrame(rows); df.to_csv(OUT / "threshold_v2_grid.csv", index=False)
    best2 = pick(rows); out["v2"] = best2; print("V2 best", best2)
    bonus = {"manual": best2["manual_bonus"], "release_notes": best2["manual_bonus"], "wiki": best2["manual_bonus"] / 3, "ticket": 0.0}
    base2 = with_overrides(v2, cutoff=best2["cutoff"], dense_gate=best2["dense_gate"], authority_bonus=bonus)
    base1 = with_overrides(v1, cutoff=best1["cutoff"])
    # ---------------- one-factor-at-a-time hyperparameter sweeps around the calibrated configs
    hp = []
    def sweep(base, param, values):
        for v in values:
            m = evaluate(with_overrides(base, **{param: v}), items); hp.append({"version": base["version"], "param": param, "value": v, **m}); print(base["version"], param, v, m["recall@5"], m["precision@5"], m["false_abstention"], m["unsupported_answer_rate"])
    sweep(base2, "dense_top_k", [5, 8, 12, 20]); sweep(base2, "bm25_top_k", [8, 12, 20]); sweep(base2, "rrf_k", [30, 60, 90])
    sweep(base2, "rerank_candidates", [8, 12, 20]); sweep(base2, "final_k", [3, 5, 7]); sweep(base1, "dense_top_k", [3, 5, 8, 12])
    pd.DataFrame(hp).to_csv(OUT / "hyperparameter_sweeps.csv", index=False)
    (OUT / "calibration.json").write_text(json.dumps({"v1": best1, "v2": best2, "objective": f"min unsupported-answer rate s.t. false abstention <= {MAX_FA}; tie: recall@5, precision@5", "split": "calibration"}, indent=2))
    if a.apply:
        c = yaml.safe_load(open(ROOT / "configs/v1.yaml")); c["retrieval"]["cutoff"] = best1["cutoff"]; yaml.safe_dump(c, open(ROOT / "configs/v1.yaml", "w"), sort_keys=False)
        for f in ("configs/v2.yaml", "configs/v2-bad.yaml"):
            c = yaml.safe_load(open(ROOT / f)); c["retrieval"].update(cutoff=best2["cutoff"], dense_gate=best2["dense_gate"], authority_bonus=bonus)
            yaml.safe_dump(c, open(ROOT / f, "w"), sort_keys=False)
        print("applied calibrated values to configs/v1.yaml, v2.yaml, v2-bad.yaml")


if __name__ == "__main__":
    main()
