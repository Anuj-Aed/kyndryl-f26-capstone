"""Trusted local supplier administration. Input JSON is read from stdin."""
import argparse
import json
from pathlib import Path
import sys

from brenner.integration import snapshot, export_evidence
from brenner.state import SupplierAdmin


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("seed", "observe-payment", "snapshot", "evidence"))
    parser.add_argument("--db", type=Path, default=Path(".portauth/brenner/state/supplier.db"))
    args = parser.parse_args()
    body = json.load(sys.stdin)
    if args.action == "seed":
        SupplierAdmin(args.db).seed(body)
    elif args.action == "observe-payment":
        SupplierAdmin(args.db).record_payment(**body)
    elif args.action == "snapshot":
        print(json.dumps(snapshot(args.db, body)))
    else:
        print(json.dumps(export_evidence(args.db, body)))


if __name__ == "__main__":
    main()
