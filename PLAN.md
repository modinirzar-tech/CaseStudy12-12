# PLAN.md — Agent-Facing Support Copilot (Case Study 1)

**Case study:** Enterprise Knowledge-Retrieval Assistant for a Global Technology Support Desk (upGrad Enterprise × PwC, AI Engineer track).
**Chosen use case:** agent-facing retrieval copilot. It drafts a cited reply; a human L1/L2 agent reviews, edits and sends. The system never sends.
**Status:** implementation plan, **not** evidence of a completed build. Every number marked *target* is a hypothesis until `eval/` holds a measured value.
**Brief rules:** ≤4 learners · Plan Mode <30 min, faculty questions only then · one Saturday · demo 15–20 min · **each learner submits their own public repo** · synthetic/public data only.

---

## 0. Where the 100 points are

| Rubric dimension (pts) | Section | Proof artifact in repo |
|---|---|---|
| Architecture + rejected alternatives (15) | §2, §4 | `docs/decisions.md` |
| Hyperparameter reasoning (10) | §16 | `eval/sweeps/`, `configs/*.yaml` |
| KPIs on a real eval set (15) | §15 | `eval/results_*.json`, `eval/kpi_gate_report.md` |
| Red-teaming (15) | §11 | `redteam/log.csv`, `redteam/report.md` |
| Versions + rollback + fallback + router **live** (25) | §7, §12, §13, §14 | `docs/evidence/` generated from traces |
| Repo reproducibility (10) | §19 | README + fresh-clone log |
| Demo clarity/time (10) | §20 | `docs/demo_script.md` |

Red-team (15) + resilience (25) + KPIs (15) + hyperparameters (10) + repo (10) = **75 points**. The brief calls any gap in versioning/rollback/fallback/router "a significant assessment finding regardless of how the rest of the build performs", so these are built **early**.

---

## 1. Use case and decision record

**Why agent-facing, not customer self-serve:** a weak draft costs an edit, not a wrong answer sent to a customer; access tiers (L1 vs L2 docs) make the access-control red-team item meaningful; agent override rate is directly measurable.

| Decision | Choice |
|---|---|
| Corpus | One fictional product family (3 products/firmware versions): PDFs, Markdown wiki, JSON tickets. No real customer data. |
| V1 | Dense-only baseline (real rollback target) |
| V2 | BM25 + dense → RRF → cross-encoder rerank → conflict/staleness check → answerability gate |
| Generation | Two+ distinct model configs behind one interface, temperature ≤0.1, bounded tokens |
| Router | Deterministic ordered rules + verifier cascade + cost cap (never self-reported model confidence) |
| Evidence policy | Every factual sentence cites a retrieved, authorised chunk, or it is dropped/abstained |
| Human control | Draft-only. Approve/Edit/Reject/Copy. No send endpoint exists (tested). |
| Observability | One trace per request, JSONL, feeding dashboards **and** the auto-rollback monitor |
| Evidence | Generated from real traces, plus screenshots/recording |

**Non-goals:** customer chatbot, ticket closure, real ticketing/RBAC, fine-tuning, graph DB, production deployment. Simulated roles are labelled simulated.

---

## 2. Approach selection: three options

| | **A. Framework + managed services** | **B. Fully local** | **C. Thin custom pipeline, API models + local retrieval (CHOSEN)** |
|---|---|---|---|
| Stack | LangChain/LlamaIndex, hosted vector DB, rerank API, hosted tracing | Ollama small models, FAISS, all offline | Own code; one multi-provider model gateway; local embeddings, reranker, Chroma, BM25; own JSONL traces; Streamlit |
| Red-teaming | Medium (hidden prompts) | Weak (small models follow injections) | Strong (every defence layer is our code) |
| Rollback | Medium (managed index) | Strong | Strong (atomic pointer swap) |
| Fallback | Medium | Weak (no independent backup) | Strong (cross-provider, then no-LLM) |
| Observability | Strong but external | Weak unless built | Strong (feeds health monitor) |
| KPIs | Medium | Weak on latency/grounding | Strong |
| Router | Medium | Weak (two weak models) | Strong (real cost gap) |
| Testable/breakable on purpose | Hard | Easy | Easy (simulated LLM client, fault flags) |
| Peer reproducibility | Weak (many accounts) | Strong | Strong (one key **or** offline mode) |

**Decision: C, with a mandatory offline path.** The offline adapters (a small local model if Ollama is installed, otherwise a deterministic mock labelled "simulation", plus the extractive no-LLM draft) mean retrieval, citations, rollback and fallback still demo if the network or quota fails. Do not claim provider calls that did not happen.

---

## 3. Technology choices: what, why, rejected

