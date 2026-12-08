#!/usr/bin/env python3
"""Tests for apply-decisions + cutover (Dec 8, 2026, W4 lane).

Covers: :func:`one_store.apply_near_dup_decisions` on a small store
built by the existing migration path (``migrate_from_pair`` from a
small hand-built pair — the real migration, not the 280 MB staged
file), idempotency, the expected-head guard, the rule-version guard,
ledger events per decision; :func:`one_store.cutover` pass/fail
(tampered store writes nothing, non-zero CLI exit), the
``CANONICAL_STORE.json`` pointer contents, and the non-destructive
rollback path.

The fixture is 9 atoms in 5 independent clusters (distinct
vocabulary per cluster, so no cross-cluster candidates):

* cluster 1 — identical normalised text, different case/punctuation
  (``same_norm_hash``) -> 1 auto-merge;
* cluster 2 — 50 words, last word changed (Jaccard 45/47 = 0.957)
  -> 1 auto-merge;
* cluster 3 — 100 words, one middle word changed (Jaccard 91/101
  = 0.901) -> 1 needs_review flag;
* cluster 4 — 30 words, reversed word order (Jaccard 0, SimHash
  Hamming 0) -> 1 needs_review flag (SimHash path);
* cluster 5 — one unrelated atom -> no decision.

Expected apply-decisions counts: assessed 9, auto_merged 2,
needs_review 2, unchanged 5. The replay order is sorted id (see
``_decide_for_apply``), so exactly one decision per cluster lands
on the later-sorting atom, whichever atom that is.
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import one_store
from one_store import OneStoreError

# /tmp is a 512 MB tmpfs here — test temp dirs live on the workspace
# disk instead (same pattern as tests/test_migration.py).
TEST_TMP_ROOT = Path.home() / "workspace" / ".one-store-test-tmp"
TEST_TMP_ROOT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("TMPDIR", str(TEST_TMP_ROOT))

RUN_ID = "run-cutover-test"

# Minimal pair DDL: only what migrate_from_pair / verify_migration /
# verify_cutover read (atoms + sources + FTS5 + near-dup index in the
# lib; events + links in the continuity DB). The pair is built by
# hand here so the test stays inside one-store's own code and does
# not import dual-db/.
PAIR_LIB_DDL = """
CREATE TABLE atoms(
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    atom_type TEXT NOT NULL,
    source_path TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    source_offset INTEGER,
    run_id TEXT NOT NULL,
    extracted_at TEXT NOT NULL,
    defensive INTEGER NOT NULL DEFAULT 0,
    quality_reason TEXT,
    supersedes TEXT REFERENCES atoms(id),
    extractor_version TEXT,
    confidence REAL,
    norm_hash TEXT,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK(status IN ('active', 'superseded',
                         'contradicted', 'needs_review')),
    valid_from TEXT,
    valid_to TEXT
);
CREATE TABLE sources(
    source_sha256 TEXT NOT NULL,
    source_path TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    atom_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(source_sha256, source_path)
);
CREATE VIRTUAL TABLE atoms_fts USING fts5(
    content, content='atoms', content_rowid='rowid', tokenize='unicode61');
CREATE TRIGGER atoms_ai AFTER INSERT ON atoms BEGIN
    INSERT INTO atoms_fts(rowid, content) VALUES (new.rowid, new.content);
END;
CREATE TRIGGER atoms_ad AFTER DELETE ON atoms BEGIN
    INSERT INTO atoms_fts(atoms_fts, rowid, content)
        VALUES ('delete', old.rowid, old.content);
END;
CREATE TRIGGER atoms_au AFTER UPDATE ON atoms BEGIN
    INSERT INTO atoms_fts(atoms_fts, rowid, content)
        VALUES ('delete', old.rowid, old.content);
    INSERT INTO atoms_fts(rowid, content) VALUES (new.rowid, new.content);
