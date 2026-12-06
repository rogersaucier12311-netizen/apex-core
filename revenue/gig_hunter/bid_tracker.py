#!/usr/bin/env python3
"""Bid tracker — gig hunter slice 2: TRACK THE BIDS (v0.1).

A JSON ledger of bids placed (or planned) on freelance marketplaces,
with a small CLI: add / update / followup / list / due / show.

Human rule, from REVISED_FREELANCE_GIG_PLAN_2026-12-01.md rule 1:
a person decides, software helps — software finds, drafts, tracks;
Roger sends. This tracker NEVER bids, NEVER messages, NEVER touches
any platform. It only records what the human did, so no bid or
follow-up falls through the cracks.

Statuses (plan section 5, step 3):
    lead -> bid -> won / lost -> delivered -> paid
("lost" and "won" are both terminal branches off "bid".)

Follow-up rule (plan section 5 step 3 / section 7.1): every Friday,
one polite human follow-up in-platform on every unanswered bid older
than 7 days. `due` lists exactly those bids.

Ledger: bids.json next to this script (override with --ledger).
Stdlib only — no dependencies, no login, no network, no secrets.

Usage:
  python3 bid_tracker.py add --job-id 40845917 \\
      --title "AI Automation Manager Property Ops" --platform Freelancer \\
      --url https://www.freelancer.com/projects/ai-automation/Automation-Manager-Property-Ops.40845917 \\
      --budget-max-usd 30 --notes "Phase-1 proposal drafted, awaiting Roger's tap"
  python3 bid_tracker.py update --job-id 40845917 --status bid \\
      --bid-amount 20 --bid-days 7
  python3 bid_tracker.py followup --job-id 40845917 \\
      --note "Polite check-in sent in-platform"
  python3 bid_tracker.py list [--status bid] [--platform Freelancer]
  python3 bid_tracker.py due [--days 7]
  python3 bid_tracker.py show --job-id 40845917
"""
import argparse
import datetime as dt
import json
import os
import sys
import tempfile

STATUSES = ("lead", "bid", "won", "lost", "delivered", "paid")
# Pipeline order, for a warning when a status moves backwards
# (allowed — humans correct mistakes — but worth flagging).
ORDER = {"lead": 0, "bid": 1, "won": 2, "lost": 2, "delivered": 3, "paid": 4}
DEFAULT_LEDGER = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "bids.json")


def today_str():
    return dt.date.today().isoformat()


def parse_date(text, what="date"):
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"invalid {what} {text!r}: use YYYY-MM-DD")


def parse_amount(text, what="amount"):
    try:
        value = float(text)
    except (TypeError, ValueError):
        raise ValueError(f"invalid {what} {text!r}: must be a number")
    if value < 0:
        raise ValueError(f"invalid {what} {text!r}: must not be negative")
    return value


def new_ledger():
    return {"version": 1, "bids": []}


def load_ledger(path):
    """Return the ledger dict; an absent file is an empty ledger."""
    if not os.path.exists(path):
        return new_ledger()
    with open(path) as f:
        data = json.load(f)
    if not isinstance(data, dict) or "bids" not in data:
        raise ValueError(f"{path} is not a bid ledger (no 'bids' list)")
    if not isinstance(data["bids"], list):
        raise ValueError(f"{path} is not a bid ledger ('bids' is not a list)")
    return data


