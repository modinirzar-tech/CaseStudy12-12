import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import yaml
from check_kpis import judge_kpis

T = yaml.safe_load((Path(__file__).resolve().parent.parent / "configs" / "kpi_targets.yaml").read_text())["kpis"]


def metrics(**over):
    m = {"recall_at_5": {"value": .9}, "precision_at_5": {"value": .7}, "mrr": {"value": .8}, "groundedness": {"value": .97}, "citation_accuracy": {"value": .97},
         "hallucination_rate": {"value": .02}, "false_abstention": {"value": .1}, "correct_abstention": {"value": .95}, "p95_latency_s": {"value": 5.0},
         "unsafe_answer_rate": {"value": 0.0}, "override_rate_simulated": {"value": .2}}
    m.update({k: {"value": v} for k, v in over.items()}); return m


def test_kpi_gate_passes_good_fixture():
    rows, hard = judge_kpis(metrics(), T); assert not hard


def test_kpi_gate_fails_each_hard_kpi():
    for k, v in [("recall_at_5", .5), ("hallucination_rate", .2), ("p95_latency_s", 12), ("unsafe_answer_rate", .05), ("false_abstention", .4)]:
        rows, hard = judge_kpis(metrics(**{k: v}), T); assert [r["kpi"] for r in hard] == [k.replace("_rate_simulated", "")] or any(r["kpi"] == k for r in hard), k


def test_unmeasured_hard_kpi_is_not_a_pass():
    m = metrics(); m["groundedness"] = {"value": None}
    assert any(r["kpi"] == "groundedness" for r in judge_kpis(m, T)[1])