END;
CREATE TABLE atom_shingles(
    atom_id TEXT NOT NULL REFERENCES atoms(id),
    shingle TEXT NOT NULL,
    PRIMARY KEY(atom_id, shingle)
);
CREATE TABLE atom_simhash(
    atom_id TEXT PRIMARY KEY REFERENCES atoms(id),
    simhash INTEGER NOT NULL,
    b0 INTEGER NOT NULL,
    b1 INTEGER NOT NULL,
    b2 INTEGER NOT NULL,
    b3 INTEGER NOT NULL
);
"""

PAIR_CONT_DDL = """
CREATE TABLE events(
    id TEXT UNIQUE NOT NULL,
    seq INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE TABLE links(
    from_atom TEXT NOT NULL,
    to_atom TEXT NOT NULL,
    relation TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(from_atom, to_atom, relation)
);
"""


def fixture_atoms():
    """The 9 fixture atoms (see module docstring for the design)."""
    t1a = ("The XOVEI router scores each atom for capability and "
           "performance and health before routing the proposal to a "
           "worker.")
    t1b = ("THE XOVEI ROUTER SCORES EACH ATOM FOR CAPABILITY AND "
           "PERFORMANCE AND HEALTH BEFORE ROUTING THE PROPOSAL TO A "
           "WORKER!")
    t2a = " ".join("meridian%02d" % i for i in range(50))
    t2b = " ".join("meridian%02d" % i for i in range(49)) + " meridian99"
    words3 = ["harbor%02d" % i for i in range(100)]
    t3a = " ".join(words3)
    words3[50] = "harbor77"
    t3b = " ".join(words3)
    t4a = " ".join("copper%02d" % i for i in range(30))
    t4b = " ".join("copper%02d" % i for i in reversed(range(30)))
    t5 = " ".join("summit%02d" % i for i in range(20))
    specs = [
        (t1a, "/s/c1.md", "a" * 64),
        (t1b, "/s/c1.md", "a" * 64),
        (t2a, "/s/c2.md", "b" * 64),
        (t2b, "/s/c2.md", "b" * 64),
        (t3a, "/s/c3.md", "c" * 64),
        (t3b, "/s/c3.md", "c" * 64),
        (t4a, "/s/c4.md", "d" * 64),
        (t4b, "/s/c4.md", "d" * 64),
        (t5, "/s/c5.md", "e" * 64),
    ]
    return [one_store.make_atom(content, "text", path, sha, RUN_ID,
                                "2026-12-08T00:00:00Z")
            for content, path, sha in specs]


def write_jsonl(atoms, path):
    with open(path, "w", encoding="utf-8") as fh:
        for a in atoms:
            fh.write(json.dumps(a, sort_keys=True) + "\n")


def build_small_pair(directory, atoms):
    """Hand-build a minimal dual-db pair from the fixture atoms.

    Lib: atoms + sources + near-dup index + FTS (via triggers).
    Continuity: one ``atom_stored`` event per atom + one ``ingest``
    summary event, hash-chained with the same envelope one-store
    uses (so the pair's chain verifies and migrates verbatim).
    """
    lib_path = Path(directory) / "atomic_library.db"
    cont_path = Path(directory) / "continuity.db"
    lconn = sqlite3.connect(str(lib_path))
    lconn.executescript(PAIR_LIB_DDL)
    counts: dict[tuple[str, str], int] = {}
    for a in atoms:
        lconn.execute(
            "INSERT INTO atoms(id, content, content_hash, atom_type,"
            " source_path, source_sha256, source_offset, run_id,"
            " extracted_at, defensive, quality_reason, supersedes,"
            " extractor_version, confidence, norm_hash, status,"
            " valid_from, valid_to) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (a["id"], a["content"], a["content_hash"], a["atom_type"],
             a["source_path"], a["source_sha256"], a["source_offset"],
             a["run_id"], a["extracted_at"],
             1 if a["quality"]["defensive"] else 0,
             a["quality"]["reason"], a.get("supersedes"),
             a["extractor_version"], a["confidence"],
             one_store.near_dup.normalised_hash(a["content"]),
             "active", None, None))
        key = (a["source_sha256"], a["source_path"])
        counts[key] = counts.get(key, 0) + 1
        one_store.near_dup.index_atom(lconn, a["id"], a["content"])
    for (sha, path), n in sorted(counts.items()):
        lconn.execute(
            "INSERT INTO sources(source_sha256, source_path, first_seen,"
            " last_seen, atom_count) VALUES(?, ?, ?, ?, ?)",
            (sha, path, "2026-12-08T00:00:00Z", "2026-12-08T00:00:00Z", n))
    lconn.commit()
    lconn.close()
    cconn = sqlite3.connect(str(cont_path))
    cconn.row_factory = sqlite3.Row
    cconn.executescript(PAIR_CONT_DDL)
    for a in atoms:
        one_store._append_event(cconn, "atom_stored", {
            "atom_id": a["id"], "run_id": a["run_id"],
            "source_sha256": a["source_sha256"],
            "source_path": a["source_path"],
            "atom_type": a["atom_type"],
            "defensive": bool(a["quality"]["defensive"]),
        })
    one_store._append_event(cconn, "ingest", {
        "batch": 1, "run_id": RUN_ID, "received": len(atoms),
        "stored_new": len(atoms), "skipped_duplicate": 0,
        "sources": [{"source_sha256": sha, "source_path": path}
                    for (sha, path) in sorted(counts)]})
    cconn.commit()
    cconn.close()
    return str(lib_path), str(cont_path)


class CutoverCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(
            prefix="onestore-cut-", dir=str(TEST_TMP_ROOT))
        self.dir = Path(self.tmp.name)
        self.atoms = fixture_atoms()
        self.jsonl = str(self.dir / "atoms.jsonl")
        write_jsonl(self.atoms, self.jsonl)
        self.pair_dir = self.dir / "pair"
        self.pair_dir.mkdir()
        self.lib, self.cont = build_small_pair(self.pair_dir, self.atoms)
        self.db = str(self.dir / "agios_store.db")
        report = one_store.migrate_from_pair(
            self.lib, self.cont, self.jsonl, self.db, batch_size=1000)
        self.assertTrue(report["passed"],
                        json.dumps(report["checks"], indent=2))
        self.migration_head = one_store.verify_chain(self.db)["head"]
        self.manifest = str(self.dir / "cutover.json")
        self.pointer = str(self.dir / "CANONICAL_STORE.json")

    def tearDown(self):
        self.tmp.cleanup()

    # -- helpers ------------------------------------------------------
    def _decision_events(self):
        conn = one_store.connect(self.db)
        try:
            return [json.loads(r["payload"]) for r in conn.execute(
                "SELECT payload FROM events WHERE kind = ?",
                (one_store.NEAR_DUP_DECISION_EVENT,))]
        finally:
            conn.close()

    def _apply(self):
        return one_store.apply_near_dup_decisions(
            self.db, self.migration_head)

    # -- apply-decisions ----------------------------------------------
    def test_apply_decisions_counts_statuses_links_and_ledger(self):
        result = self._apply()
        self.assertFalse(result["already_applied"])
        self.assertEqual(result["rule_version"],
                         one_store.NEAR_DUP_RULE_VERSION)
        self.assertEqual(result["assessed"], 9)
        self.assertEqual(result["auto_merged"], 2)
        self.assertEqual(result["needs_review"], 2)
        self.assertEqual(result["unchanged"], 5)
        self.assertEqual(result["skipped_producer_supersedes"], 0)
        self.assertEqual(result["decision_events"], 4)
        self.assertTrue(result["ledger_valid"])
        # Statuses: 2 superseded, 2 needs_review, 5 active.
        st = one_store.stats(self.db)
        self.assertEqual(st["by_status"],
                         {"active": 5, "needs_review": 2, "superseded": 2})
        self.assertEqual(st["needs_review"], 2)
        # Links: one alias-of per merge, one related per flag.
        conn = one_store.connect(self.db)
        try:
            links = {(r["from_atom"], r["to_atom"], r["relation"])
                     for r in conn.execute("SELECT * FROM links")}
        finally:
            conn.close()
        self.assertEqual(len(links), 4)
        self.assertEqual(
            sum(1 for _, _, rel in links if rel == "alias-of"), 2)
        self.assertEqual(
            sum(1 for _, _, rel in links if rel == "related"), 2)
        # Every decision has its own ledger event with the required
        # fields, and one summary event closes the run.
        events = self._decision_events()
        self.assertEqual(len(events), 4)
        for ev in events:
            self.assertIn(ev["decision"], ("auto_merge", "needs_review"))
            self.assertIsInstance(ev["jaccard"], float)
            self.assertIsInstance(ev["hamming"], int)
            self.assertEqual(ev["rule_version"],
                             one_store.NEAR_DUP_RULE_VERSION)
            self.assertTrue(ev["candidate_id"].startswith("atom_"))
            self.assertTrue(ev["reason"])
            # The merged atom points at its canonical atom, and the
            # candidate is the atom the link points at.
            if ev["decision"] == "auto_merge":
                self.assertIn((ev["atom_id"], ev["candidate_id"], "alias-of"),
                              links)
            else:
                self.assertIn((ev["atom_id"], ev["candidate_id"], "related"),
                              links)
        state = one_store.near_dup_decision_state(self.db)
        self.assertTrue(state["applied"])
        self.assertEqual(state["auto_merged"], 2)
        self.assertEqual(state["needs_review"], 2)
        self.assertEqual(len(state["summary_events"]), 1)
        self.assertEqual(state["summary_events"][0]["assessed"], 9)
        # Chain still valid; events = 11 (migrated) + 4 + 1 summary.
        chain = one_store.verify_chain(self.db)
        self.assertTrue(chain["valid"])
        self.assertEqual(chain["events"], 16)
        self.assertEqual(chain["head"], result["head"])

    def test_apply_decisions_idempotent(self):
        first = self._apply()
        events_before = one_store.verify_chain(self.db)["events"]
        head_before = one_store.verify_chain(self.db)["head"]
        second = self._apply()
        self.assertTrue(second["already_applied"])
        self.assertEqual(second["auto_merged"], 2)
        self.assertEqual(second["needs_review"], 2)
        self.assertEqual(second["head"], head_before)
        # Second run changed nothing: same event count, same head,
        # same statuses.
        chain = one_store.verify_chain(self.db)
        self.assertEqual(chain["events"], events_before)
        self.assertEqual(chain["head"], head_before)
        self.assertEqual(one_store.stats(self.db)["by_status"],
                         {"active": 5, "needs_review": 2, "superseded": 2})
        # The summary event still exists exactly once.
        state = one_store.near_dup_decision_state(self.db)
        self.assertEqual(len(state["summary_events"]), 1)

    def test_apply_decisions_wrong_head_refused(self):
        events_before = one_store.verify_chain(self.db)["events"]
        with self.assertRaises(OneStoreError):
            one_store.apply_near_dup_decisions(self.db, "0" * 64)
        # Refusal wrote nothing.
        self.assertEqual(one_store.verify_chain(self.db)["events"],
                         events_before)
        self.assertEqual(one_store.stats(self.db)["by_status"],
                         {"active": 9})

    def test_apply_decisions_after_run_wrong_head_refused(self):
        self._apply()
        events_before = one_store.verify_chain(self.db)["events"]
        # A different expected head after the run: unknown state.
        with self.assertRaises(OneStoreError):
            one_store.apply_near_dup_decisions(self.db, "0" * 64)
        self.assertEqual(one_store.verify_chain(self.db)["events"],
                         events_before)

    def test_apply_decisions_other_rule_version_refused(self):
        self._apply()
        # Same expected head, different rule version: the store was
        # already decided under f2-1.0; re-deciding under another
        # version is refused, not silently applied.
        with self.assertRaises(OneStoreError):
            one_store.apply_near_dup_decisions(
                self.db, self.migration_head, rule_version="f2-9.9")
        self.assertEqual(
            len(one_store.near_dup_decision_state(self.db)["summary_events"]),
            1)

    # -- cutover --------------------------------------------------------
    def test_cutover_pass_writes_manifest_and_pointer(self):
        applied = self._apply()
        store_sha_before = one_store._sha256_file(self.db)
        result = one_store.cutover(
            self.db, self.lib, self.cont,
            pointer_path=self.pointer, manifest_path=self.manifest)
        self.assertTrue(all(c["passed"] for c in result["checks"].values()),
                        json.dumps(result["checks"], indent=2))
        self.assertEqual(set(result["checks"]),
                         {"C-%d" % i for i in range(1, 11)})
        manifest = json.loads(Path(self.manifest).read_text())
        self.assertEqual(manifest["store_path"], self.db)
        self.assertEqual(manifest["store_sha256"], store_sha_before)
        self.assertEqual(manifest["store_bytes"], Path(self.db).stat().st_size)
        self.assertEqual(manifest["schema_version"], "onestore-1")
        self.assertEqual(manifest["ledger_head"], applied["head"])
        self.assertEqual(manifest["ledger_events"], 16)
        self.assertEqual(manifest["pair"]["atoms"], 9)
        self.assertEqual(manifest["pair"]["sources"], 5)
        self.assertEqual(manifest["pair"]["events"], 10)
        self.assertEqual(manifest["pair"]["atomic_library_sha256"],
                         one_store._sha256_file(self.lib))
        self.assertEqual(manifest["pair"]["continuity_sha256"],
                         one_store._sha256_file(self.cont))
        self.assertEqual(manifest["f2_decisions"]["applied"], True)
        self.assertEqual(manifest["f2_decisions"]["auto_merged"], 2)
        self.assertEqual(manifest["f2_decisions"]["needs_review"], 2)
        self.assertEqual(manifest["f2_decisions"]["rule_versions"],
                         [one_store.NEAR_DUP_RULE_VERSION])
        self.assertIn("rollback", manifest)
        self.assertIn("rollback", manifest["rollback"]["command"])
        self.assertEqual(manifest["pointer_path"], self.pointer)
        pointer = json.loads(Path(self.pointer).read_text())
        self.assertEqual(pointer["canonical_kind"], "one-store")
        self.assertEqual(pointer["store_path"], self.db)
        self.assertEqual(pointer["store_sha256"], store_sha_before)
        self.assertEqual(pointer["ledger_head"], applied["head"])
        self.assertEqual(pointer["manifest_path"], self.manifest)
        self.assertEqual(pointer["pair"]["ledger_head"],
                         one_store._fingerprint_pair(
                             self.lib, self.cont)["ledger_head"])
        self.assertIsNone(pointer["previous"])
        # Cutover itself did not modify the store file.
        self.assertEqual(one_store._sha256_file(self.db), store_sha_before)

    def test_cutover_pass_without_decisions(self):
        # Cutover does not gate on decisions being applied: a
        # migrated store with no decisions is still cut-over-able,
        # and the manifest says so.
        result = one_store.cutover(
            self.db, self.lib, self.cont,
            pointer_path=self.pointer, manifest_path=self.manifest)
        self.assertTrue(all(c["passed"] for c in result["checks"].values()))
        manifest = json.loads(Path(self.manifest).read_text())
        self.assertEqual(manifest["f2_decisions"]["applied"], False)
        self.assertEqual(manifest["f2_decisions"]["auto_merged"], 0)
        pointer = json.loads(Path(self.pointer).read_text())
        self.assertEqual(pointer["canonical_kind"], "one-store")

    def test_cutover_tampered_store_writes_nothing(self):
        self._apply()
        # Tamper: rewrite one atom's content in place (breaks C-2
        # identity vs the pair and C-9 read-back; the ledger chain
        # itself is untouched, so the failure must come from the
        # checklist, not from chain verification).
        conn = one_store.connect(self.db)
        try:
            victim = conn.execute(
                "SELECT id FROM atoms ORDER BY id LIMIT 1").fetchone()["id"]
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE atoms SET content = 'tampered content'"
                         " WHERE id = ?", (victim,))
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(OneStoreError):
            one_store.cutover(
                self.db, self.lib, self.cont,
                pointer_path=self.pointer, manifest_path=self.manifest)
        self.assertFalse(Path(self.manifest).exists())
        self.assertFalse(Path(self.pointer).exists())

    def test_cutover_cli_exit_codes(self):
        # CLI apply-decisions: 0 on success, 2 on a refused head.
        r = subprocess.run(
            [sys.executable, "one_store.py", "apply-decisions",
             "--db", self.db, "--expected-head", self.migration_head],
            capture_output=True, text=True,
            cwd=str(Path(__file__).resolve().parent.parent))
        self.assertEqual(r.returncode, 0, r.stderr)
        summary = json.loads(r.stdout)
        self.assertEqual(summary["auto_merged"], 2)
        self.assertEqual(summary["needs_review"], 2)
        r = subprocess.run(
            [sys.executable, "one_store.py", "apply-decisions",
             "--db", self.db, "--expected-head", "0" * 64],
            capture_output=True, text=True,
            cwd=str(Path(__file__).resolve().parent.parent))
        self.assertEqual(r.returncode, 2, r.stderr)
        # CLI cutover: 0 on pass.
        r = subprocess.run(
            [sys.executable, "one_store.py", "cutover",
             "--db", self.db, "--lib", self.lib, "--cont", self.cont,
             "--pointer", self.pointer, "--manifest", self.manifest],
            capture_output=True, text=True,
            cwd=str(Path(__file__).resolve().parent.parent))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(Path(self.manifest).exists())
        self.assertTrue(Path(self.pointer).exists())

    def test_cutover_cli_tampered_store_nonzero_and_writes_nothing(self):
        conn = one_store.connect(self.db)
        try:
            victim = conn.execute(
                "SELECT id FROM atoms ORDER BY id LIMIT 1").fetchone()["id"]
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM atoms_fts WHERE rowid IN"
                         " (SELECT rowid FROM atoms WHERE id = ?)",
                         (victim,))
            conn.commit()
        finally:
            conn.close()
        # Deleting an FTS row breaks C-4 (FTS count != atoms).
        r = subprocess.run(
            [sys.executable, "one_store.py", "cutover",
             "--db", self.db, "--lib", self.lib, "--cont", self.cont,
             "--pointer", self.pointer, "--manifest", self.manifest],
            capture_output=True, text=True,
            cwd=str(Path(__file__).resolve().parent.parent))
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(Path(self.manifest).exists())
        self.assertFalse(Path(self.pointer).exists())

    # -- rollback ---------------------------------------------------------
    def test_rollback_points_back_at_pair_and_preserves_previous(self):
        self._apply()
        store_sha = one_store._sha256_file(self.db)
        one_store.cutover(
            self.db, self.lib, self.cont,
            pointer_path=self.pointer, manifest_path=self.manifest)
        result = one_store.rollback_pointer(
            self.pointer, self.lib, self.cont)
        pointer = result["pointer"]
        self.assertEqual(pointer["canonical_kind"], "pair")
        self.assertIsNone(pointer["store_path"])
        self.assertIsNone(pointer["store_sha256"])
        self.assertEqual(pointer["pair"]["atoms"], 9)
        self.assertEqual(pointer["pair"]["atomic_library_sha256"],
                         one_store._sha256_file(self.lib))
        # The previous (one-store) pointer is preserved, so cutting
        # over again is just another cutover run.
        self.assertEqual(pointer["previous"]["canonical_kind"], "one-store")
        self.assertEqual(pointer["previous"]["store_path"], self.db)
        self.assertEqual(pointer["previous"]["store_sha256"], store_sha)
        # Rollback changed only the pointer file: store untouched.
        self.assertEqual(one_store._sha256_file(self.db), store_sha)
        # And the pointer on disk is the pair pointer.
        self.assertEqual(
            one_store.read_pointer(self.pointer)["canonical_kind"], "pair")

    def test_rollback_cli(self):
        one_store.cutover(
            self.db, self.lib, self.cont,
            pointer_path=self.pointer, manifest_path=self.manifest)
        r = subprocess.run(
            [sys.executable, "one_store.py", "rollback",
             "--pointer", self.pointer, "--lib", self.lib,
             "--cont", self.cont],
            capture_output=True, text=True,
            cwd=str(Path(__file__).resolve().parent.parent))
        self.assertEqual(r.returncode, 0, r.stderr)
        pointer = json.loads(r.stdout)["pointer"]
        self.assertEqual(pointer["canonical_kind"], "pair")


if __name__ == "__main__":
    unittest.main()