def save_ledger(path, data):
    """Atomic save: write temp file in the same dir, then replace."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".bids-",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def find_bid(data, job_id, platform=None):
    """First bid matching job_id (and platform, if given), else None."""
    for bid in data["bids"]:
        if str(bid.get("job_id")) != str(job_id):
            continue
        if platform is not None and bid.get("platform") != platform:
            continue
        return bid
    return None


def empty_bid(job_id, title, platform, date_found):
    return {
        "job_id": str(job_id),
        "title": title,
        "platform": platform,
        "url": None,
        "budget_max_usd": None,
        "bid_amount": None,
        "bid_days": None,
        "date_found": date_found,
        "bid_date": None,
        "status": "lead",
        "notes": None,
        "follow_ups": [],
        "outcome": None,
        "amount_earned": None,
        "fee": None,
        "net": None,
        "updated_at": date_found,
    }


def add_bid(data, job_id, title, platform, url=None, budget_max_usd=None,
            bid_amount=None, bid_days=None, date_found=None, notes=None):
    """Add a bid; raises ValueError on a duplicate job_id+platform."""
    if find_bid(data, job_id, platform) is not None:
        raise ValueError(
            f"bid already tracked for job {job_id} on {platform} "
            f"(use 'update' to change it)")
    date_found = date_found or today_str()
    parse_date(date_found, "date_found")
    bid = empty_bid(job_id, title, platform, date_found)
    bid["url"] = url
    bid["budget_max_usd"] = budget_max_usd
    bid["bid_amount"] = bid_amount
    bid["bid_days"] = bid_days
    bid["notes"] = notes
    data["bids"].append(bid)
    return bid


def update_bid(bid, status=None, bid_amount=None, bid_days=None,
               bid_date=None, outcome=None, amount_earned=None,
               fee=None, net=None, notes=None):
    """Apply updates in place. Returns a list of warnings (may be empty)."""
    warnings = []
    if status is not None:
        if status not in STATUSES:
            raise ValueError(
                f"invalid status {status!r}; must be one of "
                f"{', '.join(STATUSES)}")
        if ORDER[status] < ORDER[bid["status"]]:
            warnings.append(
                f"status moves backwards ({bid['status']} -> {status}); "
                f"allowed, but double-check this is a correction")
        bid["status"] = status
        if status == "bid" and not bid.get("bid_date"):
            bid["bid_date"] = bid_date or today_str()
    if bid_amount is not None:
        bid["bid_amount"] = bid_amount
    if bid_days is not None:
        bid["bid_days"] = bid_days
    if bid_date is not None:
        parse_date(bid_date, "bid_date")
        bid["bid_date"] = bid_date
    if outcome is not None:
        bid["outcome"] = outcome
    if amount_earned is not None:
        bid["amount_earned"] = amount_earned
    if fee is not None:
        bid["fee"] = fee
    if net is not None:
        bid["net"] = net
    if (bid.get("amount_earned") is not None
            and bid.get("fee") is not None
            and bid.get("net") is None):
        bid["net"] = round(bid["amount_earned"] - bid["fee"], 2)
    if notes is not None:
        bid["notes"] = notes
    bid["updated_at"] = today_str()
    return warnings


def add_follow_up(bid, date=None, note=None):
    """Record one human follow-up on a bid. Returns the entry."""
    date = date or today_str()
    parse_date(date, "follow-up date")
    entry = {"date": date, "note": note}
    bid.setdefault("follow_ups", []).append(entry)
    bid["updated_at"] = today_str()
    return entry


def follow_ups_due(data, days=7, on=None):
    """Bids needing a follow-up: status 'bid', bid placed >= `days` ago,
    and no follow-up in the last `days` days. Returns [(bid, days_since_bid)]."""
    on = on or dt.date.today()
    due = []
    for bid in data["bids"]:
        if bid.get("status") != "bid":
            continue
        bid_date = bid.get("bid_date")
        if not bid_date:
            continue
        placed = parse_date(bid_date, "bid_date")
        age = (on - placed).days
        if age < days:
            continue
        follow_ups = bid.get("follow_ups") or []
        if follow_ups:
            last = max(parse_date(f["date"], "follow-up date")
                       for f in follow_ups if f.get("date"))
            if (on - last).days < days:
                continue
        due.append((bid, age))
    due.sort(key=lambda item: -item[1])
    return due


def list_bids(data, status=None, platform=None):
    out = list(data["bids"])
    if status is not None:
        out = [b for b in out if b.get("status") == status]
    if platform is not None:
        out = [b for b in out if b.get("platform") == platform]
    return out


def format_row(bid):
    amount = bid.get("bid_amount")
    amount = f"${amount:g}" if amount is not None else "-"
    budget = bid.get("budget_max_usd")
    budget = f"${budget:g} max" if budget is not None else "-"
    return (f"{bid['job_id']:>10}  {bid['status']:<9}  {amount:>7}  "
            f"{budget:<10}  {bid.get('date_found') or '-'}  "
            f"{bid.get('platform') or '-':<11}  {bid.get('title') or ''}")


def format_bid(bid):
    lines = [
        f"job_id:        {bid['job_id']}",
        f"title:         {bid.get('title')}",
        f"platform:      {bid.get('platform')}",
        f"url:           {bid.get('url') or '-'}",
        f"budget_max_usd: {bid.get('budget_max_usd')}",
        f"bid_amount:    {bid.get('bid_amount')}",
        f"bid_days:      {bid.get('bid_days')}",
        f"date_found:    {bid.get('date_found')}",
        f"bid_date:      {bid.get('bid_date') or '-'}",
        f"status:        {bid.get('status')}",
        f"notes:         {bid.get('notes') or '-'}",
        f"outcome:       {bid.get('outcome') or '-'}",
        f"amount_earned: {bid.get('amount_earned')}",
        f"fee:           {bid.get('fee')}",
        f"net:           {bid.get('net')}",
        f"updated_at:    {bid.get('updated_at')}",
    ]
    follow_ups = bid.get("follow_ups") or []
    if follow_ups:
        lines.append("follow_ups:")
        for f in follow_ups:
            lines.append(f"  - {f.get('date')}: {f.get('note') or ''}")
    else:
        lines.append("follow_ups:    none")
    return "\n".join(lines)


def build_parser():
    ap = argparse.ArgumentParser(
        prog="bid_tracker.py",
        description="JSON ledger of freelance bids. Tracks only — "
                    "it never bids or messages.")
    ap.add_argument("--ledger", default=DEFAULT_LEDGER,
                    help="ledger file (default: bids.json next to script)")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("add", help="track a new lead/bid")
    p.add_argument("--job-id", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--platform", required=True)
    p.add_argument("--url")
    p.add_argument("--budget-max-usd", type=float)
    p.add_argument("--bid-amount", type=float)
    p.add_argument("--bid-days", type=int)
    p.add_argument("--date", help="date found, YYYY-MM-DD (default: today)")
    p.add_argument("--notes")

    p = sub.add_parser("update", help="change a tracked bid's status/amounts")
    p.add_argument("--job-id", required=True)
    p.add_argument("--platform")
    p.add_argument("--status", choices=STATUSES)
    p.add_argument("--bid-amount", type=float)
    p.add_argument("--bid-days", type=int)
    p.add_argument("--bid-date", help="date the bid was placed, YYYY-MM-DD")
    p.add_argument("--outcome", help="what happened (won/lost reason, etc.)")
    p.add_argument("--amount-earned", type=float)
    p.add_argument("--fee", type=float, help="platform fee on the earnings")
    p.add_argument("--net", type=float, help="net after fee; auto-computed "
                   "from amount_earned - fee when both are given")
    p.add_argument("--notes")

    p = sub.add_parser("followup", help="record one human follow-up")
    p.add_argument("--job-id", required=True)
    p.add_argument("--platform")
    p.add_argument("--date", help="follow-up date, YYYY-MM-DD (default: today)")
    p.add_argument("--note")

    p = sub.add_parser("list", help="list tracked bids")
    p.add_argument("--status", choices=STATUSES)
    p.add_argument("--platform")

    p = sub.add_parser("due", help="unanswered bids needing a follow-up")
    p.add_argument("--days", type=int, default=7,
                   help="bid age in days that triggers a follow-up (default: 7)")

    p = sub.add_parser("show", help="show one tracked bid in full")
    p.add_argument("--job-id", required=True)
    p.add_argument("--platform")

    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        data = load_ledger(args.ledger)
    except (ValueError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    try:
        if args.command == "add":
            bid = add_bid(data, args.job_id, args.title, args.platform,
                          url=args.url, budget_max_usd=args.budget_max_usd,
                          bid_amount=args.bid_amount, bid_days=args.bid_days,
                          date_found=args.date, notes=args.notes)
            save_ledger(args.ledger, data)
            print(f"added: {bid['job_id']} ({bid['platform']}) — "
                  f"{bid['title']} [{bid['status']}]")
        elif args.command == "update":
            bid = find_bid(data, args.job_id, args.platform)
            if bid is None:
                print(f"error: no tracked bid for job {args.job_id}"
                      + (f" on {args.platform}" if args.platform else ""),
                      file=sys.stderr)
                return 1
            warnings = update_bid(
                bid, status=args.status, bid_amount=args.bid_amount,
                bid_days=args.bid_days, bid_date=args.bid_date,
                outcome=args.outcome, amount_earned=args.amount_earned,
                fee=args.fee, net=args.net, notes=args.notes)
            save_ledger(args.ledger, data)
            for w in warnings:
                print(f"warning: {w}", file=sys.stderr)
            print(f"updated: {bid['job_id']} — status {bid['status']}")
        elif args.command == "followup":
            bid = find_bid(data, args.job_id, args.platform)
            if bid is None:
                print(f"error: no tracked bid for job {args.job_id}"
                      + (f" on {args.platform}" if args.platform else ""),
                      file=sys.stderr)
                return 1
            entry = add_follow_up(bid, date=args.date, note=args.note)
            save_ledger(args.ledger, data)
            print(f"follow-up recorded for {bid['job_id']} on {entry['date']}")
        elif args.command == "list":
            rows = list_bids(data, status=args.status,
                             platform=args.platform)
            if not rows:
                print("no bids tracked yet")
            else:
                print(f"{'job_id':>10}  {'status':<9}  {'bid':>7}  "
                      f"{'budget':<10}  {'found':<10}  {'platform':<11}  title")
                for bid in rows:
                    print(format_row(bid))
                print(f"\n{len(rows)} bid(s)")
        elif args.command == "due":
            due = follow_ups_due(data, days=args.days)
            if not due:
                print(f"no follow-ups due (no unanswered bid older than "
                      f"{args.days} days)")
            else:
                print(f"follow-ups due — {len(due)} unanswered bid(s) "
                      f"older than {args.days} days:")
                for bid, age in due:
                    last = (bid.get("follow_ups") or [{}])[-1].get("date")
                    print(f"  {bid['job_id']}  {bid['title']} "
                          f"({bid['platform']}) — bid {age}d ago, "
                          f"last follow-up: {last or 'never'}")
        elif args.command == "show":
            bid = find_bid(data, args.job_id, args.platform)
            if bid is None:
                print(f"error: no tracked bid for job {args.job_id}"
                      + (f" on {args.platform}" if args.platform else ""),
                      file=sys.stderr)
                return 1
            print(format_bid(bid))
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
