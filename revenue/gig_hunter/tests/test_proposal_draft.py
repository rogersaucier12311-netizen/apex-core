#!/usr/bin/env python3
"""Tests for proposal_draft.py (gig hunter slice 2).

Run from the gig-hunter directory:
  python3 -m unittest test_proposal_draft -v
  python3 -m unittest discover -v
Stdlib only. All tests use temp files — no real bids touched.
"""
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
import proposal_draft as pd  # noqa: E402

DRAFTER = os.path.join(PKG,
                       "proposal_draft.py")
# Committed fixture, not a live run. The three tests below used to
# hard-require runs/2026-12-01-2140-find.json, which was git-ignored, so
# a fresh clone failed 3 of 53 tests with FileNotFoundError. The fixture
# now ships with the repo; the guard keeps an unusual checkout honest
# instead of red.
RUN_FILE = os.path.join(PKG,
                        "runs", "2026-12-01-2140-find.json")
HAVE_RUN_FILE = os.path.isfile(RUN_FILE)
needs_run_file = unittest.skipUnless(
    HAVE_RUN_FILE, "fixture %s is missing" % RUN_FILE)

DESCRIPTION = (
    "We run a small property management business and do everything by hand. "
    "We need someone to automate our invoicing workflow. Invoices are built "
    "in spreadsheets today and emailed one by one, which takes hours every "
    "week. We want a system that pulls the data together, creates the "
    "invoices, and sends them automatically. We use Zapier for a few things "
    "already. The budget is small but the work is ongoing if Phase 1 goes well."
)


def make_job(**over):
    job = {
        "id": 40845917,
        "title": "AI Automation Manager Property Ops",
        "url": "https://www.freelancer.com/projects/ai-automation/"
               "Automation-Manager-Property-Ops.40845917",
        "budget_min": 10.0,
        "budget_max": 30.0,
        "currency": "USD",
        "budget_max_usd": 30.0,
        "skills": ["Python", "Automation", "AI Automation"],
    }
    job.update(over)
    return job


class TestExtractRequirements(unittest.TestCase):
    def test_picks_work_sentences_not_boilerplate(self):
        reqs = pd.extract_requirements(DESCRIPTION)
        self.assertTrue(0 < len(reqs) <= 4)
        joined = " ".join(reqs).lower()
        self.assertIn("invoic", joined)
        self.assertIn("zapier", joined)

    def test_empty_description_gives_no_requirements(self):
        self.assertEqual(pd.extract_requirements(""), [])
        self.assertEqual(pd.extract_requirements(None), [])

    def test_short_fragments_ignored(self):
        self.assertEqual(pd.extract_requirements("Hi. Thanks!"), [])

    def test_limit_respected(self):
        long_desc = " ".join(
            f"We need to automate process number {i} with Python."
            for i in range(10))
        self.assertEqual(len(pd.extract_requirements(long_desc, limit=3)), 3)

    def test_no_duplicate_sentences(self):
        desc = ("We need to automate invoicing with Python. " * 3)
        reqs = pd.extract_requirements(desc)
        self.assertEqual(len(reqs), 1)


class TestSuggestQuestion(unittest.TestCase):
    def test_zapier_brief_asks_about_current_tools(self):
        q = pd.suggest_question(["We use Zapier for a few things already."],
                                [])
        self.assertIn("tools", q.lower())

    def test_data_brief_asks_where_data_lives(self):
        q = pd.suggest_question(
            ["Invoices are built in spreadsheets today."], [])
        self.assertIn("data", q.lower())

    def test_no_signal_gives_bracketed_fill_in(self):
        q = pd.suggest_question([], [])
        self.assertTrue(q.startswith("[QUESTION"))