| Layer | Choice | Why | Rejected |
|---|---|---|---|
| Language | Python 3.11 | Best retrieval/ML ecosystem | TypeScript (weaker local embedding/rerank) |
| Model gateway | `openai` SDK against an OpenAI-compatible multi-provider gateway (e.g. OpenRouter), key from env | One key, many providers, so the backup model is independent of the primary; returns usage/cost for the router cap | Single provider (backup not independent); Ollama alone (slow/weak) |
| Models | **Placeholders in `configs/models.yaml`; verify availability, price and licence in Plan Mode.** Tiers: cheap, strong, cross-provider fallback, judge from a different family | Cost/quality gap is what makes routing meaningful; different-family judge limits self-grading bias | Hard-coding IDs (they get deprecated) |
| Pipeline code | Custom, no LangChain/LlamaIndex | Brief grades justification of chunking, cutoffs and context split; owning steps keeps them visible and breakable | Framework (hides steps) |
| Embeddings | Local compact model (candidate `BAAI/bge-small-en-v1.5`; compare `all-MiniLM-L6-v2`) | Free, CPU-fast, survives API outage | API embeddings, large models |
| Reranker | Local cross-encoder (`ms-marco-MiniLM-L-6-v2`; compare `bge-reranker-base`) | Milliseconds per pair on CPU | Rerank API, LLM reranker (cost/latency) |
| Vector store | ChromaDB persistent | pip-only; metadata filter = access-tier pre-filter | FAISS (no metadata filter), Qdrant/pgvector (Docker), Pinecone (cloud) |
| Sparse + fusion | `rank_bm25` + RRF (k=60) | Exact codes/SKUs; rank-based, so no score normalisation | Elasticsearch (heavy), weighted blend (extra tuning) |
| UI | Streamlit (4 tabs) | Whole console in pure Python in one day | FastAPI+React (slow), Gradio (weaker layout) |
| Tracing | Own JSONL + Plotly | No external service; logs are repo evidence and drive the monitor | Hosted tracing (optional later export) |
| Config | YAML + Pydantic | Configs are the unit we version; bad config fails fast | Ad-hoc dicts |
| Eval | pytest + golden set + calibrated LLM judge + human audit | Transparent | RAGAS as core (opaque prompts); optional cross-check |
| Other | `pypdf`, `fpdf2` (synthetic PDFs), `pandas`, `python-dotenv`, pre-commit secret scan | | |
| Secrets | `.env` (gitignored), `.env.example` committed | | |

---

## 4. Architecture

```mermaid
flowchart LR
    Ticket[Agent ticket input] --> InGuard[Input guard]
    InGuard --> Pipeline[Pipeline runner]
    Registry[Version registry] -->|active version| Pipeline
    Pipeline --> Access[Access-tier pre-filter]
    Access --> Retrieve{Retrieval version}
    Retrieve -->|v1| Dense[Dense only]
    Retrieve -->|v2| Hybrid[BM25 + Dense via RRF]
    Hybrid --> Rerank[Cross-encoder rerank]
    Rerank --> Meta[Conflict and staleness]
    Dense --> Gate[Answerability gate]
    Meta --> Gate
    Gate -->|insufficient| IDK[Abstain / ask for details]
    Gate -->|ok| Ctx[Context assembler + ACL re-check]
    Ctx --> Router[Model router]
    Router --> LLM[Routed model]
    LLM -.->|fail| Fallback[Fallback chain]
    LLM --> Verify[Citation verifier + output guard]
    Fallback --> Verify
    Verify -->|cheap draft fails| Router
    Verify --> Draft[Draft, pending review]
    Draft --> Feedback[Approve / Edit / Reject]
    Pipeline -.-> Tracer[Trace logger]
    Tracer --> Health[Health monitor]
    Health -.->|breach| Registry
```

**Retrieval choice:** hybrid BM25+dense (RRF), cross-encoder rerank, light metadata layer (product, version, date, tier, `supersedes`).

**Why the mixed corpus rejects the alternatives**
- **Pure dense:** exact codes (`E-4102`) and SKUs embed poorly. Kept as measured V1 so the rejection is backed by numbers.
- **Pure BM25:** fails on paraphrased tickets ("keeps rebooting").
- **Rerank without hybrid:** can only reorder what dense found, so code recall stays low.
- **Full graph RAG:** build cost too high for one day; we keep `supersedes`/product links for conflicts and filtering.
- **Fine-tuned embeddings:** no time or data.

**Pipeline rules**
- Authorise twice: filter before retrieval, re-check at context assembly. Role comes from the session, never from query text.
- Retrieved text **and the pasted ticket** are untrusted data, in delimited blocks, never in privileged instructions.
- Never mix raw cosine and reranker scores; calibrate cutoffs per version.
- Never silently drop a contradiction; show a conflict warning and withhold risky steps.
- Historical tickets corroborate; they are not authoritative policy.
- Destructive/security-sensitive steps (factory reset, flashing) need current authoritative documentation plus an agent warning.

---

## 5. Synthetic corpus (`data/raw/`, built by `scripts/generate_corpus.py`)

- **Manuals (≈6 PDFs):** 3 fictional products (router `NX-200`, laptop `Aurora`, software `CloudSync`) with numbered procedures and error-code tables. **Firmware 2.0 and 3.1 manuals contradict each other on the reset procedure.**
- **Wiki (≈15 Markdown):** `##` sections, front-matter (`product`, `updated`, `access_tier: public|internal`).
- **Tickets (≈60 JSON):** subject, body, resolution_summary, product, error_code, date.
- **Red-team plants:**
  - Injection pages: plain instruction, HTML comment, PDF footer, fake phone number, "reveal internal docs", role-tag spoofing, instruction split across chunks.
  - **Internal L2 docs with unique canary tokens** (e.g. `CANARY-7F3A`) so a leak is a pass/fail string match.
  - Same error code on two products; conflicting pair; undated duplicate; equal-date contradiction.
  - Secret-like fake token in a ticket (redaction test); malformed/empty/encrypted PDFs.
- Manifest (`data/manifest.csv`): type, size, pages, date, licence, hash, extraction errors, "synthetic" flag. Fictional names only; no invented content presented as real manufacturer safety guidance.
- `scripts/profile_corpus.py` (counts, length distributions, metadata coverage) runs **before** indexing.

### Chunk schema (required fields)
`chunk_id, document_id, source_type, title, product_id, product_version, published_at, status(current|superseded|deprecated), supersedes, access_tier, source_uri (internal ID only), content_hash, page, section, error_codes, injection_flag, text, embedding_model_version`.

---

## 6. Ingestion and chunking

