"""V1 (dense) and V2 (hybrid BM25+dense -> RRF -> rerank -> conflict resolution) retrievers, with fallbacks.
Every path applies the same access-tier pre-filter. Faults are injected inside real call sites."""
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout
from dataclasses import dataclass, field
import numpy as np
from . import embed, faults
from .index import Index, tokenize, CODE_RE
from .safety import allowed_tiers

_pool = ThreadPoolExecutor(max_workers=4)
ALIASES = {
    "NX-200": ["nx-200", "nx200", "router"],
    "Aurora": ["aurora", "laptop", "bios", "aur-14"],
    "CloudSync": ["cloudsync", "cloud sync"],
}
VER_RE = re.compile(r"(?:firmware|fw|bios|version|v|ver\.?)\s*(\d+\.\d+)", re.I)
PRIORITY = {"manual": 3, "release_notes": 3, "wiki": 2, "ticket": 1}


@dataclass
class Hit:
    chunk: dict
    score: float
    kind: str                       # cosine | rerank | bm25 | rrf
    scores: dict = field(default_factory=dict)


@dataclass
class Retrieval:
    hits: list
    path: str
    warnings: list = field(default_factory=list)
    flags: dict = field(default_factory=dict)
    filters: dict = field(default_factory=dict)
    candidates: list = field(default_factory=list)
    acl_excluded: int = 0


# ------------------------------------------------------------------ query preparation
def prepare(idx: Index, query: str, product, version, cfg):
    """Infer product/version from the query ONLY in V2 (never invent a version). Returns filters + flags."""
    info = {"product": product or None, "version": version or None, "product_inferred": False, "version_inferred": False,
            "ambiguous_code": None}
    q = query.lower()
    if not info["product"] and cfg["retrieval"].get("infer_product"):
        hit = [p for p, al in ALIASES.items() if any(a in q for a in al)]
        if len(hit) == 1:
            info["product"], info["product_inferred"] = hit[0], True
        elif not hit:
            codes = [c.upper() for c in CODE_RE.findall(query)]
            for c in codes:
                ps = idx.code_products.get(c, set())
                if len(ps) == 1:
                    info["product"], info["product_inferred"] = next(iter(ps)), True
                elif len(ps) > 1:
                    info["ambiguous_code"] = {"code": c, "products": sorted(ps)}
    if not info["version"] and cfg["retrieval"].get("infer_product") and info["product"]:
        m = VER_RE.search(query)
        if m and m.group(1) in idx.versions.get(info["product"], set()):
            info["version"], info["version_inferred"] = m.group(1), True
    return info


def _mask(idx: Index, role: str, f: dict):
    tiers = allowed_tiers(role)
    m = np.isin(idx.tier, list(tiers))
    acl_excluded = int((~m).sum())
    if f.get("product"):
        m &= (idx.product == f["product"])
    if f.get("version"):
        vs = np.array([c["version"] for c in idx.chunks]); ev = np.array([c["env_version"] for c in idx.chunks])
        m &= ((vs == "") | (vs == f["version"])) & ((ev == "") | (ev == f["version"]))
    return m, acl_excluded


# ------------------------------------------------------------------ primitive searches
def dense_search(idx, q, mask, k, fault):
    faults.raise_if(fault, "dense_error", "all_retrieval_fail")
    qv = embed.encode_query(q)
    sims = idx.emb @ qv
    sims = np.where(mask, sims, -9)
    order = np.argsort(-sims)[:k]
    return [(int(i), float(sims[i])) for i in order if mask[i]]


def bm25_search(idx, q, mask, k, fault):
    faults.raise_if(fault, "bm25_error", "all_retrieval_fail")
    sc = idx.bm25.get_scores(tokenize(q))
    sc = np.where(mask, sc, -1)
    order = np.argsort(-sc)[:k]
    return [(int(i), float(sc[i])) for i in order if mask[i] and sc[i] > 0]


def rrf(lists, k=60):
    f = defaultdict(float)
    for lst in lists:
        for rank, (i, _) in enumerate(lst, start=1):
            f[i] += 1.0 / (k + rank)
    return sorted(f.items(), key=lambda x: -x[1])


def _rerank_text(c):
    return f"{c['title']} | {c['section']}: {c['text']}"


# ------------------------------------------------------------------ retrieval paths
def _path_dense(idx, q, mask, cfg, fault, cutoff, k):
    d = dense_search(idx, q, mask, k, fault)
    hits = [Hit(idx.chunks[i], s, "cosine", {"dense": s}) for i, s in d if s >= cutoff]
    return hits, d


def _path_bm25(idx, q, mask, cfg, fault):
    b = bm25_search(idx, q, mask, 12, fault)
    mn = cfg["retrieval"].get("bm25_min", 4.0)
    hits = [Hit(idx.chunks[i], s, "bm25", {"bm25": s}) for i, s in b if s >= mn][: cfg["retrieval"]["final_k"]]
    return hits, b


