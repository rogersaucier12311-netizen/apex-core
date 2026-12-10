"""Small read-only CLI for local audit verification."""
import argparse, json
from .audit import AuditJournal

def main(argv=None):
    parser = argparse.ArgumentParser(prog="alar", description="Apex Local Agent Runtime utilities")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("audit-verify", help="verify local SQLite hash chain")
    verify.add_argument("--db", required=True, help="path to ALAR audit SQLite database")
    args = parser.parse_args(argv)
    result = AuditJournal(args.db).verify()
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0 if result["valid"] else 2

if __name__ == "__main__":
    raise SystemExit(main())
