#!/usr/bin/env python3
"""Tests for the needs_review queue: ageing, escalation, bulk review.

Seeds real ``needs_review`` atoms end to end through
``ingest_file`` (the F2 layer flags the near-duplicate variants),
then exercises ``review_queue`` on temp DBs only — nothing here
touches the real run DBs under
``~/workspace/goals/agios-v1-core-build/hidden_files/``.

Run from ~/workspace/github-apex-core/dual-db:
    python3 -m unittest discover -s tests -v
"""

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import dual_db
import review_queue
from dual_db import (
    initialize,
    ingest_file,
    list_needs_review,
    make_atom,
    paths_for,
    readback,
    verify_chain,
)
from review_queue import (
    age_bands,
    bulk_resolve,
    escalate,
    list_aged,
    queue_with_ages,
    report,
)

RUN = "20261208_review_queue_run"
SRC_SHA = "e" * 64
AS_OF = "2026-12-08T12:00:00Z"

# Four distinct-topic base atoms (~55-60 words each) and a near
# variant of each: one two-word phrase swapped for another two-word
# phrase. Same construction as test_followons' BASE / NEAR_ONE_WORD
# (Jaccard ~0.83 there), so each variant flags needs_review against
# its own base and nothing else — the topics share almost no
# vocabulary, so cross-pair similarity stays below the flag line.
TOPICS = [
    (
        "The XOVEI router scores each candidate atom against the routing "
        "buckets and selects the highest scoring destination for the atom "
        "while respecting the guard stop limits and the availability gates "
        "that protect the system from routing work to unhealthy candidates "
        "under load in production environments every single day",
        "production environments", "production systems",
        "2026-12-07T12:00:00Z",  # 1 day old  -> 0-7d band
    ),
    (
        "The calibration loop watches routing outcomes over time and adjusts "
        "the scoring weights when the measured error falls below the target "
        "threshold for three consecutive evaluation windows in a row before "
        "any automatic update is applied to the live router configuration "
        "by the operator who reviews every proposed change first",
        "evaluation windows", "evaluation cycles",
        "2026-11-20T12:00:00Z",  # 18 days old -> 8-30d band
    ),
    (
        "The card appraisal pass catalogues every basketball card by set "
        "and parallel and rookie status and records the last sold price "
        "for each chase card before deciding whether to list it for sale "
        "on the marketplace or hold it in the collection for a later "
        "season when the market for that player rises again",
        "last sold price", "recent sale price",
        "2026-10-15T12:00:00Z",  # 54 days old -> 31-90d band
    ),
    (
        "The Syncthing bridge keeps the phone library and the Lenovo "
        "archive in step by watching for changed files and copying only "
        "the updated blocks across the local network while the watcher "
        "records every transfer in the ledger so a later audit can prove "
        "exactly which files moved and when each one arrived",
        "local network", "house network",
        "2026-08-01T12:00:00Z",  # 129 days old -> 90d+ band
    ),
]


def write_jsonl(path, atoms):
    with open(path, "w", encoding="utf-8") as fh:
        for atom in atoms:
            fh.write(json.dumps(atom, sort_keys=True) + "\n")


def atom(content, run_id=RUN, ts="2026-12-08T00:00:00Z", **kw):
    return make_atom(content, "text", "notes.md", SRC_SHA, run_id, ts, **kw)


class ReviewQueueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="review-queue-test-")
        self.dir = Path(self.tmp.name) / "dbs"
        self.lib, self.cont = paths_for(self.dir)
        initialize(self.lib, self.cont)
        self.jsonl = Path(self.tmp.name) / "atoms.jsonl"
        # Seed: 4 bases (active) + 4 near variants (needs_review),
        # one per age band. Bases first, variants second, so each
        # variant is assessed against its own base.
        self.bases = []
        self.near = []
        for base_text, old_phrase, new_phrase, ts in TOPICS:
            self.bases.append(atom(base_text))
            self.near.append(atom(base_text.replace(old_phrase, new_phrase),
                                  ts=ts))
        self._ingest(self.bases)
        self._ingest(self.near)

    def tearDown(self):
        self.tmp.cleanup()

    def _ingest(self, atoms):
        write_jsonl(self.jsonl, atoms)
        return ingest_file(self.jsonl, self.lib, self.cont)

    def _events_of_kind(self, atom_id, kind):
        rb = readback(atom_id, self.lib, self.cont)
        return [e for e in rb["events"] if e["kind"] == kind]

    def _by_age(self):
        """Seeded near atoms keyed by expected band, oldest last."""
        return {item["id"]: item for item in queue_with_ages(
            self.lib, self.cont, AS_OF)}

    # -- seeding ----------------------------------------------------------
    def test_seed_flags_four_atoms_needs_review(self):
        queued = list_needs_review(self.lib)
        self.assertEqual({a["id"] for a in queued},
                         {a["id"] for a in self.near})
        for near_atom in self.near:
            rb = readback(near_atom["id"], self.lib, self.cont)
            self.assertEqual(rb["atom"]["status"], "needs_review")
            self.assertEqual(
                len(self._events_of_kind(near_atom["id"],
                                         "near_duplicate_flagged")), 1)
        for base in self.bases:
            rb = readback(base["id"], self.lib, self.cont)
            self.assertEqual(rb["atom"]["status"], "active")

    # -- ageing -----------------------------------------------------------
    def test_age_bands_one_atom_per_band(self):
        bands = age_bands(self.lib, self.cont, AS_OF)
        self.assertEqual(bands["0-7d"]["count"], 1)
        self.assertEqual(bands["8-30d"]["count"], 1)
        self.assertEqual(bands["31-90d"]["count"], 1)
        self.assertEqual(bands["90d+"]["count"], 1)
        self.assertEqual(bands["unknown"]["count"], 0)
        self.assertEqual(bands["0-7d"]["atom_ids"], [self.near[0]["id"]])
        self.assertEqual(bands["8-30d"]["atom_ids"], [self.near[1]["id"]])
        self.assertEqual(bands["31-90d"]["atom_ids"], [self.near[2]["id"]])
        self.assertEqual(bands["90d+"]["atom_ids"], [self.near[3]["id"]])

    def test_list_aged_oldest_first_and_threshold(self):
        aged = list_aged(self.lib, self.cont, 30, AS_OF)
        self.assertEqual([a["id"] for a in aged],
                         [self.near[3]["id"], self.near[2]["id"]])
        self.assertEqual([a["age_days"] for a in aged], [129.0, 54.0])
        self.assertEqual(
            [a["age_source"] for a in aged],
            ["extracted_at", "extracted_at"])
        self.assertEqual(len(list_aged(self.lib, self.cont, 0, AS_OF)), 4)
        self.assertEqual(list_aged(self.lib, self.cont, 200, AS_OF), [])
        with self.assertRaises(dual_db.DualDbError):
            list_aged(self.lib, self.cont, -1, AS_OF)

    def test_age_falls_back_to_event_time(self):
        # extracted_at missing/unparseable -> earliest queue-entry
        # event time; no timestamp anywhere -> unknown age.
        as_of = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
        stored = datetime(2026, 11, 1, 0, tzinfo=timezone.utc)
        entry = {"atom_x": (stored, "atom_stored")}
        got = review_queue._atom_age(
            {"id": "atom_x", "extracted_at": None}, entry, as_of)
        self.assertEqual(got["age_days"], 37.5)
        self.assertEqual(got["age_source"], "atom_stored")
        got = review_queue._atom_age(
            {"id": "atom_x", "extracted_at": "not-a-timestamp"}, entry, as_of)
        self.assertEqual(got["age_days"], 37.5)
        got = review_queue._atom_age(
            {"id": "atom_y", "extracted_at": None}, entry, as_of)
        self.assertIsNone(got["age_days"])
        self.assertEqual(got["age_source"], "unknown")
        # A flagged event beats an earlier stored event as the
        # queue-entry time (tested through the real helper path).
        flagged = datetime(2026, 11, 20, 0, tzinfo=timezone.utc)
        entry = {"atom_x": (flagged, "near_duplicate_flagged")}
        got = review_queue._atom_age(
            {"id": "atom_x", "extracted_at": None}, entry, as_of)
        self.assertEqual(got["age_days"], 18.5)
        self.assertEqual(got["age_source"], "near_duplicate_flagged")

    # -- escalation -------------------------------------------------------
    def test_escalate_idempotent_and_status_unchanged(self):
        result = escalate(self.lib, self.cont, 30,
                          "stale review item", AS_OF)
        self.assertEqual({e["atom_id"] for e in result["escalated"]},
                         {self.near[2]["id"], self.near[3]["id"]})
        self.assertEqual(result["already_escalated"], [])
        self.assertEqual(result["below_threshold"], 2)
        for near_atom in self.near:
            rb = readback(near_atom["id"], self.lib, self.cont)
            # Escalation is a flag, not a decision: status never moves.
            self.assertEqual(rb["atom"]["status"], "needs_review")
        for atom_id in (self.near[2]["id"], self.near[3]["id"]):
            events = self._events_of_kind(atom_id, "needs_review_escalated")
            self.assertEqual(len(events), 1)
            payload = events[0]["payload"]
            self.assertEqual(payload["reason"], "stale review item")
            self.assertEqual(payload["threshold_days"], 30)
            self.assertIn("age_days", payload)
        # Second escalation: nothing new — one event per atom, ever.
        again = escalate(self.lib, self.cont, 30, "stale review item", AS_OF)
        self.assertEqual(again["escalated"], [])
        self.assertEqual({e["atom_id"] for e in again["already_escalated"]},
                         {self.near[2]["id"], self.near[3]["id"]})
        for atom_id in (self.near[2]["id"], self.near[3]["id"]):
            self.assertEqual(
                len(self._events_of_kind(atom_id, "needs_review_escalated")), 1)
        self.assertTrue(verify_chain(self.cont)["valid"])

    def test_escalate_below_threshold_escalates_nothing(self):
        result = escalate(self.lib, self.cont, 200, "very stale", AS_OF)
        self.assertEqual(result["escalated"], [])
        self.assertEqual(result["below_threshold"], 4)
        self.assertTrue(verify_chain(self.cont)["valid"])

    def test_escalate_requires_reason(self):
        with self.assertRaises(dual_db.DualDbError):
            escalate(self.lib, self.cont, 30, "", AS_OF)

    # -- bulk resolve -----------------------------------------------------
    def test_bulk_resolve_superseded_via_mark_superseded(self):
        result = bulk_resolve(self.lib, self.cont, [
            {"atom_id": self.near[2]["id"], "decision": "superseded",
             "by_atom": self.bases[2]["id"]},
            {"atom_id": self.near[3]["id"], "decision": "superseded",
             "by_atom": self.bases[3]["id"]},
        ])
        self.assertEqual(result["failed"], [])
        self.assertEqual({r["atom_id"] for r in result["resolved"]},
                         {self.near[2]["id"], self.near[3]["id"]})
        for r in result["resolved"]:
            self.assertEqual(r["event_kind"], "atom_superseded")
        for near_atom in (self.near[2], self.near[3]):
            rb = readback(near_atom["id"], self.lib, self.cont)
            self.assertEqual(rb["atom"]["status"], "superseded")
            self.assertEqual(
                len(self._events_of_kind(near_atom["id"],
                                         "atom_superseded")), 1)
        # Resolved atoms leave the queue.
        self.assertEqual(
            {a["id"] for a in list_needs_review(self.lib)},
            {self.near[0]["id"], self.near[1]["id"]})
        self.assertTrue(verify_chain(self.cont)["valid"])

    def test_bulk_resolve_keep_active(self):
        result = bulk_resolve(self.lib, self.cont, [
            {"atom_id": self.near[0]["id"], "decision": "keep",
             "reason": "distinct claim, keep"},
        ])
        self.assertEqual(result["failed"], [])
        self.assertEqual(result["resolved"][0]["event_kind"],
                         "needs_review_resolved")
        rb = readback(self.near[0]["id"], self.lib, self.cont)
        self.assertEqual(rb["atom"]["status"], "active")
        self.assertIsNone(rb["atom"]["valid_to"])
        events = self._events_of_kind(self.near[0]["id"],
                                      "needs_review_resolved")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["payload"]["decision"], "keep_active")
        self.assertTrue(verify_chain(self.cont)["valid"])

    def test_bulk_resolve_contradicted(self):
        result = bulk_resolve(self.lib, self.cont, [
            {"atom_id": self.near[1]["id"], "decision": "contradicted",
             "by_atom": self.bases[1]["id"]},
        ])
        self.assertEqual(result["failed"], [])
        self.assertEqual(result["resolved"][0]["event_kind"],
                         "atom_contradicted")
        rb = readback(self.near[1]["id"], self.lib, self.cont)
        self.assertEqual(rb["atom"]["status"], "contradicted")
        self.assertEqual(
            len(self._events_of_kind(self.near[1]["id"],
                                     "atom_contradicted")), 1)
        self.assertTrue(verify_chain(self.cont)["valid"])

    def test_bulk_resolve_mixed_failures_do_not_stop_batch(self):
        result = bulk_resolve(self.lib, self.cont, [
            {"atom_id": "atom_does_not_exist", "decision": "keep"},
            {"atom_id": self.bases[0]["id"], "decision": "keep"},
            {"atom_id": self.near[0]["id"], "decision": "bogus"},
            {"atom_id": self.near[1]["id"], "decision": "keep",
             "reason": "fine as is"},
        ])
        # The active base is not in the queue; the bogus decision and
        # the unknown id fail; the one good resolution still lands.
        self.assertEqual(len(result["resolved"]), 1)
        self.assertEqual(result["resolved"][0]["atom_id"],
                         self.near[1]["id"])
        self.assertEqual(len(result["failed"]), 3)
        self.assertEqual(
            readback(self.near[1]["id"], self.lib, self.cont)
            ["atom"]["status"], "active")
        self.assertEqual(
            readback(self.near[0]["id"], self.lib, self.cont)
            ["atom"]["status"], "needs_review")

    def test_resolve_after_escalation_closes_escalation(self):
        escalate(self.lib, self.cont, 30, "stale review item", AS_OF)
        bulk_resolve(self.lib, self.cont, [
            {"atom_id": self.near[3]["id"], "decision": "superseded",
             "by_atom": self.bases[3]["id"]},
        ])
        rep = report(self.lib, self.cont, AS_OF)
        self.assertEqual(rep["escalated_open"], 1)
        self.assertEqual(rep["escalated_atom_ids"], [self.near[2]["id"]])

    # -- report -----------------------------------------------------------
    def test_report_counts(self):
        rep = report(self.lib, self.cont, AS_OF)
        self.assertEqual(rep["needs_review_total"], 4)
        self.assertEqual(rep["by_status"]["needs_review"], 4)
        self.assertEqual(rep["by_status"]["active"], 4)
        self.assertEqual(rep["by_age_band"],
                         {"0-7d": 1, "8-30d": 1, "31-90d": 1,
                          "90d+": 1, "unknown": 0})
        self.assertEqual(rep["escalated_open"], 0)
        self.assertEqual(rep["escalated_atom_ids"], [])
        self.assertEqual(rep["oldest"]["atom_id"], self.near[3]["id"])
        self.assertEqual(rep["oldest"]["age_days"], 129.0)
        self.assertTrue(rep["ledger_valid"])
        escalate(self.lib, self.cont, 30, "stale review item", AS_OF)
        rep = report(self.lib, self.cont, AS_OF)
        self.assertEqual(rep["escalated_open"], 2)
        self.assertEqual(rep["escalated_atom_ids"],
                         sorted([self.near[2]["id"], self.near[3]["id"]]))

    def test_report_empty_queue(self):
        bulk_resolve(self.lib, self.cont, [
            {"atom_id": n["id"], "decision": "keep"} for n in self.near])
        rep = report(self.lib, self.cont, AS_OF)
        self.assertEqual(rep["needs_review_total"], 0)
        self.assertIsNone(rep["oldest"])
        self.assertEqual(rep["escalated_open"], 0)

    # -- CLI --------------------------------------------------------------
    def test_cli_report_escalate_resolve(self):
        mod_dir = Path(__file__).resolve().parent.parent

        def run(*argv):
            proc = subprocess.run(
                [sys.executable, "review_queue.py", *argv,
                 "--dir", str(self.dir)],
                cwd=str(mod_dir), capture_output=True, text=True)
            return proc

        proc = run("report", "--as-of", AS_OF)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["needs_review_total"], 4)
        self.assertEqual(payload["oldest"]["age_days"], 129.0)

        proc = run("age", "--as-of", AS_OF)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["90d+"]["count"], 1)

        proc = run("aged", "30", "--as-of", AS_OF)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(json.loads(proc.stdout)), 2)

        proc = subprocess.run(
            [sys.executable, "review_queue.py", "escalate", "30",
             "--dir", str(self.dir), "--reason", "stale review item",
             "--as-of", AS_OF],
            cwd=str(mod_dir), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(json.loads(proc.stdout)["escalated"]), 2)

        proc = subprocess.run(
            [sys.executable, "review_queue.py", "resolve", "keep",
             self.near[0]["id"], "--dir", str(self.dir),
             "--reason", "distinct claim"],
            cwd=str(mod_dir), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(json.loads(proc.stdout)["resolved"]), 1)
        self.assertEqual(
            readback(self.near[0]["id"], self.lib, self.cont)
            ["atom"]["status"], "active")

        # A failing resolve exits non-zero and reports the failure.
        proc = subprocess.run(
            [sys.executable, "review_queue.py", "resolve", "keep",
             "atom_does_not_exist", "--dir", str(self.dir)],
            cwd=str(mod_dir), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(len(json.loads(proc.stdout)["failed"]), 1)


if __name__ == "__main__":
    unittest.main()
