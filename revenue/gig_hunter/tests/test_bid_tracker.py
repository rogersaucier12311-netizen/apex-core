#!/usr/bin/env python3
"""Tests for bid_tracker.py (gig hunter slice 2).

Run from the gig-hunter directory:
  python3 -m unittest test_bid_tracker -v
  python3 -m unittest discover -v
Stdlib only. All tests use temp ledgers — the real bids.json is untouched.
"""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest

# Scripts live one level up in the package root; the originals
# were flat beside their tests.
HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(HERE)
sys.path.insert(0, PKG)
import bid_tracker as bt  # noqa: E402

TRACKER = os.path.join(PKG,
                       "bid_tracker.py")


def make_bid(**over):
    bid = bt.empty_bid("40845917", "AI Automation Manager Property Ops",
                       "Freelancer", "2026-12-01")
    bid.update(over)
    return bid


class TestAdd(unittest.TestCase):
    def setUp(self):
        self.data = bt.new_ledger()

    def test_add_sets_lead_status_and_defaults(self):
        bid = bt.add_bid(self.data, "1", "Job One", "Freelancer",
                         url="https://example.invalid/1",
                         budget_max_usd=30.0, notes="n")
        self.assertEqual(bid["status"], "lead")
        self.assertEqual(bid["bid_date"], None)
        self.assertEqual(bid["follow_ups"], [])
        self.assertEqual(bid["url"], "https://example.invalid/1")
        self.assertEqual(bid["budget_max_usd"], 30.0)
        self.assertEqual(len(self.data["bids"]), 1)

    def test_add_duplicate_job_and_platform_refused(self):
        bt.add_bid(self.data, "1", "Job One", "Freelancer")
        with self.assertRaises(ValueError):
            bt.add_bid(self.data, "1", "Job One Again", "Freelancer")

    def test_same_job_id_on_other_platform_allowed(self):
        bt.add_bid(self.data, "1", "Job One", "Freelancer")
        bid = bt.add_bid(self.data, "1", "Job One", "Fiverr")
        self.assertEqual(bid["platform"], "Fiverr")

    def test_add_rejects_bad_date(self):
        with self.assertRaises(ValueError):
            bt.add_bid(self.data, "1", "Job One", "Freelancer",
                       date_found="2026-13-40")


class TestUpdate(unittest.TestCase):
    def setUp(self):
        self.data = bt.new_ledger()
        self.bid = bt.add_bid(self.data, "40845917",
                              "AI Automation Manager Property Ops",
                              "Freelancer", budget_max_usd=30.0)

    def test_status_to_bid_sets_bid_date_today(self):
        bt.update_bid(self.bid, status="bid", bid_amount=20.0, bid_days=7)
        self.assertEqual(self.bid["status"], "bid")
        self.assertEqual(self.bid["bid_date"], dt.date.today().isoformat())
        self.assertEqual(self.bid["bid_amount"], 20.0)
        self.assertEqual(self.bid["bid_days"], 7)

    def test_explicit_bid_date_kept(self):
        bt.update_bid(self.bid, status="bid", bid_date="2026-12-01")
        self.assertEqual(self.bid["bid_date"], "2026-12-01")

    def test_invalid_status_rejected(self):
        with self.assertRaises(ValueError):
            bt.update_bid(self.bid, status="maybe")

    def test_backwards_status_warns_but_applies(self):
        bt.update_bid(self.bid, status="paid")
        warnings = bt.update_bid(self.bid, status="lead")
        self.assertEqual(len(warnings), 1)
        self.assertIn("backwards", warnings[0])
        self.assertEqual(self.bid["status"], "lead")

    def test_net_auto_computed_from_earned_minus_fee(self):
        bt.update_bid(self.bid, status="paid", amount_earned=30.0, fee=3.0)
        self.assertEqual(self.bid["net"], 27.0)

    def test_explicit_net_not_overwritten(self):
        bt.update_bid(self.bid, status="paid", amount_earned=30.0,
                      fee=3.0, net=25.0)
        self.assertEqual(self.bid["net"], 25.0)

    def test_bad_bid_date_rejected(self):
        with self.assertRaises(ValueError):
            bt.update_bid(self.bid, bid_date="yesterday")


class TestFollowUps(unittest.TestCase):
    def test_follow_up_recorded_with_today_by_default(self):
        bid = make_bid(status="bid", bid_date="2026-11-20")
        entry = bt.add_follow_up(bid, note="Polite check-in sent")
        self.assertEqual(entry["date"], dt.date.today().isoformat())
        self.assertEqual(entry["note"], "Polite check-in sent")
        self.assertEqual(len(bid["follow_ups"]), 1)

    def test_due_lists_old_unanswered_bid(self):
        data = bt.new_ledger()
        old = make_bid(job_id="1", status="bid", bid_date="2026-11-20")
        recent = make_bid(job_id="2", status="bid",
                          bid_date=dt.date.today().isoformat())
        lead = make_bid(job_id="3", status="lead", bid_date=None)
        data["bids"] = [old, recent, lead]
        due = bt.follow_ups_due(data, days=7, on=dt.date(2026, 12, 2))
        self.assertEqual([b["job_id"] for b, _ in due], ["1"])
        self.assertEqual(due[0][1], 12)  # days since bid

    def test_due_skips_bid_followed_up_recently(self):
        data = bt.new_ledger()
        bid = make_bid(job_id="1", status="bid", bid_date="2026-11-20")
        bt.add_follow_up(bid, date="2026-12-01", note="checked in")
        data["bids"] = [bid]
        due = bt.follow_ups_due(data, days=7, on=dt.date(2026, 12, 2))
        self.assertEqual(due, [])

    def test_due_includes_bid_whose_last_follow_up_is_old(self):
        data = bt.new_ledger()
        bid = make_bid(job_id="1", status="bid", bid_date="2026-11-10")
        bt.add_follow_up(bid, date="2026-11-18", note="first check-in")
        data["bids"] = [bid]
        due = bt.follow_ups_due(data, days=7, on=dt.date(2026, 12, 2))
        self.assertEqual([b["job_id"] for b, _ in due], ["1"])

    def test_due_respects_custom_days(self):
        data = bt.new_ledger()
        bid = make_bid(job_id="1", status="bid", bid_date="2026-11-28")
        data["bids"] = [bid]
        self.assertEqual(
            bt.follow_ups_due(data, days=7, on=dt.date(2026, 12, 2)), [])
        self.assertEqual(
            len(bt.follow_ups_due(data, days=3, on=dt.date(2026, 12, 2))), 1)


