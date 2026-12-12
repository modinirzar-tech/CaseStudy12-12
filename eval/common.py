"""Shared evaluation helpers: golden set, relevance, retrieval metrics, Wilson CI."""
import copy, json, math, re, sys
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src.config import version_config  # noqa: E402
from src.index import get_index  # noqa: E402
from src.retrieval import retrieve  # noqa: E402
from src.obs import Trace  # noqa: E402


def norm(t):
    return re.sub(r"\s+", " ", t.lower())


def load_golden(split=None):
    items = [json.loads(l) for l in (ROOT / "eval" / "golden_set.jsonl").read_text().splitlines()]
    return [i for i in items if split in (None, "all", i["split"])]


def relevant(chunk, item):
    return chunk["document_id"] in item["expected_document_ids"] and any(p in norm(chunk["text"]) for p in item["gold_phrases"])


def retrieval_metrics(hits, item, k=5):
    top = hits[:k]
    rel = [relevant(h.chunk, item) for h in top]
    gold = item["gold_phrases"]
    found = [any(p in norm(h.chunk["text"]) and h.chunk["document_id"] in item["expected_document_ids"] for h in top) for p in gold]
    docs = {h.chunk["document_id"] for h in top}
    rr = next((1 / (i + 1) for i, r in enumerate(rel) if r), 0.0)
    return {"precision": (sum(rel) / len(top)) if top else 0.0, "recall": (sum(found) / len(gold)) if gold else None,
            "doc_recall": (len(docs & set(item["expected_document_ids"])) / len(item["expected_document_ids"])) if item["expected_document_ids"] else None,
            "mrr": rr, "n_returned": len(top)}


def run_retrieval(item, cfg, fault="none", index_name=None):
    idx, _ = get_index(index_name or cfg["index"])
    tr = Trace(cfg["version"], item["role"], fault)
    q = item["query"]
    return retrieve(idx, q, item["role"], item["product"], item["version"], cfg, fault, tr)


def with_overrides(cfg, **ov):
    c = copy.deepcopy(cfg)
    for k, v in ov.items():
        c["retrieval"][k] = v
    return c


def wilson(k, n, z=1.96):
    if n == 0:
        return (None, None)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(max(0, c - h), 3), round(min(1, c + h), 3))


def macro(vals):
    v = [x for x in vals if x is not None]
    return round(float(np.mean(v)), 4) if v else None