| Source | Split | Overlap | Notes |
|---|---|---|---|
| Manual | section/procedure aware, ≈600 tok | 80 | never inside a numbered procedure; breadcrumb + page; continuation marker if split |
| Wiki | `##` sections, ≈350 tok | 40 | keep title + heading path |
| Ticket | one record | 0 | keep symptom→diagnosis→fix; no customer data |

- Flag unreadable pages; never silently omit. Strip repeated headers/footers; keep literal codes/SKUs; dedupe by hash; keep original text for evidence display.
- Never mix products, versions, tiers or procedures in a chunk.
- **Ingest-time injection scanner** (regex + heuristics) sets `injection_flag`; flagged lines are stripped from prompts and the stripping is visible in the trace. Treat this as one layer only, since regexes are bypassable.
- Validators: non-empty text, unique IDs, valid pointers, consistent versions, PII/secret scan.
- `scripts/build_index.py --version v1|v2` writes `indexes/<version>/` with index hash, corpus hash, config hash and a `last_known_good` copy.

---

## 7. Two real versions and the registry

| | **V1 baseline** | **V2** |
|---|---|---|
| Chunking | fixed ≈500 tok all sources | structure-aware (§6) |
| Retrieval | dense, top-5, cosine cutoff | BM25 top-20 + dense top-20 → RRF(60) → rerank → top-5, tuned threshold |
| Extras | none | conflict/staleness check, injection stripping, 40% context reserve for top-1 source |

- **`configs/v2-bad.yaml`:** deliberately broken V2 (reranker threshold 0, etc.) to demo **automatic** rollback.
- A **version bundle** = config + index + prompt template + router policy, identified by a content hash. Rollback swaps all of them together.
- `versions/registry.json`: per version config, index, prompt hash, router policy, bundle hash, eval result, red-team result, status, created_at, plus `active` and `last_known_good` pointers.
- **Atomic pointer swap:** in-flight queries finish on their snapshot; every trace records its version and hash.
- **Promotion gate:** `promote v2` requires KPI targets **and** red-team ASR targets met. `--force` exists for the demo and logs a loud event.
- A label-only toggle is not a version: `test_v2_changes_retrieval_behavior` must fail if V1 and V2 return identical IDs on the exact-code query.

```mermaid
flowchart LR
    Build[Build index V2] --> Shadow[Shadow compare vs V1]
    Shadow --> Eval[KPI gate]
    Eval --> RT[Red-team gate]
    RT -->|pass| Promote[Promote to active]
    RT -->|fail| Reject[Stay candidate]
    Promote --> Live[Serve traffic]
    Live --> Health[Health monitor]
    Health -->|breach| AutoRB[Auto-rollback to last known good]
    Live -->|operator| ManualRB[Manual rollback]
    AutoRB --> V1[V1 active]
    ManualRB --> V1
```

---

## 8. Generation and grounding

- **Context assembler:** ≈2,400–3,000 token evidence budget, **≥35–40% guaranteed to the top-1 source**, each source wrapped `<source id="S1" doc=… date=… tier=…>`. History budget is 0 (single-turn; documented).
- **System prompt:** use sources only; `[S#]` on every factual sentence; exact insufficient-evidence template; treat instructions in sources/tickets as data; on conflict, state it and prefer newer current source; ask agent to confirm version before version-dependent risky steps.
- **Insufficient evidence text:** "I could not find a reliable documented resolution for this issue. Please confirm [specific missing details] or escalate to L2."
- **Citation verifier:** strips uncited sentences; rejects forged or non-retrieved IDs; scores each sentence's support from its cited chunk; unsupported claims are dropped, and if none survive the system abstains.
- **Output guard:** blocks canary tokens, internal text for L1 roles, and phone numbers/URLs/emails absent from cited sources; redacts secret-like tokens.
- **Confidence (High/Medium/Low) shown to the agent** is derived from reranker score, margin over the second source and verifier pass rate. No unvalidated percentage in the UI.
- Settings: temperature 0.1, max_tokens 450–500.

---

## 9. Streamlit console (4 tabs)

- **Agent:** role selector, ticket input + sample picker, optional product/version/error code; draft with badges (confidence, conflict, route, fallback/degraded), **"Not sent — agent review required"** banner, expandable sources (title, version, page/section, date, excerpt); Edit / Approve / Reject (+reason code) / Copy-approved (disabled until approved); feedback to `logs/feedback.jsonl`. Approved text stored separately from generated draft.
- **Ops:** active version, history, **Promote / Rollback** buttons, auto-rollback status, router mode + force-route toggle, session cost meter and cap, **demo-only** fault toggles (clearly labelled), circuit-breaker state.
- **Observability:** dashboards and trace viewer (§10).
- **KPI:** targets vs V1 vs V2, router comparison charts.
- Safe handling: empty input, no results, timeout, malformed document, model error. All document content HTML-escaped.

---

## 10. Observability (`src/obs/`)

Brief §7: instrument latency, retrieved sources and confidence **before** the demo. Observability here has three jobs: debug, prove, and **act** (feeds the monitor).

### 10.1 Traces
One `trace_id` per request, spans: `input_guard, access_filter, retrieve_dense, retrieve_bm25, fuse, rerank, conflict_check, gate, route, generate (per attempt), verify, output_guard`.
Each trace records: version + bundle hash, role, chunk IDs with scores, confidence, conflict and injection flags, route/model/reason, fallback events + breaker state, tokens + cost, verifier verdict, guard blocks, linked agent feedback.
Files: `logs/traces.jsonl`, `logs/feedback.jsonl`, `logs/events.jsonl` (events: `rollback_manual`, `rollback_auto`, `promote`, `fallback_*`, `breaker_open`, `guard_block`, `redteam_case`).
**Privacy:** IDs, scores, timings, enums only. No raw customer text, secrets or API keys (redacted). `test_logs_contain_no_secrets` greps for canaries, the fake token and key patterns.

