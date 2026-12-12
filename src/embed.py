"""Lazy singleton loaders for the local embedding model and cross-encoder (thread-safe)."""
import threading
import numpy as np
from .config import EMBED_MODEL, RERANK_MODEL, QUERY_PREFIX

_lock = threading.Lock()
_emb = None
_rr = None


def embedder():
    global _emb
    with _lock:
        if _emb is None:
            from sentence_transformers import SentenceTransformer
            _emb = SentenceTransformer(EMBED_MODEL)
        return _emb


def reranker():
    global _rr
    with _lock:
        if _rr is None:
            from sentence_transformers import CrossEncoder
            _rr = CrossEncoder(RERANK_MODEL)
        return _rr


_infer_lock = threading.Lock()


def encode_docs(texts):
    with _infer_lock:
        return np.asarray(embedder().encode(texts, normalize_embeddings=True, batch_size=32, show_progress_bar=False), dtype="float32")


def encode_query(q):
    with _infer_lock:
        return np.asarray(embedder().encode([QUERY_PREFIX + q], normalize_embeddings=True, show_progress_bar=False)[0], dtype="float32")


def rerank_scores(query, passages):
    with _infer_lock:
        return [float(x) for x in reranker().predict([(query, p) for p in passages], show_progress_bar=False)]


def warmup():
    """Load both models and run one inference so the first real request is not penalised by model loading."""
    encode_query("warm up")
    rerank_scores("warm up", ["warm up passage"])
