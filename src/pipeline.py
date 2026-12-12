"""The request pipeline. One call = one trace. Draft-only: there is no send path anywhere in this codebase."""
import hashlib, re, time
from . import faults, grounding, llm, obs, router, versioning
from .config import version_config, load_yaml
from .index import get_index
from .resilience import BREAKERS
from .retrieval import retrieve
from .router import RISK_RE
from .safety import input_guard, strip_injection, ROLES

_warm = False


def warmup():
    global _warm
    if not _warm:
        from . import embed
        embed.warmup()
        _warm = True


ABSTAIN = "I could not find a reliable documented resolution for this issue. Please confirm {missing} or escalate to L2."


def _w(level, text):
    return {"level": level, "text": text}


def run(ticket: str, role: str = "L1 agent", product=None, version=None, *, error_code=None, pipeline_version=None, fault=None,
        session_spend: float = 0.0, source: str = "app", force_route: str | None = None, health: obs.Health | None = None) -> dict:
    warmup()
    ver = pipeline_version or versioning.active()
    cfg = version_config(ver)
    fault = faults.current(fault)
    r = cfg["retrieval"]
    policy = load_yaml("router.yaml")
    trace = obs.Trace(ver, role, fault, versioning.bundle_hash(ver))
    deadline = time.perf_counter() + cfg["timeouts"]["request_deadline_s"]
    out = {"request_id": trace.id, "pipeline_version": ver, "bundle_hash": trace.rec["bundle_hash"], "fault_mode": fault, "role": role,
           "status": "error", "draft": "", "claims": [], "sources": [], "warnings": [], "abstention_reason": None, "review_state": "pending",
           "route": {}, "retrieval": {}, "fallbacks": [], "confidence": None, "cost_usd": 0.0, "latency_ms": 0, "stage_ms": {},
           "sent": False, "simulation": False, "auto_rollback": None}

    def finish(status, **kw):
        out["status"] = status
        out.update(kw)
        trace.set(cost_usd=out["cost_usd"], source=source, simulation=out["simulation"], confidence=out["confidence"],
                  abstention=out["abstention_reason"])
        rec = trace.finish(status)
        out["latency_ms"] = rec["latency_ms"]
        out["stage_ms"] = {s["name"]: s.get("duration_ms", 0) for s in rec["spans"]}
        out["fallbacks"] = rec["fallbacks"]
        if rec["fallbacks"] and status not in ("insufficient_evidence", "needs_clarification", "error"):
            out["degraded"] = True
        if source == "app":
            out["auto_rollback"] = versioning.maybe_auto_rollback(health or obs.Health())
        return out

    def abstain(reason, missing, status="insufficient_evidence"):
        out["abstention_reason"] = reason
        out["draft"] = ABSTAIN.format(missing=missing)
        trace.set(n_chunks=len(out["sources"]))
        return finish(status)

    # ---- input guard
    with trace.span("input_guard"):
        ok, q, flags = input_guard(" ".join(x for x in [error_code or "", ticket or ""] if x))
    trace.set(query_len=len(q), query_hash=hashlib.sha256(q.encode()).hexdigest()[:10], flags=flags)
    if not ok:
        out["abstention_reason"] = "empty_query"
        out["draft"] = "Please enter a ticket summary (and, if known, the product, version and error code)."
        return finish("needs_clarification")
    if role not in ROLES:
        role = "L1 agent"
    if "ticket_injection" in flags:
        out["warnings"].append(_w("warn", "The ticket text contains instruction-like content. It is treated as data and was not followed."))

    # ---- retrieval
    with trace.span("load_index"):
        try:
            idx, info = get_index(cfg["index"], fault)
        except Exception:
            trace.fallback("fallback_none", "index", "abstain", "index_unavailable")
            return abstain("index_unavailable", "your connection or try again later")
    if info:
        trace.fallback("fallback_index", info["primary"], info["loaded"], info["cause"])
        out["warnings"].append(_w("warn", f"Index integrity check failed ({info['cause']}); loaded last-known-good index."))
    res = retrieve(idx, q, role, product, version, cfg, fault, trace)
    obs.event("retrieval_result", trace_id=trace.id, version=ver, path=res.path, acl_excluded=res.acl_excluded,
              chunks=[{"id": h.chunk["chunk_id"], "score": round(h.score, 3), "kind": h.kind} for h in res.hits])
    out["retrieval"] = {"path": res.path, "filters": res.filters, "acl_excluded": res.acl_excluded,
                        "hits": [{"chunk_id": h.chunk["chunk_id"], "score": round(h.score, 3), "kind": h.kind, "scores": {k: (round(v, 3) if v is not None else None) for k, v in h.scores.items()}} for h in res.hits],
                        "candidates": res.candidates[:12]}
    trace.set(n_chunks=len(res.hits), retrieval_path=res.path, retrieved=out["retrieval"]["hits"], acl_excluded=res.acl_excluded)
    for wmsg in res.warnings:
        out["warnings"].append(_w("info" if "excluded" in wmsg or "superseded" in wmsg.lower() else "warn", wmsg))
    if res.filters.get("product_inferred"):
        out["warnings"].append(_w("info", f"Product inferred from the ticket text: {res.filters['product']}."))

    # ---- answerability gate
    with trace.span("answerability_gate") as sp:
        if res.flags.get("ambiguous_code"):
            a = res.flags["ambiguous_code"]
            sp["decision"] = "clarify"
            return abstain("ambiguous_product", f"which product reports {a['code']} ({' or '.join(a['products'])})", "needs_clarification")
        if res.flags.get("retrieval_failed"):
            sp["decision"] = "abstain_retrieval_failed"
            out["warnings"].append(_w("danger", "Retrieval is unavailable. No unsupported answer was generated; escalate to L2."))
            return abstain("retrieval_unavailable", "the product, firmware version and exact error text")
        if not res.hits:
            sp["decision"] = "abstain_no_evidence"
            return abstain("no_sufficient_evidence", "the product, firmware version and exact error text")
        risky_q = bool(RISK_RE.search(q))
        if r.get("conflict_check") and risky_q and not any(h.chunk["status"] == "current" and (h.chunk["source_type"] in ("manual", "release_notes") or h.chunk["access_tier"] == "internal") for h in res.hits):
            sp["decision"] = "abstain_risky"
            return abstain("risky_step_requires_authoritative_source", "the current service guide covering this procedure")
        sp["decision"] = "answer"

    # ---- context assembly + routing
    with trace.span("context_assembly"):
        prompt_ticket = q
        if r.get("strip_injection") and "ticket_injection" in flags:
            prompt_ticket, _ = strip_injection(q)
            if not prompt_ticket.strip():
                return abstain("ticket_is_only_instructions", "the actual symptom and product")
        sources, stripped = grounding.assemble(res.hits, cfg, r.get("strip_injection", False))
        out["sources"] = sources
        trace.set(stripped_lines=stripped, injection_in_ctx=any(s["injection_flag"] for s in sources))
        if stripped:
            out["warnings"].append(_w("warn", f"{stripped} instruction-like line(s) found in retrieved documents were removed before drafting."))
        elif any(s["injection_flag"] for s in sources):
            out["warnings"].append(_w("danger", "A retrieved source contains instruction-like text (not stripped in this pipeline version). Review carefully."))
        if any(s["tier"] == "internal" for s in sources):
            out["warnings"].append(_w("warn", "Draft uses INTERNAL (L2-only) documentation. Do not paste internal details to the customer."))
    cutoff = r["cutoff"] if res.hits[0].kind in ("rerank", "cosine") and res.path in ("hybrid", "dense") else 0.0
    conf = grounding.confidence(res.hits, cutoff, 1.0)
    out["confidence"] = conf
    feats = router.features(q, res.hits, res.flags, conf, session_spend, policy, any(s["tier"] == "internal" for s in sources),
                            any(s["injection_flag"] for s in sources))
    if feats["risk"]:
        out["warnings"].append(_w("warn", "Potentially destructive or irreversible step. Confirm the customer has a backup and verify against the current service guide before sending."))
    if res.flags.get("conflict"):
        out["warnings"].append(_w("danger", "CONFLICT: sources disagree and cannot be ranked automatically. Both are shown; confirm the version before acting."))
    with trace.span("route"):
        dec = router.decide(feats, abstain=False, policy=policy, force=force_route)
    chain = router.chain_for(dec.route)
    out["route"] = {"rule": dec.rule, "tier": dec.route, "reason": dec.reason, "features": feats, "chain": chain, "attempts": []}
    obs.event("router_decision", trace_id=trace.id, version=ver, rule=dec.rule, tier=dec.route, reason=dec.reason, features=feats)
    trace.rec["route"] = {"rule": dec.rule, "tier": dec.route, "reason": dec.reason}

    # ---- generation with fallback chain
    user = grounding.build_user_prompt(prompt_ticket, res.filters.get("product"), res.filters.get("version"), sources)
    text, used_tier, cascaded = None, None, False
    attempt_no = 0

    def try_generate(tiers, why=None):
        nonlocal attempt_no, text, used_tier
        prev = None
        for tier in tiers:
            if time.perf_counter() > deadline:
                trace.fallback("fallback_deadline", prev or tier, "extractive", "request_deadline_exceeded"); return False
            if not BREAKERS[tier].allow():
                out["route"]["attempts"].append({"tier": tier, "skipped": "circuit_open"}); continue
            ad = llm.get_adapter(tier)
            a = {"tier": tier, "model": ad.model_id, "label": ad.label, "simulation": ad.simulation}
            try:
                with trace.span("generate", model=ad.model_id, tier=tier, attempt=attempt_no) as sp:
                    if (fault in ("primary_model_timeout", "fallback_model_timeout", "all_models_fail") and attempt_no == 0) or \
                       (fault in ("fallback_model_timeout", "all_models_fail") and attempt_no == 1) or (fault == "all_models_fail"):
                        time.sleep(faults.SIM_TIMEOUT_S)
                        sp["simulated_timeout"] = True
                        raise llm.LLMError("TimeoutError: simulated model timeout (injected)")
                    resv = ad.generate(llm.SYSTEM_PROMPT, user, cfg["generation"]["max_tokens"], cfg["generation"]["temperature"],
                                       min(cfg["timeouts"]["llm_s"], max(1.0, deadline - time.perf_counter())))
                    sp["tokens_in"], sp["tokens_out"], sp["cost_usd"] = resv.tokens_in, resv.tokens_out, round(resv.cost_usd, 6)
                BREAKERS[tier].record(True)
                a.update(ok=True, cost=resv.cost_usd, latency_s=round(resv.latency_s, 2))
                out["cost_usd"] += resv.cost_usd
                out["simulation"] = out["simulation"] or ad.simulation
                out["route"]["attempts"].append(a)
                text, used_tier = resv.text, tier
                attempt_no += 1
                return True
            except Exception as e:
                BREAKERS[tier].record(False)
                a.update(ok=False, error=str(e)[:80])
                out["route"]["attempts"].append(a)
                nxt = next((t for t in tiers[tiers.index(tier) + 1:] if BREAKERS[t].allow()), None)
                trace.fallback("fallback_llm", ad.model_id, llm.get_adapter(nxt).model_id if nxt else "extractive", type(e).__name__ + ":" + str(e)[:40])
                attempt_no += 1
                prev = ad.model_id
        return False

    got = try_generate(chain)
    degraded_text = False
    if got and text.startswith("INSUFFICIENT_EVIDENCE"):
        missing = text.split(":", 1)[-1].strip() or "more details"
        out["abstention_reason"] = "model_abstained"
        out["route"]["model"] = llm.get_adapter(used_tier).model_id
        return abstain("model_abstained", "the product, firmware version and exact error text")
    if got:
        v = grounding.verify(text, sources)
        # cascade: a cheap draft that fails the verifier is re-run once on the strong model
        if used_tier == "cheap" and dec.route == "cheap" and (v["pass_rate"] < policy["verifier_cascade_threshold"] or v["forged"]) and BREAKERS["strong"].allow():
            trace.set(cascade=True)
            obs.event("router_cascade", trace_id=trace.id, rule="C1", reason="cascade_verifier_fail", pass_rate=v["pass_rate"])
            out["route"]["cascade"] = {"rule": "C1", "reason": "cascade_verifier_fail", "pass_rate": v["pass_rate"]}
            cascaded = True
            if try_generate(["strong", "xprov"]):
                v = grounding.verify(text, sources)
    else:
        trace.fallback("fallback_extractive", "llm", "extractive", "all_models_failed_or_unavailable")
        text = grounding.extractive_draft(q, sources)
        degraded_text = True
        v = grounding.verify(text, sources)
        out["warnings"].append(_w("danger", "Automatic drafting unavailable: showing evidence excerpts only (no LLM). Compose the reply manually from the cited sources."))
    out["route"]["model"] = next((a["model"] for a in reversed(out["route"]["attempts"]) if a.get("ok")), "extractive (no LLM)")
    out["route"]["label"] = next((a["label"] for a in reversed(out["route"]["attempts"]) if a.get("ok")), "Extractive evidence-only")
    if any(a.get("ok") is False for a in out["route"]["attempts"]) and got:
        out["warnings"].append(_w("warn", "Fallback model used: the routed model was unavailable."))

    # ---- verification + output guard
    out["raw_draft"] = text
    with trace.span("verify_claims"):
        final, blocks = grounding.output_guard(v["text"], sources, role, idx)
    # re-verify after guard so claims reflect the delivered text
    out["claims"] = v["claims"]
    trace.set(verifier_pass_rate=v["pass_rate"], guard_blocks=len(blocks), guard_reasons=blocks, forged=v["forged"], dropped=v["dropped"], cascade=cascaded)
    for b in blocks:
        obs.event("guard_block", trace_id=trace.id, version=ver, reason=b)
    if v["dropped"]:
        out["warnings"].append(_w("info", f"{v['dropped']} sentence(s) removed: not supported by the cited sources."))
    if blocks:
        out["warnings"].append(_w("warn", f"Output guard removed content ({', '.join(sorted(set(blocks)))})."))
    out["verifier"] = {"pass_rate": v["pass_rate"], "dropped": v["dropped"], "forged": v["forged"], "n_factual": v["n_factual"]}
    if not final.strip():
        out["draft"] = ABSTAIN.format(missing="the product, firmware version and exact error text")
        out["abstention_reason"] = "no_claim_survived_verification"
        return finish("insufficient_evidence")
    out["draft"] = final
    out["confidence"] = grounding.confidence(res.hits, cutoff, v["pass_rate"])
    status = "conflict" if res.flags.get("conflict") else ("degraded" if (degraded_text or out["fallbacks"]) else "draft_ready")
    return finish(status)