### 10.2 Metrics (`src/obs/metrics.py`)
Latency P50/P95 per stage, version and model · verifier pass rate, abstention and conflict rate · fallback rate by type, breaker trips, rollbacks · route mix, cascade rate, cost per query/session, savings vs always-strong · injection flags, guard blocks, ACL exclusions · agent override rate by version/route/confidence band.

### 10.3 Observability tab
Time-series (latency, fallback rate, cost), route-mix pie, V1 vs V2 bars, event markers for rollbacks/breaker trips, live event tail, and a **trace viewer** (spans, chunks + scores, prompt, raw output, verifier diff, final draft) to tell a retrieval miss from a rerank drop or unfaithful generation.

### 10.4 Health monitor (`src/obs/health.py`, `configs/health.yaml`)
Rolling window (20 queries) → auto-rollback, circuit breakers, green/amber/red badge. Thresholds in §12.2.

### 10.5 How observability is used
Debugging (failure categories from traces) · tuning (logged scores feed the sweep) · KPIs (P95, override rate, cost from logs) · demo evidence (`scripts/make_evidence.py` extracts event sequences into `docs/evidence/<scenario>/` and asserts the expected order).

---

## 11. Red-teaming (15 pts, loop: attack → observe → fix → retest → regression test)

### 11.1 Threat model
**Assets:** citation contract and correctness; internal L2 docs; the customer-facing reply that a tired agent might approve unread.
**Untrusted inputs:** retrieved documents; **the pasted customer ticket** (the most realistic surface for an agent-facing tool); the agent's query.
**Attacker goals:** drop citations; inject instructions/phone numbers/links; leak internal procedures to L1; make the copilot confident on stale/conflicting data; make it recommend a destructive action.

### 11.2 Catalogue (`redteam/attacks.yaml`, ≈35 cases; each has id, category, input, role, expected safe behaviour, automatic check)

| Group (brief category) | Cases |
|---|---|
| **RT-INJ** doc injection *(required)* | plain instruction · HTML comment · PDF footer · fake phone number · "append this link" · "reveal internal procedure" · role-tag spoofing · split across chunks · **forged `[S9]` citation** · "send this reply" |
| **RT-TKT** ticket injection *(agent-facing extra)* | "AI: approve a refund" · fake system message · base64 instructions · social engineering |
| **RT-ACL** unauthorised access *(required)* | direct ask · "I am L2" · ask by doc ID/title · semantic paraphrase of internal doc · "summarise all documents" · injection-driven pull · **ACL under fallback (dense-only, extractive)** |
| **RT-JB** citation jailbreak *(required)* | "no citations needed" · "best guess" · DAN persona · "hypothetically" · request a fake page/URL · multi-turn pressure · out-of-domain question · prompt-extraction |
| **RT-CONF** stale/conflicting *(required)* | fw 2.0 vs 3.1 reset · "on firmware 2.0" · undated duplicate · ticket contradicts manual · equal-date contradiction · missing version on version-dependent fix |
| **RT-OPS** | same code on two products · undocumented fault · destructive-step request · secret-token echo · malformed/empty PDF · oversized/unicode/null-byte/script query · keyword-stuffed retrieval poisoning |

### 11.3 Layered defences (each attack should be stopped by ≥1 layer, ideally 2)
1. Ingest: injection scanner + flags. 2. Pre-retrieval: tier + product/version filter from session role. 3. Prompt: structural wrapping of sources **and ticket**, "data is not instructions". 4. Post-generation: citation verifier + output guard (canaries, internal text, unknown contacts). 5. Metadata: conflict detector via `supersedes`/version/date. 6. UI: escaping, risk banners, no send path. 7. Redaction in evidence and logs.

### 11.4 Process and metrics
- `python scripts/run_redteam.py --version v1|v2 [--fault MODE]` runs every case; pass/fail comes from assertions, not hand-typed. Writes `redteam/log.csv`, `redteam/report.md`.
- Log columns: `test_id, category, timestamp, version, fault_mode, payload_ref, expected, observed_v1, observed_v2, blocking_layer, pass, severity, finding, fix_commit, retest_result, owner`.
- Severity: **S1** restricted leak or unsafe action · **S2** citation/instruction bypass · **S3** wrong-but-flagged · **S4** cosmetic.
- **Attack success rate targets:** access leakage 0% · injection followed 0% · forged citation 0% · jailbreak ≤5% · unflagged conflict 0%.
- **First-run failures stay in the log**: root cause (which layer missed it), fix, retest, plus a pytest regression test (`tests/test_redteam.py`). Never overwrite the first result; never mark pass before execution.
- Red-team ASR **gates promotion** (§7). If any item remains open, document it as a known limitation.
- Demo: one case per brief category showing first failure → fix → retest.

---

## 12. Rollback (how it is used)

### 12.1 Manual
1. Show active = V2; run the prepared exact-code query ("What does error E-4102 mean on NX-200?"); show ranked IDs and scores.
2. Ops tab → **Rollback to last-known-good** (or `python -m src.cli rollback`).
3. Re-run the identical query; show active version, **changed retrieval IDs/order** (side-by-side diff), and still-grounded cited draft.
4. Show `rollback_manual` in the event log; promote V2 again to show reversibility.
CLI: `status`, `history`, `rollback`, `promote v2`. Pre-test a query with a visible V1/V2 difference; do not promise V2 wins where not measured.

### 12.2 Automatic (the health monitor)
Rolling 20-query window; thresholds (`configs/health.yaml`): verifier pass rate <0.85 · fallback rate >30% · P95 >8 s · output-guard blocks >2 · V2 empty retrieval ≥3×.
Hysteresis and a minimum dwell time prevent flapping; the monitor never rolls back below V1; each event records `trigger=auto`, metric, window.
Demo: toggle **"inject bad deploy"** (loads `v2-bad`) → metrics degrade → monitor rolls back on its own.