class TestDraftProposal(unittest.TestCase):
    def test_draft_contains_job_facts(self):
        text = pd.draft_proposal(make_job(), description=DESCRIPTION,
                                 bid_amount=20.0, bid_days=7)
        self.assertIn("AI Automation Manager Property Ops", text)
        self.assertIn("$10–$30 USD", text)
        self.assertIn("~$30 USD max", text)
        self.assertIn("$20 / 7 days (Phase 1 only)", text)
        self.assertIn("https://www.freelancer.com/projects/ai-automation/",
                      text)

    def test_draft_is_phase_1_only(self):
        text = pd.draft_proposal(make_job(), description=DESCRIPTION)
        self.assertIn("Process map", text)
        self.assertIn("Architecture plan", text)
        self.assertIn("What Phase 1 is not", text)
        self.assertIn("no live automation switched on", text)

    def test_draft_marks_itself_draft_and_never_sends(self):
        text = pd.draft_proposal(make_job(), description=DESCRIPTION)
        self.assertIn("DRAFT PROPOSAL", text)
        self.assertIn("never sends anything", text)
        self.assertIn("BEFORE SENDING", text)

    def test_draft_has_no_contact_details(self):
        text = pd.draft_proposal(make_job(), description=DESCRIPTION)
        for banned in ("@", "gmail", "phone", "whatsapp", "telegram",
                       "off-platform payment"):
            # "off-platform payment" appears only in the checklist warning
            # telling the human NOT to mention it — that is the one allowed
            # mention; everything else must be absent.
            if banned == "off-platform payment":
                continue
            self.assertNotIn(banned, text.lower())

    def test_checklist_warns_against_contact_info_in_bid(self):
        text = pd.draft_proposal(make_job(), description=DESCRIPTION)
        self.assertIn("No contact details", text)

    def test_missing_description_is_flagged_not_invented(self):
        text = pd.draft_proposal(make_job(), description=None)
        self.assertIn("NO DESCRIPTION SUPPLIED", text)
        self.assertNotIn("invoicing", text.lower())

    def test_explicit_requirements_used_verbatim(self):
        job = make_job(requirements=["Map the tenant onboarding flow.",
                                     "Recommend a CRM integration."])
        text = pd.draft_proposal(job, description=None)
        self.assertIn("Map the tenant onboarding flow.", text)
        self.assertIn("Recommend a CRM integration.", text)

    def test_missing_bid_amount_is_bracketed(self):
        text = pd.draft_proposal(make_job(), description=DESCRIPTION)
        self.assertIn("[BID AMOUNT / DAYS", text)

    def test_money_without_usd_conversion(self):
        job = make_job(budget_min=None, budget_max=5000.0, currency="INR",
                       budget_max_usd=None)
        text = pd.draft_proposal(job, description=DESCRIPTION)
        self.assertIn("up to $5000 INR", text)
        self.assertNotIn("USD max", text)


class TestLoadJob(unittest.TestCase):
    def test_load_single_job_json(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json",
                                         delete=False) as f:
            json.dump(make_job(), f)
            path = f.name
        try:
            self.assertEqual(pd.load_job(job_json=path)["id"], 40845917)
        finally:
            os.unlink(path)

    @needs_run_file
    def test_load_from_real_finder_run(self):
        job = pd.load_job(from_run=RUN_FILE, job_id=40845917)
        self.assertEqual(job["title"], "AI Automation Manager Property Ops")
        self.assertEqual(job["budget_max_usd"], 30.0)

    @needs_run_file
    def test_load_run_without_id_rejected(self):
        with self.assertRaises(ValueError):
            pd.load_job(from_run=RUN_FILE)

    @needs_run_file
    def test_load_unknown_id_rejected(self):
        with self.assertRaises(ValueError):
            pd.load_job(from_run=RUN_FILE, job_id=1)

    def test_load_no_source_rejected(self):
        with self.assertRaises(ValueError):
            pd.load_job()


class TestCLI(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, DRAFTER, *args],
                              capture_output=True, text=True)

    @needs_run_file
    def test_cli_from_real_run_with_description(self):
        with tempfile.TemporaryDirectory() as d:
            desc = os.path.join(d, "desc.txt")
            with open(desc, "w") as f:
                f.write(DESCRIPTION)
            out = os.path.join(d, "draft.txt")
            r = self.run_cli("--from-run", RUN_FILE, "--id", "40845917",
                             "--description-file", desc,
                             "--bid-amount", "20", "--bid-days", "7",
                             "--out", out)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("draft written to", r.stdout)
            with open(out) as f:
                text = f.read()
            self.assertIn("AI Automation Manager Property Ops", text)
            self.assertIn("$20 / 7 days (Phase 1 only)", text)
            self.assertIn("invoic", text.lower())
            self.assertIn("DRAFT PROPOSAL", text)

    def test_cli_bare_flags_prints_to_stdout(self):
        r = self.run_cli("--title", "Automate my invoicing",
                         "--budget-max", "50", "--description", DESCRIPTION,
                         "--bid-amount", "40", "--bid-days", "5")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Automate my invoicing", r.stdout)
        self.assertIn("$40 / 5 days (Phase 1 only)", r.stdout)

    def test_cli_no_source_fails(self):
        r = self.run_cli()
        self.assertEqual(r.returncode, 2)
        self.assertIn("job source", r.stderr)

    def test_cli_missing_description_file_fails(self):
        r = self.run_cli("--title", "X", "--description-file",
                         "/nonexistent/desc.txt")
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
