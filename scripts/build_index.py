"""python scripts/build_index.py --version v1|v2|all  (builds from the same frozen corpus; writes index hash + last-known-good copy)"""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src.index import build_index
ap = argparse.ArgumentParser(); ap.add_argument("--version", default="all"); a = ap.parse_args()
for v in (["v1", "v2"] if a.version == "all" else [a.version]):
    m = build_index(v); bad = [r for r in m["ingestion_report"] if r["status"] != "ok"]
    print(f"{v}: {m['n_chunks']} chunks, index_hash={m['index_hash']}, corpus_hash={m['corpus_hash']}, ingestion issues={len(bad)}")