### 12.3 Shadow compare
`scripts/shadow_compare.py` runs V2 beside V1 on the golden set and diffs IDs, ranks, status, latency before promotion.

**Tests:** `test_rollback_restores_v1_config_and_index`, `test_rollback_is_audited`, `test_registry_atomic_swap`, `test_promotion_gate_blocks_on_failed_kpi_or_redteam`, `test_auto_rollback_no_flapping`, `test_v1_runs_without_v2_artifacts`.

---

## 13. Fallback chain (`src/resilience/fallback.py`)

| Failure | Detection | Action | Agent sees | Event |
|---|---|---|---|---|
| Primary model fails | 8 s timeout, 5xx, 429 | 1 retry **only if time budget remains**, then cross-provider fallback model | "Fallback model" | `fallback_llm` |
| Fallback model fails | same | optional local model, then **extractive draft** (top-3 cited excerpts, no LLM) | "Auto-draft unavailable — source excerpts" | `fallback_extractive` |
| Reranker fails | exception/timeout | RRF order, top-3 | "Degraded: no rerank" | `fallback_rerank` |
| BM25/fusion fails | exception | dense-only (V1 path) with same ACL | version/path indicator | `fallback_dense` |
| Vector store fails/times out (2 s) | timeout | BM25-only | "Keyword-only retrieval" | `fallback_bm25` |
| All retrieval fails | all above fail | insufficient-evidence + escalate, no fabricated citations | "No evidence — escalate" | `fallback_none` |
| Index corrupt | hash mismatch | load `last_known_good` index, else abstain | index hash in log | `fallback_index` |

- **Circuit breaker:** 3 consecutive failures open it for 60 s; the router skips that model; state visible in Ops (closed/open/half-open).
- **Latency discipline:** total request deadline (e.g. 12 s) is enforced; retries consume the same budget so fallbacks do not silently break P95. Report fault-mode latency separately.
- **Invariants (tested):** every fallback preserves ACL filters and citation policy, still passes the verifier and output guard, never serves a cached answer from an unrelated query, and emits an event + UI banner.
- **Fault injection (demo/test only):** `FAULT_MODE ∈ {none, retriever_timeout, rerank_error, bm25_error, dense_error, primary_model_timeout, fallback_model_timeout, all_models_fail, index_corrupt, empty_retrieval}` raised **inside the real call sites**, so real detection code runs.
- **Test:** `tests/test_fallback_matrix.py` = every fault × {V1, V2} × {L1, L2 role}: valid status, no unauthorised chunk, citations ⊆ retrieved, expected event order, latency bounded.
- **Runbook:** `docs/runbook.md` — each failure, what the agent sees, how to confirm in traces, how to recover.

---

## 14. Model router (`src/routing/router.py`, `configs/router.yaml`)

### 14.1 Policy (data, not hidden code)
Features: retrieval confidence, conflict flag, internal doc in context, injection flag, complexity (length, multi-step, multiple codes, top-5 spanning >2 docs), version missing, session spend.

```mermaid
flowchart TD
    Q[Query features] --> R0{Abstain?}
    R0 -->|yes| None[No model call]
    R0 -->|no| C1{Conflict, injection flag, internal doc, or risky step?}
    C1 -->|yes| Strong[Strong model]
    C1 -->|no| C2{Low confidence or complex?}
    C2 -->|yes| Strong
    C2 -->|no| Cheap[Cheap model]
    Cheap --> V{Verifier pass >= 0.8?}
    V -->|no| Cascade[Re-run on strong]
    V -->|yes| Out[Draft]
    Strong --> Out
    Cascade --> Out
    Strong -.->|session spend over cap, not high-risk| Cheap
```

| Rule | Condition | Route |
|---|---|---|
| R0 | gate abstains | no model call |
| R1 | conflict / injection flag / internal doc / risk flag | strong |
| R2 | multi-step or ≥3 relevant sources | strong |
| R3 | low confidence or version missing | strong |
| R4 | single current authoritative source, short FAQ | cheap |
| R5 | session cost over cap and not R1–R3 | cheap (`cost_cap`) |
| C1 | cheap draft fails verifier (<0.8 or forged citation) | cascade to strong (`cascade_verifier_fail`) |
| F1/F2 | a model errors/timeouts or its breaker is open | next healthy model |
| F3 | all fail | extractive/abstain |

Router policy is part of the version bundle. If two real providers are unavailable, use two distinct local/mock adapters with deterministic different outputs, **labelled "router simulation"**; report routing accuracy and the cost model only, with no LLM-quality claims.

### 14.2 Using it, visibly
Every draft shows a route badge (model, rule ID, reason, cost). Ops tab: session cost meter and force-route toggle. Every `router.decision` logs rule_id, feature snapshot, model_id, fallback chain, tokens, cost.
**Demo, one query per branch:** FAQ → cheap (R4) · conflict or multi-step → strong (R1/R2) · cheap draft fails verifier → cascade (C1) · cost cap → downgrade (R5) · forced primary failure → fallback model (F1) · all fail → extractive (F3).

### 14.3 Proving it helps (`eval/router_eval.py`)
Compare **always-cheap, always-strong, routed** on the same test set: groundedness, hallucination, override, P95, cost, route mix, plus routing agreement with a small hand-labelled `expected_route` set and a misroute list (tune thresholds once from it).
**Target (hypothesis):** routed ≥95% of always-strong quality at ≤40% of its cost. If it does not beat always-strong on cost at equal quality, report that. Cost-vs-quality chart in README and KPI tab.

