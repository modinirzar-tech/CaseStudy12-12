"""python -m src.cli status|history|rollback|promote <v>|run '<ticket>' [--role ..]"""
import argparse, json, sys
from . import versioning, obs


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status"); sub.add_parser("history")
    rb = sub.add_parser("rollback"); rb.add_argument("--reason", default="operator request")
    pr = sub.add_parser("promote"); pr.add_argument("version"); pr.add_argument("--force", action="store_true")
    ru = sub.add_parser("run"); ru.add_argument("ticket"); ru.add_argument("--role", default="L1 agent"); ru.add_argument("--version"); ru.add_argument("--fault")
    a = ap.parse_args()
    if a.cmd == "status":
        r = versioning.load()
        print(json.dumps({"active": r["active"], "last_known_good": r["last_known_good"], "versions": r["versions"]}, indent=2, default=str))
    elif a.cmd == "history":
        for h in versioning.load()["history"][-30:]:
            print(h)
    elif a.cmd == "rollback":
        print(versioning.rollback("manual", a.reason)[1])
    elif a.cmd == "promote":
        print(versioning.promote(a.version, a.force)[1])
    elif a.cmd == "run":
        from . import pipeline
        o = pipeline.run(a.ticket, a.role, pipeline_version=a.version, fault=a.fault, source="cli")
        print(o["status"], "|", o["pipeline_version"], "|", o["route"].get("model"), "|", o["latency_ms"], "ms")
        print(o["draft"])
        for w in o["warnings"]:
            print(" !", w["level"], w["text"])


if __name__ == "__main__":
    main()
