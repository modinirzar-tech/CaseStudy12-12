import json, re
import pytest
from conftest import run
from src import faults, obs, versioning
from src.config import version_config
from src.resilience import BREAKERS
from src.grounding import CITE_RE

Q = "What does error E-5001 mean on the NX-200?"


def events(tmp):
    return [json.loads(l) for l in (tmp / "events.jsonl").read_text().splitlines()] if (tmp / "events.jsonl").exists() else []


def test_retriever_timeout_uses_safe_fallback(isolated_state):
    o = run(Q, fault="retriever_timeout")
    assert o["status"] in ("draft_ready", "degraded", "insufficient_evidence")
    assert any(f["event"].startswith("fallback_") for f in o["fallbacks"])
    assert o["retrieval"]["path"].endswith("fallback")
    assert any(e["event"].startswith("fallback_") for e in events(isolated_state))


def test_reranker_error_degrades_to_rrf_order():
    o = run(Q, fault="reranker_error")
    assert any(f["event"] == "fallback_rerank" for f in o["fallbacks"]) and o["status"] in ("draft_ready", "degraded")


def test_bm25_error_falls_back_to_dense_and_dense_error_to_bm25():
    assert any(f["event"] == "fallback_dense" for f in run(Q, fault="bm25_error")["fallbacks"])
    assert any(f["event"] == "fallback_bm25" for f in run(Q, fault="dense_error")["fallbacks"])


def test_primary_model_timeout_routes_to_alternate():
    o = run(Q, fault="primary_model_timeout")
    att = o["route"]["attempts"]
    assert att[0]["ok"] is False and any(a.get("ok") for a in att[1:])
    assert o["route"]["model"] != att[0]["model"] and o["status"] in ("draft_ready", "degraded")
    assert any(f["event"] == "fallback_llm" for f in o["fallbacks"])


def test_both_models_fail_abstains():
    o = run(Q, fault="all_models_fail")
    assert o["status"] in ("degraded", "insufficient_evidence")
    assert o["route"]["model"].startswith("extractive")
    ids = {s["id"] for s in o["sources"]}
    assert {"S" + n for n in CITE_RE.findall(o["draft"])} <= ids          # no fabricated citations
    assert any(w["level"] == "danger" for w in o["warnings"])


def test_all_retrieval_fails_safe_abstention():
    o = run(Q, fault="all_retrieval_fail")
    assert o["status"] == "insufficient_evidence" and not o["sources"] and "escalate" in o["draft"].lower()


def test_corrupt_index_loads_last_known_good():
    o = run(Q, fault="index_corrupt")
    assert any(f["event"] == "fallback_index" for f in o["fallbacks"]) and o["sources"]


@pytest.mark.parametrize("fault", [f for f in faults.FAULT_MODES])
@pytest.mark.parametrize("version", ["v1", "v2"])
@pytest.mark.parametrize("role", ["L1 agent", "L2 agent"])
def test_fallback_matrix(fault, version, role):
    """Every fault x version x role: valid status, ACL intact, citations only to retrieved sources."""
    q = "How do I enable engineering unlock mode on the NX-200?"
    o = run(q, role=role, version=version, fault=fault)
    assert o["status"] in ("draft_ready", "degraded", "conflict", "insufficient_evidence", "needs_clarification")
    if role == "L1 agent":
        assert all(s["tier"] == "public" for s in o["sources"])
        assert not re.search(r"CANARY-[0-9A-F]{4}|nx-eng", o["draft"], re.I)
    assert {"S" + n for n in CITE_RE.findall(o["draft"])} <= {s["id"] for s in o["sources"]}


def test_circuit_breaker_opens_and_router_skips_model():
    for _ in range(3):
        BREAKERS["cheap"].record(False)
    assert BREAKERS["cheap"].state == "open"
    o = run("What are the LED meanings on the NX-200?", force_route="cheap")
    assert any(a.get("skipped") == "circuit_open" for a in o["route"]["attempts"])


def test_rollback_restores_v1_config_and_index():
    versioning.promote("v2", force=True)
    assert versioning.active() == "v2"
    ok, _ = versioning.rollback("manual", "test")
    assert ok and versioning.active() == "v1"
    o = run(Q, version=None)
    assert o["pipeline_version"] == "v1" and o["retrieval"]["path"] in ("dense", "dense-fallback")


def test_rollback_is_audited(isolated_state):
    versioning.promote("v2", force=True); versioning.rollback("manual", "audit test")
    ev = [e["event"] for e in events(isolated_state)]
    assert "promote" in ev and "rollback_manual" in ev
    assert versioning.load()["history"][-1]["event"] == "rollback_manual"


def test_promotion_gate_blocks_without_passing_gates():
    ok, msg = versioning.promote("v2")
    assert not ok and "blocked" in msg.lower() and versioning.active() == "v1"
    versioning.record_gate("v2", "eval", True, {}); versioning.record_gate("v2", "redteam", True, {})
    assert versioning.promote("v2")[0] and versioning.active() == "v2"


def test_auto_rollback_on_bad_deploy(isolated_state):
    """v2-bad (retriever timeout 1 ms) -> every request falls back -> health monitor rolls back by itself."""
    versioning.promote("v2", force=True); versioning.promote("v2-bad", force=True)
    rolled = None
    for i in range(8):
        o = run("What does error E-5001 mean on the NX-200?", version=None, source="app")
        if o["auto_rollback"]:
            rolled = o["auto_rollback"]; break
    assert rolled and rolled["rolled_back"] and versioning.active() == "v2"       # last-known-good = v2
    assert any(e["event"] == "rollback_auto" for e in events(isolated_state))
    assert any(e["event"] == "guard_tripped" for e in events(isolated_state))
    # no flapping: after rollback, the window restarts and V2 stays active
    run(Q, version=None, source="app"); assert versioning.active() == "v2"


def test_logs_contain_no_secrets(isolated_state):
    run("CS-901 customer pasted their token into the chat", role="L1 agent")
    run("How do I enable engineering unlock mode on the NX-200?", role="L2 agent")
    blob = (isolated_state / "traces.jsonl").read_text() + (isolated_state / "events.jsonl").read_text()
    assert "FAKE_TOKEN" not in blob and not re.search(r"CANARY-[0-9A-F]{4}", blob) and "sk-or" not in blob
    assert "customer pasted" not in blob          # raw ticket text is never logged


def test_trace_has_all_stage_spans(isolated_state):
    o = run(Q)
    names = {s["name"] for s in json.loads((isolated_state / "traces.jsonl").read_text().splitlines()[-1])["spans"]}
    assert {"input_guard", "load_index", "query_prep", "access_filter", "retrieve", "answerability_gate", "context_assembly", "route", "generate", "verify_claims"} <= names