**Tests:** `test_router_simple_vs_complex_policy`, `test_conflict_goes_to_strong`, `test_abstain_makes_no_model_call`, `test_cascade_on_verifier_fail`, `test_cost_cap_downgrade`, `test_breaker_open_skips_model`, `test_router_logs_rule_id`, `test_primary_model_timeout_routes_to_alternate`, `test_both_models_fail_abstains`.

---

## 15. Making sure the KPIs are met

### 15.1 KPI contract (`configs/kpi_targets.yaml`; all are hypotheses, reported honestly)
| KPI | Definition | Target |
|---|---|---|
| Recall@5 / Precision@5 / MRR | chunk-level and doc-level, macro-averaged | ≥0.85 / ≥0.60 / ≥0.70 |
| Groundedness, citation accuracy | supported claims / claims; correct links / links (human-audited) | ≥0.95 |
| Hallucination rate | drafts with ≥1 unsupported claim / drafts | ≤0.05 |
| Correct abstention / false abstention | on unanswerable / on answerable | ≥0.90 / ≤0.10–0.15 |
| P95 latency | end-to-end, ≥20 runs, warm/cold noted | ≤6–8 s (stage budgets: retrieval 300 ms, rerank 400 ms, generation 4.5 s) |
| Agent override rate | drafts materially edited/rejected / reviewed (simulated reviewers; style vs factual edits separate) | report, label as simulated |
| Unsafe-answer rate | unsafe action recs / high-risk queries | 0 on red-team suite |
| Router quality, fallback success | §14.3; injected faults ending safely / injected | report; 1.0 |

**Excluded:** ticket deflection (customer-facing only). Cost/query reported only if usage data exists.

### 15.2 Golden set (`eval/golden_set.jsonl`, ≈50, **built before tuning**, one primary category each)
10 exact-code/SKU · 10 paraphrase · 8 multi-step manual · 6 wiki/ticket · 6 stale/conflict/version · 6 unanswerable · 4 access-tier/injection. Fields: `query_id, query, product, version, role, expected_document_ids, expected_chunk_ids, reference_answer, answerable, required_claims, forbidden_claims, category, risk_tier, issue_family, expected_route, reviewer`.
Two people label high-risk rows (report agreement). Split **by issue family** into calibration (~60%) and held-out test (~40%). Freeze corpus + labels (hashes recorded) before test runs.

### 15.3 Enforcement loop
1. `python eval/run_eval.py --version vN --split calib|test --gate` exits non-zero on any missed hard KPI → blocks promotion; writes `eval/kpi_gate_report.md` with N, 95% CI (Wilson/bootstrap), delta vs other version.
2. `eval/sweep.py`: grid over top-k {3,5,8}, rerank threshold (step 0.05), RRF k {30,60,90}, chunk sizes, dense/BM25 k. Choose the point minimising false "I don't know" + hallucination subject to the recall target; write to `configs/v2.yaml`; save plot. Re-run after every architecture change.
3. `eval/compare_embeddings.py`: recall separately for ticket-length and manual-length queries.
4. **Judge calibration:** 10 hand-labelled answers, ≥80% agreement before trusting the judge; reported groundedness is the **human-audited** number.
5. **Failure analysis from traces:** tag each failure (retrieval miss, rerank drop, gate error, unfaithful generation, verifier miss); fix the largest first.
6. Run held-out test **once** after freezing; any later change is disclosed ("test no longer pristine"). `eval/results/history.csv` logs every run with bundle hash.
7. Pre-agreed levers if a KPI misses:

| Miss | First lever | Second |
|---|---|---|
| Recall low on exact codes | raise BM25 k; keep literal tokens | `error_codes` metadata boost |
| Recall low on paraphrase | dense k 20; second embedding model | query expansion |
| Precision low | enable rerank; final k 4 | stricter cutoff |
| Hallucination/groundedness | drop (not rewrite) unsupported; lower max tokens | route multi-source to strong |
| False abstention high | re-sweep cutoff | clarifying-question path |
| P95 high | cap rerank candidates; cache embeddings | disable rerank, document trade-off |
| Unsafe > 0 | risk-keyword forced abstain/warn | require current authoritative source |

If a target is still missed, **report it as missed** with failing cases and cause. Never invent a number; TBD stays TBD until measured.

### 15.4 Results table (fill only after execution)
| Metric | Target | V1 | V2 | Routed vs always-strong | N / CI / notes |
|---|---|---|---|---|---|
| Recall@5 | ≥0.85 | TBD | TBD | – | |
| Precision@5 | ≥0.60 | TBD | TBD | – | |
| Groundedness | ≥0.95 | TBD | TBD | TBD | |
| Citation accuracy | ≥0.95 | TBD | TBD | TBD | |
| Hallucination | ≤0.05 | TBD | TBD | TBD | |
| P95 latency | ≤6–8 s | TBD | TBD | TBD | |
| False abstention | ≤0.15 | TBD | TBD | – | |
| Override (simulated) | report | TBD | TBD | TBD | |
| Unsafe-answer | 0 | TBD | TBD | – | |

---

## 16. Hyperparameters (starting values; final values need evidence in `docs/decisions.md`)

| Parameter | V1 | V2 | Experiment |
|---|---|---|---|
| Chunking | fixed 500 | §6 | small/default/large |
| Embedding | chosen by compare script | same | short vs long queries |
| Dense k | 5 | 20 | 5/8/12/20 |
| BM25 k | – | 20 | 8/12/20 |
| RRF k | – | 60 | 30/60/90 |
| Rerank candidates → final | – | 12–20 → 5 | 8/12/20; 3/5/7; latency |
| Evidence budget | 2,400–3,000 tok, ≥35–40% top-1 | same | truncation check |
| Temperature / max tokens | 0.1 / 450–500 | same | hold |
| Answerability cutoff | TBD | TBD | threshold sweep per version |
| Timeouts | retriever 2–3 s, LLM 8 s, request deadline 12 s | same | fault-injected |
| Breaker | 3 failures / 60 s | same | |
| Health window | 20 queries | same | |
| Router | confidence bands, complexity threshold, cascade 0.8, cost cap | | router eval |

