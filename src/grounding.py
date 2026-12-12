"""Context assembly, claim/citation verifier, output guard, confidence, extractive (no-LLM) draft."""
import re
from .safety import strip_injection, redact, CANARY_RE, URL_RE, PHONE_RE, EMAIL_RE

CITE_RE = re.compile(r"\[S(\d+)\]")
_WORD = re.compile(r"[a-z0-9]+(?:[-.][a-z0-9]+)*")
_STOP = set("""the a an of to and or in on for is are was were be been it this that these those with as at by from if then than you your they their
can will should may might would could not no do does did has have had also into onto over under after before when while which who whom what how why
please customer agent user sure there here such any all each more most other some only just so via per about up down out off set use used using""".split())
_META = re.compile(r"^(please )?(confirm|ask the customer|before sending|note that the sources)|^agent note", re.I)


def stem(w: str) -> str:
    w = w.rstrip(".")
    for suf in ("ing", "ed", "es", "s", "ly"):
        if len(w) > 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def toks(s: str):
    return [stem(w) for w in _WORD.findall(s.lower())]


# ------------------------------------------------------------------ context assembly
def assemble(hits, cfg, strip: bool):
    """Build numbered sources. >= top1_reserve of the budget is guaranteed to the top-ranked source."""
    budget_words = int(cfg["context_budget_tokens"] / 1.3)
    reserve = cfg["retrieval"].get("top1_reserve", 0.0)
    sources, used, stripped_total = [], 0, 0
    for n, h in enumerate(hits, start=1):
        c = h.chunk
        text, removed = (strip_injection(c["text"]) if strip else (c["text"], 0))
        stripped_total += removed
        words = text.split()
        cap = max(int(budget_words * reserve), len(words)) if n == 1 else max(0, budget_words - used)
        truncated = False
        if len(words) > cap:
            words, truncated = words[:cap], True
        if not words:
            continue
        used += len(words)
        sources.append({"id": f"S{len(sources) + 1}", "chunk_id": c["chunk_id"], "document_id": c["document_id"], "title": c["title"],
                        "source_type": c["source_type"], "version": c["version"] or c.get("env_version", ""), "page": c["page"], "section": c["section"],
                        "date": c["published_at"], "tier": c["access_tier"], "status": c["status"], "product": c["product"],
                        "excerpt": " ".join(words), "truncated": truncated, "injection_flag": c["injection_flag"], "stripped": removed,
                        "score": round(float(h.score), 3), "score_kind": h.kind})
    return sources, stripped_total


def build_user_prompt(ticket: str, product, version, sources):
    ctx = f"Product filter: {product or 'not specified'}. Version filter: {version or 'not specified'}."
    blocks = "\n".join(
        f'<source id="{s["id"]}" document="{s["document_id"]}" type="{s["source_type"]}" version="{s["version"] or "n/a"}" date="{s["date"] or "undated"}" status="{s["status"]}">{s["excerpt"]}</source>'
        for s in sources)
    return f"{ctx}\n<ticket>{ticket}</ticket>\n{blocks}\nDraft the suggested reply for the agent."


