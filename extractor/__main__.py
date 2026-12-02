"""Allow ``python3 -m extractor`` from the parent directory."""

from extractor.extractor import main

if __name__ == "__main__":
    raise SystemExit(main())