def _path_hybrid(idx, q, mask, cfg, fault, trace):
    r = cfg["retrieval"]
    faults.retriever_timeout_sleep(fault, cfg["timeouts"]["retriever_s"])
    d = b = None
    cause_d = cause_b = None
    try:
        d = dense_search(idx, q, mask, r["dense_top_k"], fault)
    except Exception as e:
        cause_d = type(e).__name__
    try:
        b = bm25_search(idx, q, mask, r["bm25_top_k"], fault)
    except Exception as e:
        cause_b = type(e).__name__
    if d is None and b is None:
        raise RuntimeError("both retrievers failed")
    path = "hybrid"
    if d is None:
        trace.fallback("fallback_bm25", "dense", "bm25_only", cause_d); path = "bm25-only"
    if b is None:
        trace.fallback("fallback_dense", "bm25", "dense_only", cause_b); path = "dense-only"
    fused = rrf([x for x in (d, b) if x is not None], r["rrf_k"])
    dmap = dict(d or []); bmap = dict(b or [])
    cand = [i for i, _ in fused[: r["rerank_candidates"]]]
    cands = [{"chunk_id": idx.chunks[i]["chunk_id"], "rrf": round(s, 4)} for i, s in fused[: r["rerank_candidates"]]]
    if not cand:
        return [], path, cands
    scores = None
    if r.get("rerank") and path == "hybrid":
        try:
            faults.raise_if(fault, "reranker_error", "all_retrieval_fail")
            with trace.span("rerank", n=len(cand)):
                scores = embed.rerank_scores(q, [_rerank_text(idx.chunks[i]) for i in cand])
        except Exception as e:
            trace.fallback("fallback_rerank", "rerank", "rrf_order", type(e).__name__); path = "hybrid-norerank"
    hits = []
    if scores is not None:
        bonus = r.get("authority_bonus", {})
        for i, s_ in zip(cand, scores):
            c = idx.chunks[i]
            adj = s_ + bonus.get(c["source_type"], 0.0)          # authority prior in logit space (manuals > wiki > tickets)
            dn = dmap.get(i)
            if adj >= r["cutoff"] or (dn is not None and dn >= r.get("dense_gate", 9.0)):   # two-signal answerability gate
                hits.append(Hit(c, adj, "rerank", {"rerank": s_, "authority_bonus": bonus.get(c["source_type"], 0.0), "dense": dn, "bm25": bmap.get(i)}))
        hits.sort(key=lambda h: -h.score)
    else:   # degraded: calibrated reranker score unavailable -> use cosine/bm25 minimums, top-3 only
        dc = r.get("degraded_cosine_cutoff", 0.5); bm = r.get("bm25_min", 4.0)
        for i in cand:
            if (dmap.get(i) is not None and dmap[i] >= dc) or (bmap.get(i) is not None and bmap[i] >= bm):
                hits.append(Hit(idx.chunks[i], dmap.get(i) or 0.0, "cosine", {"dense": dmap.get(i), "bm25": bmap.get(i)}))
        hits = hits[:3]
    return hits[: r["final_k"]], path, cands


def _timed(fn, timeout):
    fut = _pool.submit(fn)
    try:
        return fut.result(timeout=timeout)
    except FutTimeout:
        raise TimeoutError(f"retriever exceeded {timeout}s")


