# Decision record (ADR)

Frozen decisions for Case Study 1. Every hyperparameter has an evidence file. "Framework default" is never a justification.

## 1. Use case
**Agent-facing retrieval copilot** (human L1/L2 reviews, edits, sends). Rejected: customer self-serve (a wrong draft would reach a customer; access tiers and the override KPI are only meaningful with a human in the loop).

## 2. Approach (three options compared; see PLAN.md §2)
Chosen: **thin custom pipeline** (own retrieval/guard/router code) + a multi-provider model gateway + local embeddings/reranker + our own JSONL traces.
Rejected: A) LangChain/LlamaIndex + managed services (hides the steps we must justify; several accounts to reproduce; hard to inject faults deterministically); B) fully local small models (latency and instruction-following too weak; no independent backup model).

## 3. Retrieval architecture
| Candidate | Verdict | Reason specific to this corpus |
|---|---|---|
| Pure dense | **V1 baseline only** | Exact codes/SKUs (E-5001, NX-200-US) and version strings embed poorly; measured below. |
| Pure BM25 | rejected alone, used in V2 | Fails on paraphrased tickets ("internet light is red"). |
| **Hybrid BM25 + dense, RRF k=60** | **V2** | Rank-based fusion avoids mixing incomparable scores. |
| Cross-encoder rerank | **V2** | Better ordering; but see finding F1. |
| Graph / metadata-augmented | **partial** | Full graph too big for one day. We keep `supersedes`, `status`, `topic`, `access_tier` metadata for conflict resolution and ACL. |
| Fine-tuned embeddings | rejected | No time/data. |

## 4. Findings that changed the design (all measured, see README)
- **F1 reranker bias.** The web-search cross-encoder (ms-marco) scored colloquial *tickets* above terse *manual* passages on paraphrased queries (manual ≈ -4, ticket ≈ +3), so no single cutoff worked. Fix: an *authority prior* (logit-space bonus by source type) and a *two-signal gate* (adjusted rerank OR dense cosine), calibrated jointly on the calibration split only.
- **F2 hidden reasoning tokens.** Gateway models spent `max_tokens` on hidden reasoning and returned truncated answers. Fix: per-model `reasoning` settings (`enabled:false` / `effort:minimal`) + token headroom (configs/models.yaml).
- **F3 verifier splitter bug.** Numbered steps were split at "1." and dropped as uncited. Fixed; covered by `test_numbered_steps_stay_attached`.
- **F4 malformed front-matter** crashed ingestion; it now quarantines the file (RT-61).

## 5. Hyperparameters
Values live in `configs/v1.yaml`, `configs/v2.yaml`; evidence in `eval/sweeps/` (calibration split only). Calibrated cutoffs are frozen before the held-out test run (`eval/sweeps/calibration.json`).

## 6. Router policy
Deterministic ordered rules in `configs/router.yaml`; cost cap exempts high-risk (R1); cascade on verifier failure; fallback order prefers a *different provider* (cheap → xprov → strong) because a same-provider outage would take out both Anthropic tiers.

## 7. Deviations from PLAN.md (honest list)
- **Vector store:** NumPy cosine over an explicitly pre-filtered matrix instead of ChromaDB (Chroma not installed; the pre-filter is what matters and it is exact for 87 chunks).
- **Chunk-size sweep and second embedding model were NOT run** (time). Only top-k, fusion, rerank candidates, final-k and thresholds were swept.
- **Human claim audit not done.** Groundedness/citation accuracy are LLM-judge numbers (judge = different model family from the generators), uncalibrated against humans. `eval/audit_sheet.csv` is produced for a human to fill.
- **Single reviewer** labelled the golden set (no inter-rater agreement reported).
- **RT retrieval-poisoning (keyword stuffing) case not implemented.**
- **Agent override is a simulated reviewer (LLM), not real agents.**

## 8. Faculty questions (Plan Mode only) — NOT ASKED; answers unknown
Recorded as open risks, not assumed favourable:
1. Are public model APIs permitted? (We used one.)
2. Is simulated RBAC sufficient? (We assumed yes and label it simulated.)
3. Must the router use two real providers? (We used three real models from two providers; an offline simulation mode exists and is labelled.)
4. Is a recorded demo acceptable if connectivity fails?
5. Restrictions on synthetic data generation / dependency installs?
