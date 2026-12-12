"""Demo/test-only fault injection. Faults are raised INSIDE the real call sites so real detection code runs."""
import os, time

FAULT_MODES = ["none", "retriever_timeout", "dense_error", "bm25_error", "reranker_error", "empty_retrieval",
               "all_retrieval_fail", "index_corrupt", "primary_model_timeout", "fallback_model_timeout", "all_models_fail"]

SIM_TIMEOUT_S = 0.4   # simulated LLM timeout is shortened so the demo stays snappy; labelled "simulated" in traces


class InjectedFault(RuntimeError):
    pass


def current(explicit=None) -> str:
    m = explicit if explicit is not None else os.environ.get("FAULT_MODE", "none")
    return m if m in FAULT_MODES else "none"


def retriever_timeout_sleep(fault: str, timeout_s: float):
    """Make the primary retrieval step genuinely exceed its timeout."""
    if fault == "retriever_timeout":
        time.sleep(timeout_s + 0.3)


def raise_if(fault: str, *modes):
    if fault in modes:
        raise InjectedFault(f"injected fault: {fault}")
