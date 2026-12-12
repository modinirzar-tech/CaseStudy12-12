"""Ingestion + chunking. PDFs (page-aware), wiki Markdown (front-matter), tickets JSON -> Chunk dicts."""
import json, re
from pathlib import Path
from pypdf import PdfReader
import yaml
from .config import RAW, sha
from .safety import redact, scan_injection, SECRET_RE


def norm(t: str) -> str:
    return re.sub(r"\s+", " ", t).strip()


def wcount(t: str) -> int:
    return len(t.split())


# ------------------------------------------------------------------ loaders
def load_pdf(path: Path, report: list):
    meta_p = Path(str(path) + ".meta.json")
    try:
        reader = PdfReader(str(path))
        pages = [(p.extract_text() or "") for p in reader.pages]
        meta = json.loads(meta_p.read_text()) if meta_p.exists() else {"sections": [], "doc_id": path.stem}
    except Exception as e:
        report.append({"file": path.name, "status": "quarantined", "error": type(e).__name__})
        return None
    if not meta_p.exists():
        report.append({"file": path.name, "status": "quarantined", "error": "missing_metadata_sidecar"}); return None
    if not any(len(p.strip()) > 20 for p in pages):
        report.append({"file": path.name, "status": "quarantined", "error": "no_extractable_text"})
        return None
    # remove repeated headers/footers + page numbers
    lines_per_page = [[l.strip() for l in p.splitlines() if l.strip()] for p in pages]
    from collections import Counter
    cnt = Counter(l for ls in lines_per_page for l in set(ls))
    repeated = {l for l, c in cnt.items() if c >= max(2, len(pages) * 0.5)}
    secs = []
    sec_meta = {s["page"]: s for s in meta["sections"]}
    for i, ls in enumerate(lines_per_page, start=1):
        ls = [l for l in ls if l not in repeated and not re.fullmatch(r"Page \d+( of \d+)?", l)]
        if len("".join(ls)) < 20:
            report.append({"file": path.name, "page": i, "status": "unreadable_page_flagged"}); continue
        sm = sec_meta.get(i, {"heading": ls[0], "topic": ""})
        body = norm(" ".join(l for l in ls if l != sm["heading"] and not l.startswith(sm["heading"][:20])) )
        secs.append({"heading": sm["heading"], "topic": sm["topic"], "page": i, "text": body})
    doc = {k: meta[k] for k in ("doc_id", "source_type", "title", "product", "version", "published_at", "status", "supersedes", "tier", "license")}
    doc["uri"] = f"doc://{meta['doc_id']}"; doc["sections"] = secs
    report.append({"file": path.name, "status": "ok", "pages": len(pages), "sections": len(secs)})
    return doc


def load_wiki(path: Path, report: list):
    raw = path.read_text()
    m = re.match(r"---\n(.*?)\n---\n(.*)", raw, re.S)
    if not m:
        report.append({"file": path.name, "status": "quarantined", "error": "no_frontmatter"}); return None
    try:
        fm = yaml.safe_load(m.group(1)); body = m.group(2)
        fm["id"], fm["title"]
    except Exception as e:
        report.append({"file": path.name, "status": "quarantined", "error": f"bad_frontmatter:{type(e).__name__}"}); return None
    secs = []
    for part in re.split(r"\n(?=## )", body):
        mm = re.match(r"## (.+?)\n(.*)", part, re.S)
        if mm:
            secs.append({"heading": mm.group(1).strip(), "topic": fm.get("topic", ""), "page": None, "text": mm.group(2).strip()})
    report.append({"file": path.name, "status": "ok", "sections": len(secs)})
    return {"doc_id": fm["id"], "source_type": "wiki", "title": fm["title"], "product": fm.get("product", ""), "version": "",
            "published_at": str(fm.get("updated") or ""), "status": fm.get("status", "current"), "supersedes": "",
            "tier": fm.get("access_tier", "public"), "license": fm.get("license", "synthetic"),
            "uri": f"doc://{fm['id']}", "sections": secs}


