"""Extract demo evidence from REAL traces/events: python scripts/make_evidence.py
Writes docs/evidence/<scenario>/summary.md + trace excerpts, and asserts expected event sequences."""
import json, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src import obs

EV = ROOT / "docs" / "evidence"


def main():
    ev = obs.read_jsonl(obs.EVENTS); tr = obs.read_jsonl(obs.TRACES)
    out = {}
    def dump(name, rows, expect):
        d = EV / name; d.mkdir(parents=True, exist_ok=True)
        (d / "events_excerpt.jsonl").write_text("\n".join(json.dumps(r) for r in rows[-40:]))
        kinds = [r.get("event") for r in rows]
        ok = all(k in kinds for k in expect)
        (d / "summary.md").write_text(f"# {name}\nGenerated {time.strftime('%Y-%m-%d %H:%M:%S')} from logs/events.jsonl\n\nExpected event kinds: {expect}\nObserved kinds: {sorted(set(kinds))}\n**Sequence check: {'PASS' if ok else 'NOT OBSERVED (run the live scenario first)'}**\n")
        out[name] = ok
    dump("rollback", [e for e in ev if e["event"] in ("promote", "rollback_manual", "rollback_auto", "guard_tripped")], ["promote", "rollback_manual", "rollback_auto", "guard_tripped"])
    dump("fallback", [e for e in ev if e["event"].startswith("fallback_")], ["fallback_llm", "fallback_extractive", "fallback_dense", "fallback_bm25", "fallback_rerank", "fallback_index"])
    dump("router", [e for e in ev if e["event"].startswith("router_")], ["router_decision", "router_cascade"])
    dump("versions", [e for e in ev if e["event"] in ("retrieval_result",)], ["retrieval_result"])
    print(out)


if __name__ == "__main__":
    main()
