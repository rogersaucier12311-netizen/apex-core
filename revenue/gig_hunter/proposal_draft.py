#!/usr/bin/env python3
"""Proposal drafting helper — gig hunter slice 2: DRAFT THE PROPOSAL (v0.1).

Fills the Phase-1 proposal template from a job listing and prints (or
saves) a DRAFT for the human to review, edit, and send by hand.
It NEVER sends anything, anywhere — no bidding, no messaging, no API
calls. Drafting is the whole job.

Phase-1 shape (from the AI Automation Manager bid, Project 40845917):
process map + architecture plan ONLY. No build work is promised in
Phase 1, so the client sees a small, shippable first step and the
seller is never over-committed. Later phases are quoted after Phase 1.

Input — one of:
  * a job JSON file (--job-json): one finder-run entry, or any dict with
    title / budget / description / requirements / skills / url / id.
    The finder's runs/<stamp>-find.json entries have no description
    (the finder saves title+budget only), so pair them with
    --description / --description-file, pasted from the listing.
  * a finder run file (--from-run) plus --id to pick one project.
  * bare flags: --title, --budget-max, --currency, --description.

The "what I understand" bullets come from the job description: the
sentences that mention the work itself (automation, workflow, process,
integration, data, tools...). If no description is supplied, the draft
says so in [BRACKETS] instead of inventing one — never guess the brief.

Stdlib only — no dependencies, no network, no secrets.

Usage:
  python3 proposal_draft.py --from-run runs/2026-12-01-2140-find.json \\
      --id 40845917 --description-file desc.txt \\
      --bid-amount 20 --bid-days 7 --out draft-40845917.txt
  python3 proposal_draft.py --job-json job.json --bid-amount 20 --bid-days 7
  python3 proposal_draft.py --title "Automate my invoicing" --budget-max 50 \\
      --description "We do invoicing by hand in spreadsheets..."
"""
import argparse
import datetime as dt
import json
import os
import re
import sys

# Words that mark a sentence as being about the actual work (not the
# boilerplate around it). Reuses the finder's boost words, plus the
# nouns that show up in automation briefs.
REQUIREMENT_WORDS = [
    "automation", "automate", "workflow", "process", "integrate",
    "integration", "api", "zapier", "make.com", "rpa", "chatbot",
    "ai agent", "python", "data", "dashboard", "report", "system",
    "tool", "platform", "crm", "spreadsheet", "email", "schedule",
    "document", "invoice", "inventory", "booking", "customer",
    "salesforce", "script", "database", "notification", "tracking",
]
ASK_WORDS = ["need", "require", "looking for", "want", "must",
             "should", "help with", "seeking"]


def split_sentences(text):
    """Split on sentence ends and newlines; drop empties and fragments."""
    parts = re.split(r"(?<=[.!?])\s+|\n+", text or "")
    out = []
    for part in parts:
        part = " ".join(part.split())
        if len(part) >= 20:
            out.append(part)
    return out


def extract_requirements(description, limit=4):
    """Top `limit` sentences from the description that describe the work.

    Scores a sentence by requirement-word hits, plus a bonus when it
    states a need. Returns [] when there is no description to read.
    """
    if not description or not description.strip():
        return []
    scored = []
    for i, sentence in enumerate(split_sentences(description)):
        low = sentence.lower()
        hits = sum(1 for w in REQUIREMENT_WORDS if w in low)
        if hits == 0:
            continue
        if any(w in low for w in ASK_WORDS):
            hits += 1
        scored.append((hits, i, sentence))
    scored.sort(key=lambda item: (-item[0], item[1]))
    seen = set()
    out = []
    for _, _, sentence in scored:
        key = sentence.lower()[:60]
        if key in seen:
            continue
        seen.add(key)
        out.append(sentence[:220])
        if len(out) >= limit:
            break
    return out


def suggest_question(requirements, skills):
    """One specific question for the client, derived from the brief.

    Returns a bracketed fill-in when the brief gives nothing to work
    from — the human writes the real question.
    """
    text = " ".join(requirements).lower()
    joined_skills = " ".join(skills or []).lower()
    if "zapier" in text or "make.com" in text or "tool" in text:
        return ("Which tools are you using today for this workflow, and "
                "which of them have to stay?")
    if "spreadsheet" in text or "invoice" in text or "data" in text:
        return ("Where does the data live today — one spreadsheet, several, "
                "or a system I should connect to?")
    if "crm" in text or "salesforce" in text or "customer" in text:
        return ("What does the current process look like end to end, from "
                "the moment a customer comes in to the moment the work is done?")
    if "python" in joined_skills or "api" in text:
        return ("Is there an existing system or API this needs to connect "
                "to, or are we starting from scratch?")
    return ("[QUESTION: ask one specific thing about how the work is done "
            "today — the answer shapes the process map.]")