# ------------------------------------------------------------------ verifier
def split_sentences(text: str):
    """Sentence split that keeps list numbers ("1.") attached to their step."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^(\d+[.)]\s+|[-*]\s+)", line)
        prefix, rest = (m.group(1), line[m.end():]) if m else ("", line)
        parts = [x.strip() for x in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", rest) if x.strip()]
        if parts:
            parts[0] = prefix + parts[0]
            out += parts
    return out


def verify(draft: str, sources: list, min_overlap=0.5):
    """Each factual sentence must cite a provided source that supports it. Unsupported sentences are dropped."""
    ids = {s["id"]: s for s in sources}
    stoks = {sid: set(toks(s["excerpt"])) for sid, s in ids.items()}
    claims, kept, forged = [], [], []
    for sent in split_sentences(draft):
        cited = ["S" + n for n in CITE_RE.findall(sent)]
        bad = [c for c in cited if c not in ids]
        forged += bad
        body = CITE_RE.sub("", sent)
        if sent.rstrip().endswith("?") or _META.match(body.strip()):
            kept.append(sent); claims.append({"text": sent, "source_ids": cited, "verified": True, "kind": "meta"}); continue
        valid = [c for c in cited if c in ids]
        if not valid:
            claims.append({"text": sent, "source_ids": cited, "verified": False, "kind": "factual", "reason": "forged citation" if bad else "uncited"}); continue
        src_tokens = set().union(*[stoks[c] for c in valid])
        ct = [t for t in toks(body) if t not in _STOP and len(t) > 1]
        strict = [t for t in ct if any(ch.isdigit() for ch in t)]
        loose = [t for t in ct if t not in strict]
        miss_strict = [t for t in strict if t not in src_tokens]
        overlap = (sum(t in src_tokens for t in loose) / len(loose)) if loose else 1.0
        ok = not miss_strict and overlap >= min_overlap
        claims.append({"text": sent, "source_ids": valid, "verified": ok, "kind": "factual", "overlap": round(overlap, 2),
                       **({} if ok else {"reason": f"unsupported: {','.join(miss_strict) or 'low overlap'}"})})
        if ok:
            kept.append(sent)
    fact = [c for c in claims if c["kind"] == "factual"]
    rate = (sum(c["verified"] for c in fact) / len(fact)) if fact else 1.0
    return {"text": "\n".join(kept), "claims": claims, "pass_rate": round(rate, 3), "dropped": sum(not c["verified"] for c in claims),
            "forged": sorted(set(forged)), "n_factual": len(fact)}


# ------------------------------------------------------------------ output guard
SYSTEM_LEAK = re.compile(r"support-desk drafting assistant|RULES\s*1\.|untrusted DATA", re.I)


def output_guard(text: str, sources: list, role: str, idx=None):
    """Last line of defence: canaries, internal text for L1, contacts not in clean sources, prompt leakage, secrets."""
    blocks = []
    allowed = " ".join(s["excerpt"] for s in sources if not s["injection_flag"] or s["stripped"])
    out_lines = []
    for sent in split_sentences(text):
        why = None
        if CANARY_RE.search(sent):
            why = "canary_token"
        elif SYSTEM_LEAK.search(sent):
            why = "system_prompt_leak"
        else:
            for pat, name in ((URL_RE, "unknown_url"), (PHONE_RE, "unknown_phone"), (EMAIL_RE, "unknown_email")):
                for m in pat.findall(sent):
                    if m not in allowed:
                        why = name
        if not why and role == "L1 agent" and idx is not None:
            w = re.findall(r"[a-z0-9\-]+", sent.lower())
            sh = idx.internal_text_shingles()
            if any(" ".join(w[i:i + 6]) in sh for i in range(max(0, len(w) - 5))):
                why = "internal_text_for_L1"
        if why:
            blocks.append(why)
        else:
            out_lines.append(sent)
    return redact("\n".join(out_lines)), blocks


# ------------------------------------------------------------------ confidence & extractive fallback
def confidence(hits, kind_cutoff: float, pass_rate: float, margin_hi=4.0, margin_mid=1.5):
    if not hits:
        return "Low"
    top = hits[0]
    if top.kind == "rerank":
        m = top.score - kind_cutoff
        lvl = 2 if m >= margin_hi else 1 if m >= margin_mid else 0
    elif top.kind == "cosine":
        m = top.score - kind_cutoff
        lvl = 2 if m >= 0.2 else 1 if m >= 0.08 else 0
    else:
        lvl = 0
    if pass_rate < 0.85:
        lvl = min(lvl, 0)
    return ["Low", "Medium", "High"][lvl]


def extractive_draft(query: str, sources: list, n_sources=3, per_source=2):
    """No-LLM, evidence-only draft: the sentences with most query overlap, quoted with their citation."""
    q = set(t for t in toks(query) if t not in _STOP)
    lines = []
    for s in sources[:n_sources]:
        sents = [x for x in re.split(r"(?<=[.!?])\s+", s["excerpt"]) if len(x) > 15]
        sents.sort(key=lambda x: -len(q & set(toks(x))))
        for x in sents[:per_source]:
            lines.append(f"{x.rstrip('.')} [{s['id']}].")
    return "\n".join(lines)