def load_tickets(path: Path, report: list):
    docs = []
    for t in json.loads(path.read_text()):
        text = (f"Ticket {t['id']}. Subject: {t['subject']}. Symptom: {t['body']} "
                f"Environment: {t['product']} firmware/version {t['firmware']}. Resolution: {t['resolution_summary']}")
        docs.append({"doc_id": f"ticket_{t['id']}", "source_type": "ticket", "title": f"{t['id']}: {t['subject']}",
                     "product": t["product"], "version": "", "published_at": t["date"], "status": "current", "supersedes": "",
                     "tier": t.get("access_tier", "public"), "license": "synthetic", "uri": f"doc://ticket_{t['id']}",
                     "env_version": t["firmware"], "error_code": t.get("error_code", ""),
                     "sections": [{"heading": "Resolution record", "topic": t.get("topic", ""), "page": None, "text": text}]})
    report.append({"file": path.name, "status": "ok", "tickets": len(docs)})
    return docs


def load_corpus():
    """Returns (docs, ingestion_report). Malformed files are quarantined, never crash the build."""
    report, docs = [], []
    for p in sorted((RAW / "manuals").glob("*.pdf")):
        d = load_pdf(p, report)
        if d: docs.append(d)
    for p in sorted((RAW / "wiki").glob("*.md")):
        d = load_wiki(p, report)
        if d: docs.append(d)
    tp = RAW / "tickets" / "tickets.json"
    if tp.exists():
        docs += load_tickets(tp, report)
    # dedupe by content hash
    seen, out = set(), []
    for d in docs:
        h = sha(" ".join(s["text"] for s in d["sections"]))
        if h in seen:
            report.append({"file": d["doc_id"], "status": "duplicate_dropped"}); continue
        seen.add(h); out.append(d)
    return out, report


# ------------------------------------------------------------------ chunking
def _mk(doc, idx, heading, topic, page, text, kind):
    flagged, hits = scan_injection(text)
    secret = bool(SECRET_RE.search(text))
    return {
        "chunk_id": f"{doc['doc_id']}:{kind}{idx}", "document_id": doc["doc_id"], "source_type": doc["source_type"],
        "title": doc["title"], "product": doc["product"], "version": doc.get("version", ""),
        "env_version": doc.get("env_version", ""), "published_at": doc.get("published_at", ""), "status": doc["status"],
        "supersedes": doc.get("supersedes", ""), "access_tier": doc["tier"], "uri": doc["uri"],
        "page": page, "section": heading, "topic": topic, "error_code": doc.get("error_code", ""),
        "injection_flag": flagged, "injection_hits": hits, "had_secret": secret,
        "text": redact(text), "license": doc.get("license", "synthetic"),
    }


def chunk_fixed(docs, words=300, overlap=0):
    """V1: ignore structure; slide a fixed window over the concatenated document."""
    out = []
    for d in docs:
        toks, spans = [], []  # token, (heading, topic, page)
        for s in d["sections"]:
            for w in s["text"].split():
                toks.append(w); spans.append((s["heading"], s["topic"], s["page"]))
        i, n = 0, 0
        while i < len(toks):
            j = min(len(toks), i + words)
            h, t, p = spans[i]
            out.append(_mk(d, n, h, t, p, " ".join(toks[i:j]), "f")); n += 1
            if j == len(toks): break
            i = j - overlap
    return out


def _split_steps(text: str, max_words: int, overlap: int):
    """Split at sentence/step boundaries, never mid-sentence."""
    sents = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", text)
    out, cur = [], []
    for s in sents:
        if cur and wcount(" ".join(cur + [s])) > max_words:
            out.append(" ".join(cur)); cur = cur[-1:] if overlap and wcount(cur[-1]) <= overlap else []
        cur.append(s)
    if cur: out.append(" ".join(cur))
    return out


def chunk_structured(docs, max_words=220, overlap_words=25):
    """V2: one chunk per section/ticket; oversized sections split on sentence boundaries with a continuation marker."""
    out = []
    for d in docs:
        n = 0
        for s in d["sections"]:
            parts = [s["text"]] if wcount(s["text"]) <= max_words else _split_steps(s["text"], max_words, overlap_words)
            for k, p in enumerate(parts):
                txt = p if k == 0 else f"(continued: {s['heading']}) {p}"
                out.append(_mk(d, n, s["heading"], s["topic"], s["page"], txt, "s")); n += 1
    return out


def validate_chunks(chunks):
    ids = [c["chunk_id"] for c in chunks]
    assert len(ids) == len(set(ids)), "duplicate chunk ids"
    for c in chunks:
        assert c["text"].strip(), f"empty chunk {c['chunk_id']}"
        assert c["access_tier"] in ("public", "internal"), c["chunk_id"]
        assert not SECRET_RE.search(c["text"]), f"secret leaked into chunk {c['chunk_id']}"
    return True
