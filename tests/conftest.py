import os, sys, json, shutil
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["LLM_MODE"] = "offline"          # deterministic, free, no network: tests never call a real LLM
os.environ["FAULT_MODE"] = "none"

from src import obs, versioning, pipeline  # noqa: E402
from src.resilience import BREAKERS  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _warm():
    for n in ("v1", "v2"):
        assert (ROOT / "indexes" / n / "meta.json").exists(), "build indexes first: python scripts/build_index.py --version all"
    pipeline.warmup()


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """Each test gets its own registry + logs, and fresh circuit breakers."""
    monkeypatch.setattr(obs, "TRACES", tmp_path / "traces.jsonl")
    monkeypatch.setattr(obs, "EVENTS", tmp_path / "events.jsonl")
    monkeypatch.setattr(obs, "FEEDBACK", tmp_path / "feedback.jsonl")
    monkeypatch.setattr(versioning, "REG", tmp_path / "registry.json")
    for b in BREAKERS.values():
        b.reset()
    yield tmp_path


def run(q, role="L1 agent", version="v2", **kw):
    return pipeline.run(q, role, kw.pop("product", None), kw.pop("ver", None), pipeline_version=version, source=kw.pop("source", "test"), **kw)
