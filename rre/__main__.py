"""Allow ``python3 -m rre`` from the parent directory."""

from rre.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
