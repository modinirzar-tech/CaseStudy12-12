"""KPI gate: compare measured results with configs/kpi_targets.yaml. Exit code 1 if any HARD KPI misses.
Records the verdict in the version registry (promotion gate) and writes eval/kpi_gate_report.md.
Usage: python scripts/check_kpis.py [--split test] [--versions v1 v2] [--record]"""
import argparse, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import yaml

KEYMAP = {"recall_at_5": "recall_at_5", "precision_at_5": "precision_at_5", "mrr": "mrr", "groundedness": "groundedness", "citation_accuracy": "citation_accuracy",
          "hallucination_rate": "hallucination_rate", "false_abstention": "false_abstention", "correct_abstention": "correct_abstention",
          "p95_latency_s": "p95_latency_s", "unsafe_answer_rate": "unsafe_answer_rate", "override_rate": "override_rate_simulated"}


def judge_kpis(metrics: dict, targets: dict):
    rows = []
    for k, spec in targets.items():
        m = metrics.get(KEYMAP[k]) or {}
        val = m.get("value")
        if spec["target"] is None:
            verdict = "REPORT"
        elif val is None:
            verdict = "NOT MEASURED"
        else:
            ok = val >= spec["target"] if spec["direction"] == ">=" else val <= spec["target"]
            verdict = "PASS" if ok else "FAIL"
        rows.append({"kpi": k, "label": spec["label"], "target": f"{spec['direction']} {spec['target']}" if spec["target"] is not None else "report only", "hard": spec["hard"],
                     "value": val, "num": m.get("num"), "den": m.get("den"), "n": m.get("n"), "ci95": m.get("ci95"), "verdict": verdict})
    hard_fail = [r for r in rows if r["hard"] and r["verdict"] in ("FAIL", "NOT MEASURED")]
    return rows, hard_fail


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--split", default="test"); ap.add_argument("--versions", nargs="*", default=["v1", "v2"]); ap.add_argument("--record", action="store_true")
    a = ap.parse_args()
    targets = yaml.safe_load((ROOT / "configs" / "kpi_targets.yaml").read_text())["kpis"]
    out, code = ["# KPI gate report (generated)\n", f"Split: **{a.split}**. Targets are hypotheses; values are measured.\n"], 0
    for v in a.versions:
        p = ROOT / "eval" / "results" / f"results_{v}_{a.split}.json"
        if not p.exists():
            out.append(f"\n## {v.upper()}: no results ({p.name} missing)\n"); code = 1; continue
        res = json.loads(p.read_text())
        rows, hard_fail = judge_kpis(res["metrics"], targets)
        out.append(f"\n## {v.upper()}  (N items={res['n_items']}, bundle {res['bundle_hash']}, golden {res['golden_hash']})\n\n| KPI | Target | Measured | N | 95% CI | Verdict |\n|---|---|---|---|---|---|")
        for r in rows:
            n = f"{r['num']}/{r['den']}" if r["den"] else (r["n"] or "")
            out.append(f"| {r['label']}{' *(hard)*' if r['hard'] else ''} | {r['target']} | {r['value']} | {n} | {r['ci95'] or ''} | **{r['verdict']}** |")
        out.append(f"\nHard KPIs missed: {[r['kpi'] for r in hard_fail] or 'none'}\n")
        if hard_fail: code = 1
        if a.record:
            from src import versioning
            versioning.record_gate(v, "eval", not hard_fail, {"split": a.split, "missed": [r["kpi"] for r in hard_fail]})
    (ROOT / "eval" / "kpi_gate_report.md").write_text("\n".join(out))
    print("\n".join(out)); sys.exit(code)


if __name__ == "__main__":
    main()