def load_job(job_json=None, from_run=None, job_id=None):
    """Load one job dict from a job JSON file or a finder run file."""
    if job_json:
        with open(job_json) as f:
            data = json.load(f)
        if isinstance(data, dict) and "projects" in data:
            if job_id is None:
                raise ValueError(
                    f"{job_json} is a finder run file — pass --id to pick "
                    f"one project")
            for project in data["projects"]:
                if str(project.get("id")) == str(job_id):
                    return project
            raise ValueError(f"job {job_id} not found in {job_json}")
        if isinstance(data, dict):
            return data
        raise ValueError(f"{job_json} is not a job object")
    if from_run:
        if job_id is None:
            raise ValueError("--from-run needs --id to pick one project")
        with open(from_run) as f:
            data = json.load(f)
        for project in data.get("projects", []):
            if str(project.get("id")) == str(job_id):
                return project
        raise ValueError(f"job {job_id} not found in {from_run}")
    raise ValueError("no job source given")


def money(job):
    """(min, max, currency, max_usd) with sensible fallbacks."""
    bmin = job.get("budget_min")
    bmax = job.get("budget_max")
    currency = job.get("currency") or "USD"
    max_usd = job.get("budget_max_usd")
    if max_usd is None and bmax is not None:
        max_usd = bmax if str(currency).upper() == "USD" else None
    return bmin, bmax, currency, max_usd


def draft_proposal(job, description=None, bid_amount=None, bid_days=None,
                   sender="Roger"):
    """Build the Phase-1 draft text for one job dict. Returns str."""
    title = job.get("title") or "[JOB TITLE]"
    url = job.get("url") or ""
    platform = job.get("platform") or "Freelancer"
    skills = job.get("skills") or []
    requirements = job.get("requirements")
    if requirements is None:
        requirements = extract_requirements(description)
    bmin, bmax, currency, max_usd = money(job)

    if bmin is not None and bmax is not None:
        budget_line = f"${bmin:g}–${bmax:g} {currency}"
    elif bmax is not None:
        budget_line = f"up to ${bmax:g} {currency}"
    else:
        budget_line = "[BUDGET NOT STATED]"
    if max_usd is not None:
        budget_line += f" (~${max_usd:g} USD max)"

    if bid_amount is not None and bid_days is not None:
        bid_line = f"${bid_amount:g} / {bid_days} days (Phase 1 only)"
    elif bid_amount is not None:
        bid_line = f"${bid_amount:g} (Phase 1 only)"
    else:
        bid_line = "[BID AMOUNT / DAYS — fill in before sending]"

    if requirements:
        understood = "\n".join(f"- {r}" for r in requirements)
    elif description:
        understood = ("- [The description is short on specifics — read the "
                      "full brief and write 2–3 lines on what the client "
                      "actually needs.]")
    else:
        understood = ("- [NO DESCRIPTION SUPPLIED — paste the job "
                      "description and re-run, or write what the client "
                      "needs from the listing.]")

    question = suggest_question(requirements, skills)
    skills_line = ", ".join(skills) if skills else "[SKILLS FROM LISTING]"
    today = dt.date.today().isoformat()

    return f"""DRAFT PROPOSAL — REVIEW, EDIT, AND SEND BY HAND
Job: {title}
Platform: {platform} | Budget: {budget_line}
Job URL: {url or "-"}
Bid: {bid_line}
Generated: {today} by proposal_draft.py — this tool never sends anything.
------------------------------------------------------------------------

Hi,

I'm {sender}. I build small AI and automation systems — Python scripts,
workflow automation, and process mapping for small businesses — and your
job caught my eye because it matches the work I do.

What I understand from your brief:
{understood}

What I propose — Phase 1 only:
A process map and an architecture plan for automating this workflow.
You get two documents:

1. Process map — your current workflow written out step by step, with
   the slow, manual, or error-prone steps flagged, and the parts worth
   automating first marked clearly.
2. Architecture plan — which tools and integrations to use, how data
   flows between them, what gets built in which order, and what the
   risks and costs are. Built around your existing tools where
   possible, not a rip-and-replace.

What Phase 1 is not: no live automation switched on, no credentials
handed over, no build work. That comes after, as a separate phase
quoted from the plan — so you can judge the plan before paying for
the build.

One question before I start:
{question}

Price and timing: {bid_line}. Delivered as the two documents above,
plus a short walkthrough of the plan so you can ask questions before
deciding on Phase 2.

Relevant experience: {skills_line}.
[ADD ONE LINE: a real, specific example of similar work — no generic
claims, no reused text from other bids.]

If Phase 1 looks right, I can start right away. Happy to adjust the
scope before we begin.

Thanks,
{sender}

------------------------------------------------------------------------
BEFORE SENDING — CHECKLIST:
[ ] Read the full brief again; the "what I understand" lines match it.
[ ] Every [BRACKET] above is filled in or deleted.
[ ] The one-question line is a real question about THIS job.
[ ] Nothing in here is copied from another bid (duplicate/generic bids
    get restricted on Freelancer).
[ ] No contact details, links, or off-platform payment mentions in the
    bid itself — Freelancer bans contact info in bids.
[ ] Bid amount and days match what you will enter in the bid form.
"""
    # Note: the draft is plain text on purpose — paste it into the
    # platform's bid form by hand after editing.