class TestPersistence(unittest.TestCase):
    def test_save_load_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bids.json")
            data = bt.new_ledger()
            bt.add_bid(data, "40845917", "AI Automation Manager Property Ops",
                       "Freelancer", budget_max_usd=30.0)
            bt.update_bid(data["bids"][0], status="bid", bid_amount=20.0,
                          bid_days=7, bid_date="2026-12-01")
            bt.add_follow_up(data["bids"][0], date="2026-12-09",
                             note="check-in")
            bt.save_ledger(path, data)
            loaded = bt.load_ledger(path)
            self.assertEqual(loaded, data)

    def test_load_missing_file_is_empty_ledger(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(bt.load_ledger(os.path.join(d, "nope.json")),
                             {"version": 1, "bids": []})

    def test_load_corrupt_file_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bids.json")
            with open(path, "w") as f:
                f.write("{not json")
            with self.assertRaises(json.JSONDecodeError):
                bt.load_ledger(path)

    def test_load_non_ledger_json_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bids.json")
            with open(path, "w") as f:
                json.dump({"projects": []}, f)
            with self.assertRaises(ValueError):
                bt.load_ledger(path)

    def test_save_is_atomic_no_temp_files_left(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bids.json")
            bt.save_ledger(path, bt.new_ledger())
            self.assertEqual(sorted(os.listdir(d)), ["bids.json"])


class TestListAndFind(unittest.TestCase):
    def setUp(self):
        self.data = bt.new_ledger()
        bt.add_bid(self.data, "1", "Job One", "Freelancer")
        bt.add_bid(self.data, "2", "Job Two", "Fiverr")
        bt.update_bid(self.data["bids"][1], status="bid")

    def test_list_filters_by_status(self):
        self.assertEqual(len(bt.list_bids(self.data, status="bid")), 1)
        self.assertEqual(len(bt.list_bids(self.data, status="lead")), 1)

    def test_list_filters_by_platform(self):
        self.assertEqual(
            [b["job_id"] for b in bt.list_bids(self.data, platform="Fiverr")],
            ["2"])

    def test_find_returns_none_when_absent(self):
        self.assertIsNone(bt.find_bid(self.data, "999"))


class TestCLI(unittest.TestCase):
    def run_cli(self, ledger, *args):
        return subprocess.run(
            [sys.executable, TRACKER, "--ledger", ledger, *args],
            capture_output=True, text=True)

    def test_cli_add_list_show_update_followup_due_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            ledger = os.path.join(d, "bids.json")
            r = self.run_cli(ledger, "add", "--job-id", "40845917",
                             "--title", "AI Automation Manager Property Ops",
                             "--platform", "Freelancer",
                             "--budget-max-usd", "30",
                             "--date", "2026-12-01")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("added: 40845917", r.stdout)

            r = self.run_cli(ledger, "update", "--job-id", "40845917",
                             "--status", "bid", "--bid-amount", "20",
                             "--bid-days", "7", "--bid-date", "2026-12-01")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("status bid", r.stdout)

            r = self.run_cli(ledger, "list")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("40845917", r.stdout)
            self.assertIn("1 bid(s)", r.stdout)

            r = self.run_cli(ledger, "show", "--job-id", "40845917")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("bid_amount:    20.0", r.stdout)

            r = self.run_cli(ledger, "due", "--days", "7")
            self.assertEqual(r.returncode, 0, r.stderr)
            # Bid is 2026-12-01; today is later, so it is due — unless the
            # run happens within 7 days of 2026-12-01, in which case the
            # no-due message is the correct answer. Accept either.
            self.assertTrue("follow-ups due" in r.stdout
                            or "no follow-ups due" in r.stdout)

            r = self.run_cli(ledger, "followup", "--job-id", "40845917",
                             "--note", "Polite check-in sent in-platform")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("follow-up recorded", r.stdout)

            r = self.run_cli(ledger, "due", "--days", "7")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("no follow-ups due", r.stdout)

    def test_cli_update_unknown_job_fails(self):
        with tempfile.TemporaryDirectory() as d:
            ledger = os.path.join(d, "bids.json")
            r = self.run_cli(ledger, "update", "--job-id", "999",
                             "--status", "bid")
            self.assertEqual(r.returncode, 1)
            self.assertIn("no tracked bid", r.stderr)

    def test_cli_add_duplicate_fails(self):
        with tempfile.TemporaryDirectory() as d:
            ledger = os.path.join(d, "bids.json")
            self.run_cli(ledger, "add", "--job-id", "1", "--title", "J",
                         "--platform", "Freelancer")
            r = self.run_cli(ledger, "add", "--job-id", "1", "--title", "J",
                             "--platform", "Freelancer")
            self.assertEqual(r.returncode, 2)
            self.assertIn("already tracked", r.stderr)


if __name__ == "__main__":
    unittest.main()
