"""Paths, config loading, hashing helpers."""
import hashlib, json, os
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIGS = ROOT / "configs"
INDEXES = ROOT / "indexes"
LOGS = ROOT / "logs"
VERSIONS = ROOT / "versions"
RAW = ROOT / "data" / "raw"

try:  # optional .env support
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except Exception:  # pragma: no cover
    pass

os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")


def load_yaml(name: str) -> dict:
    p = CONFIGS / name if not str(name).startswith("/") else Path(name)
    with open(p) as f:
        return yaml.safe_load(f)


def version_config(version: str) -> dict:
    return load_yaml(f"{version}.yaml")


def sha(obj) -> str:
    if not isinstance(obj, (bytes, str)):
        obj = json.dumps(obj, sort_keys=True, default=str)
    if isinstance(obj, str):
        obj = obj.encode()
    return hashlib.sha256(obj).hexdigest()[:16]


def file_sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


EMBED_MODEL = "BAAI/bge-small-en-v1.5"
RERANK_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