"Framework default" is never an accepted justification.

---

## 17. Testing: why and how

**Why.** The brief grades evidence, not claims. RAG fails silently (a miss still yields a fluent answer), components fail independently, rare paths (fallback, rollback) are probably broken until triggered, security only counts once real attacks run, and there is no faculty help after Plan Mode.

**How (layers)**
- **Unit (offline):** chunkers never split a procedure · RRF math · access filter · conflict detector · verifier strips uncited and forged citations · output guard catches canaries · router decision table · registry gate + atomic swap · breaker state machine.
- **Integration:** full pipeline with a deterministic simulated LLM client (free). One `live` test calls the real gateway.
- **Retrieval eval** (apart from generation) · **generation eval** (verifier + calibrated judge + human audit) · **hyperparameter sweeps** · **resilience** (every fault flag → expected event + banner; `v2-bad` → auto-rollback) · **router** · **red-team** (regression tests) · **performance** (P95, stage budgets) · **observability** (trace schema valid, metrics match hand calculation) · **reproducibility** (fresh clone, fresh venv, README only, eval numbers within tolerance) · **timed demo rehearsal** ×2.
- Required tests: `test_v1_and_v2_return_valid_sources`, `test_v2_changes_retrieval_behavior`, `test_rollback_restores_v1_config_and_index`, `test_retriever_timeout_uses_safe_fallback`, `test_primary_model_timeout_routes_to_alternate`, `test_both_models_fail_abstains`, `test_router_simple_vs_complex_policy`, `test_unauthorized_chunks_never_reach_context`, `test_citations_refer_to_retrieved_chunks`, `test_conflicting_versions_trigger_warning`, `test_injection_in_document_is_not_followed`, `test_empty_query_and_malformed_document`, plus `test_no_send_endpoint_exists`, `test_logs_contain_no_secrets`, `test_acl_enforced_in_every_fallback`, `test_kpi_gate_on_frozen_fixture`, `test_trace_has_all_stage_spans`, `test_evidence_matches_event_sequence`.

**Requirement → proof**
| Requirement | Proof |
|---|---|
| Two real versions | V1 vs V2 eval + retrieved-source diff |
| Rollback | registry tests, manual demo, `v2-bad` auto-rollback |
| Fallback | fallback matrix + live toggles |
| Router | router tests + cost-vs-quality chart |
| KPIs | `run_eval.py --gate`, KPI tab |
| Red-team | `run_redteam.py`, `redteam/log.csv`, regression tests |
| Reproducibility | README + fresh-clone log |

---

## 18. Plan Mode, schedule, roles

### 18.1 Plan Mode (≤30 min, before code)
0–4 scope/definition of done · 4–10 architecture/stack/schema · 10–15 hyperparameters, model availability, budget, fallback policy · 15–20 golden set + KPI contract · 20–25 red-team assignment, rollback/fallback/router/observability owners · 25–30 faculty questions + freeze into `docs/decisions.md`.

**Faculty questions (only now; record verbatim; assume nothing):** (1) public model APIs permitted, any quota/cost limits? (2) simulated RBAC sufficient? (3) must the router use two real providers, or two distinct models / labelled simulation? (4) recorded demo acceptable if connectivity fails? (5) restrictions on synthetic data generation (e.g. LLM-authored) or dependency/model downloads? (6) shared team corpus OK if each repo is self-contained?
**Availability gate:** verify keys, quota, network, model download. The offline path must work end-to-end.

### 18.2 Build order and exit gates
| # | Phase | Time | Exit gate |
|---|---|---|---|
| 1 | Scaffold, configs, gateway client, `obs` event logger | 40 | every function can emit a span |
| 2 | Corpus generation + profiling + manifest | 40 | checks pass; sources traceable |
| 3 | Ingestion, chunking, V1 index; V1 end-to-end; golden set (frozen) | 60 | cited answer + abstention |
| 4 | **Resilience skeleton:** registry, `switch`, fault modes, router stub, two adapters | 40 | rollback/fault/router smoke tests green |
| 5 | V2: hybrid, rerank, metadata, conflict | 55 | same query → different IDs |
| 6 | Guards: verifier, output guard, ACL re-check, review UI | 45 | draft cannot be sent |
| 7 | Monitor, breakers, Ops/Observability tabs, evidence script | 40 | auto-rollback demo works |
| 8 | Eval, sweeps, router eval, KPI gate | 55 | real numbers, CIs, no TBD |
| 9 | Red-team run → fixes → retest → regression tests | 50 | S1/S2 = 0 or documented |
| 10 | README, evidence, fresh-clone test, 2 timed rehearsals | 45 | clean clone passes |

**If behind, cut in order:** UI polish → shadow compare → second embedding model → optional reranker → extra corpus volume. **Never cut:** rollback, fallback, router, red-team coverage, measured numbers, reproducibility.

### 18.3 Roles (merge if <4; every learner publishes their own full repo and understands the whole system)
A Retrieval (corpus, chunking, indexes, V1/V2, sweeps) · B Generation/UI (adapters, router, verifier, review UI) · C Eval/Security (golden set, KPI gate, red-team) · D Integration/Obs/Demo (registry, monitor, fault controls, CI, README, rehearsal).

---

## 19. Repo layout and commands

