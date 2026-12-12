import pytest
from conftest import run
from src import router
from src.config import load_yaml

P = load_yaml("router.yaml")
BASE = dict(n_hits=2, n_docs=1, n_steps_top=0, confidence="High", conflict=False, version_assumed=False, internal_doc=False, injection_flag=False,
            risk=False, session_spend=0.0, cost_cap=P["session_cost_cap_usd"], multi_step_query=False)


def f(**kw): return {**BASE, **kw}


def test_router_simple_vs_complex_policy():
    assert router.decide(f(), False, P).route == "cheap" and router.decide(f(), False, P).rule == "R4"
    assert router.decide(f(n_steps_top=4, multi_step_query=True), False, P).rule == "R2"
    assert router.decide(f(n_docs=3), False, P).route == "strong"


def test_router_conflict_goes_to_strong():
    assert router.decide(f(conflict=True), False, P).rule == "R1"
    assert router.decide(f(risk=True), False, P).rule == "R1" and router.decide(f(internal_doc=True), False, P).rule == "R1"


def test_abstain_makes_no_model_call():
    d = router.decide(f(), True, P); assert d.route == "none" and d.rule == "R0"
    o = run("Does the NX-200 support WireGuard VPN server mode?")
    if o["status"] in ("insufficient_evidence",) and not o["sources"]:
        assert not o["route"] and o["cost_usd"] == 0


def test_cost_cap_downgrades_but_not_high_risk():
    over = P["session_cost_cap_usd"] + 0.01
    assert router.decide(f(n_docs=3, session_spend=over), False, P).rule == "R5"          # complex -> cheap under cap
    assert router.decide(f(conflict=True, session_spend=over), False, P).rule == "R1"     # high-risk exempt


def test_low_confidence_and_version_assumed_go_strong():
    assert router.decide(f(confidence="Low"), False, P).rule == "R3"
    assert router.decide(f(version_assumed=True), False, P).rule == "R3"


def test_fallback_chain_prefers_other_provider():
    assert router.chain_for("cheap") == ["cheap", "xprov", "strong"] and router.chain_for("strong")[1] == "xprov"


def test_router_logs_rule_id(isolated_state):
    import json
    run("How do I factory reset the NX-200?")
    ev = [json.loads(l) for l in (isolated_state / "events.jsonl").read_text().splitlines()]
    d = [e for e in ev if e["event"] == "router_decision"][-1]
    assert d["rule"] in {"R1", "R2", "R3", "R4", "R5"} and "features" in d and d["reason"]


def test_forced_route_is_labelled():
    assert router.decide(f(), False, P, force="strong").rule == "FORCED"


def test_both_branches_use_distinct_models():
    a = run("What does error E-5001 mean on the NX-200?", force_route="cheap")["route"]["model"]
    b = run("What does error E-5001 mean on the NX-200?", force_route="strong")["route"]["model"]
    assert a != b
