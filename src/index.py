"""Build / load / verify versioned indexes. Index hash = corpus + embeddings + model; a last-known-good copy is kept."""
import json, re, shutil, time
from collections import defaultdict
import numpy as np
from rank_bm25 import BM25Okapi
from .config import INDEXES, EMBED_MODEL, sha, version_config
from .ingest import load_corpus, chunk_fixed, chunk_structured, validate_chunks
from . import embed

CODE_RE = re.compile(r"\b[A-Z]{1,2}-\d{3,4}\b")
_TOK = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*")


def tokenize(t: str):
    out = []
    for w in _TOK.findall(t.lower()):
        w = w.rstrip(".")
        out.append(w)
        if re.search(r"[-_.]", w):
            out += [p for p in re.split(r"[-_.]", w) if p]
    return out


class IndexCorrupt(RuntimeError):
    pass


def _embed_text(c, strategy):
    return c["text"] if strategy == "fixed" else f"{c['title']} | {c['section']}: {c['text']}"


def build_index(name: str, cfg: dict | None = None) -> dict:
    cfg = cfg or version_config(name)
    docs, report = load_corpus()
    ch = cfg["chunking"]
    chunks = chunk_fixed(docs, ch["words"], ch.get("overlap", 0)) if ch["strategy"] == "fixed" else chunk_structured(docs, ch["max_words"], ch.get("overlap_words", 0))
    validate_chunks(chunks)
    emb = embed.encode_docs([_embed_text(c, ch["strategy"]) for c in chunks])
    d = INDEXES / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "chunks.jsonl").write_text("\n".join(json.dumps(c) for c in chunks))
    np.save(d / "emb.npy", emb)
    meta = {"name": name, "n_chunks": len(chunks), "embedding_model": EMBED_MODEL, "chunking": ch,
            "corpus_hash": sha([c["text"] for c in chunks]), "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "ingestion_report": report}
    meta["index_hash"] = sha({"c": (d / "chunks.jsonl").read_text(), "e": emb.tobytes().hex()[:200000], "m": EMBED_MODEL})
    (d / "meta.json").write_text(json.dumps(meta, indent=2))
    lkg = INDEXES / f"{name}.lkg"
    if lkg.exists():
        shutil.rmtree(lkg)
    shutil.copytree(d, lkg)
    return meta


class Index:
    def __init__(self, path, expected_hash=None):
        self.path = path
        meta = json.loads((path / "meta.json").read_text())
        chunks_txt = (path / "chunks.jsonl").read_text()
        emb = np.load(path / "emb.npy")
        h = sha({"c": chunks_txt, "e": emb.tobytes().hex()[:200000], "m": meta["embedding_model"]})
        if h != (expected_hash or meta["index_hash"]):
            raise IndexCorrupt(f"index hash mismatch at {path.name}")
        self.meta = meta
        self.hash = h
        self.chunks = [json.loads(l) for l in chunks_txt.splitlines()]
        self.emb = emb
        self.bm25 = BM25Okapi([tokenize(c["title"] + " " + c["section"] + " " + c["text"]) for c in self.chunks])
        self.tier = np.array([c["access_tier"] for c in self.chunks])
        self.product = np.array([c["product"] for c in self.chunks])
        # metadata maps
        self.superseded_by = {c["supersedes"]: c["document_id"] for c in self.chunks if c["supersedes"]}
        self.code_products = defaultdict(set)
        for c in self.chunks:
            for code in CODE_RE.findall(c["text"] + " " + c.get("error_code", "")):
                if c["product"]:
                    self.code_products[code.upper()].add(c["product"])
        self.products = sorted({c["product"] for c in self.chunks if c["product"]})
        self.versions = defaultdict(set)
        for c in self.chunks:
            if c["version"]:
                self.versions[c["product"]].add(c["version"])
        self.topic_versions = defaultdict(set)
        for c in self.chunks:
            if c["source_type"] in ("manual", "release_notes") and c["topic"]:
                self.topic_versions[(c["product"], c["topic"])].add(c["version"])
        self.internal_shingles = None

    def internal_text_shingles(self, n=6):
        if self.internal_shingles is None:
            s = set()
            for c in self.chunks:
                if c["access_tier"] == "internal":
                    w = re.findall(r"[a-z0-9\-]+", c["text"].lower())
                    s.update(" ".join(w[i:i + n]) for i in range(max(0, len(w) - n + 1)))
            self.internal_shingles = s
        return self.internal_shingles


_cache: dict = {}


def get_index(name: str, fault: str = "none"):
    """Load an index; on corruption fall back to last-known-good. Returns (Index, fallback_info|None)."""
    key = (name, fault == "index_corrupt")
    path, lkg = INDEXES / name, INDEXES / f"{name}.lkg"
    if fault != "index_corrupt" and name in _cache:
        return _cache[name], None
    try:
        idx = Index(path, expected_hash="corrupt" if fault == "index_corrupt" else None)
        _cache[name] = idx
        return idx, None
    except Exception as e:
        info = {"cause": type(e).__name__, "primary": name}
        idx = Index(lkg)   # raises if lkg is also bad -> caller abstains
        info["loaded"] = f"{name}.lkg"
        return idx, info
