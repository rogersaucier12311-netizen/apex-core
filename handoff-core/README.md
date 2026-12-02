# AGIOS Engineering Handoff Core 0.1.0

Standard-library-only, local-first reference implementation. This is an isolated baseline; it does not overwrite or claim to merge existing AGIOS 0.4.0, MOSA, Atomic Extractor, workforce, gateway, or Dashboard code.

Run:
```bash
python -m unittest discover -s tests -v
python -m agios.cli --db ./state/continuity.db init
python -m agios.cli --db ./state/continuity.db health
python -m agios.cli --db ./state/continuity.db add-source ./README.md
```

No network calls, model calls, cloud services, external actions, or file deletion.
SQLite is the sole event authority. Graph tables are rebuildable projections.