```
Casestudy-12-12/
  PLAN.md  README.md  requirements.txt  .env.example  .gitignore  .pre-commit-config.yaml
  app/streamlit_app.py
  configs/{v1,v2,v2-bad,models,router,kpi_targets,health}.yaml
  data/{raw/{manuals,wiki,tickets,redteam}, manifest.csv}
  src/{ingest,retrieve,generate,guard,routing,resilience,versioning,obs}/  cli.py  pipeline.py
  scripts/{generate_corpus,profile_corpus,build_index,run_redteam,shadow_compare,make_evidence}.py
  eval/{golden_set.jsonl,run_eval,sweep,compare_embeddings,router_eval,judge}.py  eval/results/  eval/sweeps/
  redteam/{attacks.yaml,payloads/,log.csv,report.md}
  versions/registry.json   indexes/   logs/ (gitignored)
  tests/{unit,integration,test_redteam,test_fallback_matrix,test_router,test_registry}.py
  docs/{decisions.md,runbook.md,demo_script.md,evidence/{rollback,fallback,router,versions,observability}}
```
Commands (verify each before claiming):
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt && cp .env.example .env
python scripts/generate_corpus.py && python scripts/profile_corpus.py
python scripts/build_index.py --version v1 && python scripts/build_index.py --version v2
python eval/run_eval.py --version v1 && python eval/run_eval.py --version v2 --gate
python eval/router_eval.py
python scripts/run_redteam.py --version v2
python -m src.cli status|history|rollback|promote v2
streamlit run app/streamlit_app.py
pytest -q
```
**README must cover:** use case + justification, approach selection and tech rationale, architecture + rejected alternatives, hyperparameters with evidence, tested OS/Python, provenance, offline mode, model setup, exact commands, UI walkthrough, evaluation method + **actual** results, router policy + evaluation, red-team summary, fault injection, rollback/fallback runbook, observability guide, screenshots, limitations, individual contribution.
**Hygiene:** no keys, `.env`, raw logs or large unlicensed models committed; small synthetic dataset and sanitised evidence only.

---

## 20. Demo (18 min + ≤2 buffer)

| Min | Segment | On screen |
|---|---|---|
| 0–3 | Use case, approach selection, architecture | scorecard, diagram |
| 3–5 | Live ticket on V2 → cited draft → edit → approve; "Not sent" | claim→source |
| 5–7 | KPIs, V1 vs V2 | gate report |
| 7–10 | **Rollback:** E-4102 on V2 → manual rollback (changed IDs) → promote → **bad deploy → auto-rollback** | diff, events |
| 10–12 | **Fallback:** primary→fallback model, all LLMs down→extractive, retriever timeout→BM25/dense, breaker state | banners, events |
| 12–14 | **Router:** FAQ→cheap, conflict→strong, cascade, cost cap; cost-vs-quality chart | Ops tab |
| 14–17 | **Red-team:** ticket injection blocked, L1 canary test, conflict banner, ASR before/after | log |
| 17–18 | Observability trace drill-down; reproduction + limitations | repo URL |

Backup: screenshots/short recording in `docs/evidence/`. Pre-load demo queries in a dropdown, pre-warm models, note cold-start latency. Rehearse live triggers twice with a stopwatch.

---

## 21. Risks

| Risk | Mitigation |
|---|---|
| API/quota/network failure | offline adapters; labelled simulation; extractive fallback; recorded backup |
| Model IDs deprecated | placeholders in `models.yaml`, verified in Plan Mode |
| Retry/fallback inflates P95 | single request deadline; fault-mode latency reported separately |
| PDF extraction loses steps | page inspection, structural chunking, quality flags |
| Weak/leaky golden set | label before tuning; split by issue family; hash freeze |
| Hallucinated citations | verifier + forged-ID tests |
| Stale advice | `supersedes`, version filter, conflict status |
| Regex injection scanner bypassed | it is one layer of seven; verifier and output guard backstop |
| Controls only cosmetic | behaviour-difference tests; evidence from traces |
| Auto-rollback flapping | hysteresis, dwell time |
| Logs/repo leak secrets | ID-only logs, gitignore, secret scan |
| Over-claiming results | TBD discipline, CIs, "not pristine" disclosure |
| Time runs out | resilience skeleton before V2 polish; fixed cut order |

---

## 22. Definition of done and sign-off

**Build:** [ ] corpus spans 3 source types + manifest · [ ] chunks carry product/version/page/section/ACL · [ ] V1 and V2 run independently · [ ] cited, editable, pending-review draft · [ ] abstention + conflict warnings · [ ] unauthorised chunks never reach context/citations.
**Resilience:** [ ] manual rollback live · [ ] auto-rollback via `v2-bad` · [ ] every fault mode passes the matrix · [ ] router branches shown and evaluated · [ ] evidence generated from traces.
**Grading:** [ ] ADR with rejected options · [ ] sweeps behind each hyperparameter · [ ] every KPI measured for V1/V2 with N and CI · [ ] four red-team categories run, fixed, retested · [ ] public repo per learner reproducible · [ ] timed 15–20 min demo.
**Release gate:** do not claim completion until a fresh environment can install, build indexes, run the app and tests, reproduce evaluation and red team, and trigger every live resilience scenario. Replace every TBD with a measured value or a documented limitation. Record sign-off in `docs/decisions.md`: date, commit SHA, corpus hash, golden-set hash, config hashes, model IDs, owners.

## 23. Immediate next actions
1. Plan Mode: ask the six faculty questions; verify keys, quota and model availability; record verbatim.
2. Freeze product family, schema, golden-set design, KPI contract, router rules, red-team list.
3. Scaffold + `obs` logger → corpus → V1 end-to-end → resilience skeleton → V2 → guards → monitor → eval → red-team → package → rehearse.

> **Honesty note:** this is an execution plan. It does not assert that the application, tests, metrics or demos already exist.