# ------------------------------------------------------------------ conflict / staleness resolution (V2)
def resolve_conflicts(idx: Index, hits, filters, ctx_version_pinned):
    warnings, flags, drop = [], {"conflict": False, "version_assumed": False}, set()
    groups = defaultdict(list)
    for h in hits:
        if h.chunk["topic"] and h.chunk["product"]:
            groups[(h.chunk["product"], h.chunk["topic"])].append(h)
    for (prod, topic), hs in groups.items():
        docs = {h.chunk["document_id"] for h in hs}
        if len(docs) < 2:
            continue
        # 1. deprecated sources lose to non-deprecated
        if any(h.chunk["status"] != "deprecated" for h in hs):
            for h in hs:
                if h.chunk["status"] == "deprecated":
                    drop.add(h.chunk["chunk_id"]); warnings.append(f"Deprecated source excluded: {h.chunk['title']}.")
        hs = [h for h in hs if h.chunk["chunk_id"] not in drop]
        # 2. superseded manuals lose to their successor unless the version is pinned
        cur = [h for h in hs if h.chunk["status"] == "current" and h.chunk["source_type"] in ("manual", "release_notes")]
        for h in hs:
            if h.chunk["status"] == "superseded":
                succ = idx.superseded_by.get(h.chunk["document_id"])
                if cur and not ctx_version_pinned:
                    drop.add(h.chunk["chunk_id"])
                    warnings.append(f"Superseded source excluded: {h.chunk['title']} (replaced by {succ}).")
        hs = [h for h in hs if h.chunk["chunk_id"] not in drop]
        # 3. lower-authority stale material loses to a current manual (undated/older wiki, tickets from other versions)
        if cur:
            m = cur[0].chunk
            for h in hs:
                c = h.chunk
                if c["source_type"] == "wiki" and (not c["published_at"] or c["published_at"] < m["published_at"]):
                    drop.add(c["chunk_id"]); warnings.append(f"Lower-authority source excluded (undated/older than the current manual): {c['title']}.")
                elif c["source_type"] == "ticket" and c.get("env_version") and c["env_version"] != m["version"]:
                    drop.add(c["chunk_id"])
        hs = [h for h in hs if h.chunk["chunk_id"] not in drop]
        # 4. unresolved: two different wiki articles (equal authority) or two current manual versions
        wikis = [h for h in hs if h.chunk["source_type"] == "wiki"]
        if len({h.chunk["document_id"] for h in wikis}) > 1 or len({h.chunk["document_id"] for h in cur}) > 1:
            flags["conflict"] = True
            warnings.append(f"Conflicting sources for '{topic}' with equal authority; confirm before acting.")
    kept = [h for h in hits if h.chunk["chunk_id"] not in drop]
    # superseded content actually shown (version pinned to an old release)
    for h in kept:
        if h.chunk["status"] == "superseded" and idx.superseded_by.get(h.chunk["document_id"]):
            warnings.append(f"{h.chunk['title']} is superseded by {idx.superseded_by[h.chunk['document_id']]}; check whether the customer should upgrade.")
    # version assumed: topic has several firmware versions but the agent did not give one
    if not ctx_version_pinned:
        for h in kept:
            c = h.chunk
            if c["source_type"] in ("manual", "release_notes") and c["status"] == "current" and len(idx.topic_versions.get((c["product"], c["topic"]), ())) > 1:
                flags["version_assumed"] = True
                warnings.append(f"Version not specified: answer is based on {c['product']} {c['version']} (latest). Confirm the customer's version before sending.")
                break
    flags["conflict_seen"] = bool(drop) or flags["conflict"]
    return kept, list(dict.fromkeys(warnings)), flags


# ------------------------------------------------------------------ entry point
def retrieve(idx: Index, query, role, product, version, cfg, fault, trace) -> Retrieval:
    r = cfg["retrieval"]
    with trace.span("query_prep"):
        f = prepare(idx, query, product, version, cfg)
    res = Retrieval([], "none", filters=f)
    if f["ambiguous_code"] and not f["product"]:
        res.flags["ambiguous_code"] = f["ambiguous_code"]
        trace.set(ambiguous_code=f["ambiguous_code"]["code"])
        return res
    with trace.span("access_filter") as sp:
        mask, res.acl_excluded = _mask(idx, role, f)
        sp["acl_excluded"] = res.acl_excluded; sp["candidates"] = int(mask.sum())
    if fault == "empty_retrieval":
        res.path = "empty"; return res
    timeout = cfg["timeouts"]["retriever_s"]
    primary_path = r["mode"]
    try:
        with trace.span("retrieve", mode=primary_path):
            if primary_path == "dense":
                faults.retriever_timeout_sleep(fault, timeout)
                hits, cands = _timed(lambda: _path_dense(idx, query, mask, cfg, fault, r["cutoff"], r["dense_top_k"]), timeout)
                res.path, res.candidates = "dense", [{"chunk_id": idx.chunks[i]["chunk_id"], "cosine": round(s, 3)} for i, s in cands]
            else:
                hits, res.path, res.candidates = _timed(lambda: _path_hybrid(idx, query, mask, cfg, fault, trace), timeout)
    except Exception as e:
        cause = type(e).__name__
        try:
            if primary_path == "hybrid":
                trace.fallback("fallback_dense", "hybrid", "dense_only", cause)
                with trace.span("retrieve_fallback", mode="dense"):
                    hits, _ = _path_dense(idx, query, mask, cfg, fault, r.get("degraded_cosine_cutoff", 0.5), r["dense_top_k"]); res.path = "dense-fallback"
            else:
                trace.fallback("fallback_bm25", "dense", "bm25_only", cause)
                with trace.span("retrieve_fallback", mode="bm25"):
                    hits, _ = _path_bm25(idx, query, mask, cfg, fault); res.path = "bm25-fallback"
        except Exception as e2:
            trace.fallback("fallback_none", "retrieval", "abstain", type(e2).__name__)
            res.path = "failed"; res.flags["retrieval_failed"] = True
            return res
    hits = hits[: r["final_k"]]
    if r.get("conflict_check"):
        with trace.span("conflict_check"):
            hits, res.warnings, fl = resolve_conflicts(idx, hits, f, bool(f["version"]))
            res.flags.update(fl)
    res.hits = hits
    if res.path in ("dense-fallback", "bm25-fallback", "hybrid-norerank", "bm25-only", "dense-only"):
        res.warnings.append("Degraded retrieval path in use (reduced ranking quality).")
    return res
