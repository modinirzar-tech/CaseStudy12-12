"""python scripts/switch_version.py --to v1|v2 [--force]  (promote or roll back with an audit event)"""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import versioning

ap = argparse.ArgumentParser(); ap.add_argument("--to", required=True); ap.add_argument("--force", action="store_true"); ap.add_argument("--reason", default="cli switch")
a = ap.parse_args()
r = versioning.load()
if a.to == r["last_known_good"] and a.to != r["active"]:
    print(versioning.rollback("manual", a.reason)[1])
else:
    print(versioning.promote(a.to, force=a.force or a.to == "v1")[1])