def build_parser():
    ap = argparse.ArgumentParser(
        prog="proposal_draft.py",
        description="Fill the Phase-1 proposal template from a job "
                    "listing. Drafts only — it never sends anything.")
    ap.add_argument("--job-json",
                    help="job JSON file (one job, or a finder run file "
                         "with --id)")
    ap.add_argument("--from-run",
                    help="finder runs/<stamp>-find.json file")
    ap.add_argument("--id", help="job id to pick from a run file")
    ap.add_argument("--title", help="job title (bare-flag mode)")
    ap.add_argument("--platform", default="Freelancer")
    ap.add_argument("--url")
    ap.add_argument("--budget-min", type=float)
    ap.add_argument("--budget-max", type=float)
    ap.add_argument("--currency", default="USD")
    ap.add_argument("--description",
                    help="job description text, pasted from the listing")
    ap.add_argument("--description-file",
                    help="file holding the job description text")
    ap.add_argument("--requirements", nargs="*",
                    help="explicit requirement bullets (skips extraction)")
    ap.add_argument("--bid-amount", type=float)
    ap.add_argument("--bid-days", type=int)
    ap.add_argument("--sender", default="Roger")
    ap.add_argument("--out", help="write the draft to this file "
                    "(default: print to stdout)")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)

    description = args.description
    if args.description_file:
        try:
            with open(args.description_file) as f:
                description = f.read()
        except OSError as e:
            print(f"error: cannot read description file: {e}",
                  file=sys.stderr)
            return 2

    try:
        if args.job_json or args.from_run:
            job = load_job(job_json=args.job_json,
                           from_run=args.from_run, job_id=args.id)
            # A finder-run entry has no description; the pasted one wins.
            job = dict(job)
            if description is not None:
                job["description"] = description
            if args.requirements is not None:
                job["requirements"] = args.requirements
            if args.platform and "platform" not in job:
                job["platform"] = args.platform
            desc = job.get("description")
        elif args.title:
            job = {
                "title": args.title,
                "platform": args.platform,
                "url": args.url,
                "budget_min": args.budget_min,
                "budget_max": args.budget_max,
                "currency": args.currency,
                "skills": [],
            }
            if args.requirements is not None:
                job["requirements"] = args.requirements
            desc = description
        else:
            print("error: give a job source — --job-json, --from-run "
                  "with --id, or --title", file=sys.stderr)
            return 2
    except (ValueError, OSError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    text = draft_proposal(job, description=desc,
                          bid_amount=args.bid_amount,
                          bid_days=args.bid_days, sender=args.sender)
    if args.out:
        try:
            with open(args.out, "w") as f:
                f.write(text)
        except OSError as e:
            print(f"error: cannot write draft: {e}", file=sys.stderr)
            return 2
        print(f"draft written to {args.out} — review, edit, send by hand")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
