#!/usr/bin/env python3
"""Auto Gig Hunter — slice 1: FIND THE JOBS (v0.2).

Fetches open Freelancer.com projects matching Roger's skills, ranks them,
and saves the run. Stdlib only — no API key, no login, no pip installs.
Single file, so it runs the same in Termux on the phone as on the Lenovo.

v0.2 changes (mobile rewrite):
- Skill lookup keeps EXACT name matches only (v0.1 pulled 31 substring
  matches like CakePHP for "PHP" and fetched 704 projects).
- Budgets are normalized to USD for scoring (v0.1 scored INR numbers as
  dollars, so INR jobs crowded the top).
- --quick: 1 page per skill, top 10, one line per job — a phone run
  finishes in about a minute instead of three.

Source: Freelancer's public project API
  GET https://www.freelancer.com/api/projects/0.1/projects/active/
  GET https://www.freelancer.com/api/projects/0.1/jobs/search/
Reading the public active-project list needs no token. Polite: 3s between
requests (robots.txt allows the /api/ paths; the site asks crawlers to be
gentle, so we are).

Usage:
  python3 gig_hunter_find.py --quick          # phone run
  python3 gig_hunter_find.py [--skills "Python,PHP,Automation"] [--min-max 20] [--top 15]

Output: ranked list on stdout + runs/<timestamp>-find.json
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.parse
import urllib.request

API = "https://www.freelancer.com/api/projects/0.1/"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) gig-hunter-find/0.1"}
DELAY = 3.0  # seconds between requests

DEFAULT_SKILLS = [
    "Python", "PHP", "Automation", "AI Development",
    "RPA Development", "AI Automation", "Software Architecture",
    "Salesforce App Development",
]
# Approximate FX to USD (Nov 2026) — only used to rank budgets fairly.
# Freelancer budgets come back in the client's currency; scoring INR
# numbers as dollars (as v0.1 did) wildly over-ranks INR jobs.
FX_TO_USD = {"USD": 1.0, "INR": 0.0114, "EUR": 1.16, "GBP": 1.34,
             "AUD": 0.66, "CAD": 0.73, "NZD": 0.60, "SGD": 0.77,
             "PHP": 0.017, "PKR": 0.0036, "BDT": 0.0082, "LKR": 0.0033}


# A currency missing from FX_TO_USD used to fall through to a rate of
# 1.0, i.e. 500,000 of an unknown currency scored as $500,000. The score
# is budget-driven, so the bug ranked invisible jobs at the top. Unknown
# currencies are now excluded from scoring and reported.
UNKNOWN_CURRENCY = None


def to_usd(amount, code):
    """Convert to USD, or None when the rate is unknown.

    None is deliberate: a caller must decide whether to show the job
    without a budget or drop it, rather than silently scoring it as if
    the number were dollars.
    """
    if amount is None:
        return 0.0
    code = (code or "USD").upper()
    rate = FX_TO_USD.get(code)
    if rate is None:
        return UNKNOWN_CURRENCY
    return float(amount) * rate
BOOST_WORDS = ["automation", "ai agent", "artificial intelligence",
               "workflow", "zapier", "make.com", "rpa", "chatbot",
               "api integration", "python"]


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def resolve_skill_ids(names):
    """job_names[] -> {name: id} via the jobs/search endpoint.

    The endpoint substring-matches, so "PHP" also returns CakePHP,
    Symfony PHP, phpMyAdmin... — keep ONLY exact (case-insensitive)
    name matches, otherwise the finder pulls hundreds of off-skill jobs.
    """
    q = urllib.parse.urlencode([("job_names[]", n) for n in names])
    d = get(API + "jobs/search/?" + q)
    out = {}
    res = d.get("result", [])
    jobs = res.get("jobs", []) if isinstance(res, dict) else res
    wanted = {n.lower(): n for n in names}
    for j in jobs:
        key = (j.get("name") or "").lower()
        if key in wanted:
            out[wanted[key]] = j["id"]
    time.sleep(DELAY)
    return out


def fetch_active(job_id, pages=5):
    """All active projects carrying one skill id, paged by offset."""
    found = []
    total = None
    for page in range(pages):
        offset = page * 100
        url = (API + "projects/active/?compact=true&job_details=true"
               f"&jobs[]={job_id}&limit=100&offset={offset}")
        d = get(url)
        res = d.get("result", {})
        if total is None:
            total = res.get("total_count", 0)
        batch = res.get("projects", [])
        found.extend(batch)
        time.sleep(DELAY)
        if len(found) >= (total or 0) or not batch:
            break
    return found


def score(p, my_skill_ids, now):
    """Transparent score: skill matches, budget (USD-normalized), bid pressure, recency, keywords."""
    jobs = p.get("jobs", []) or []
    matched = [j for j in jobs if j.get("id") in my_skill_ids]
    b = p.get("budget", {}) or {}
    code = (p.get("currency") or {}).get("code") or "USD"
    bmax_usd = to_usd(b.get("maximum"), code)
    if bmax_usd is None:
        # Unknown currency: no budget signal. Scoring it as $0 would be
        # as wrong as scoring it as raw dollars; neither is knowable.
        bmax_usd = 0.0
    bids = (p.get("bid_stats", {}) or {}).get("bid_count", 0) or 0
    posted = int(p.get("time_submitted") or p.get("submitdate") or 0)
    age_h = max(0.0, (now - posted) / 3600.0) if posted else 9999.0
    text = ((p.get("title") or "") + " " + (p.get("preview_description") or "")).lower()
    boost = sum(1 for w in BOOST_WORDS if w in text)

    s = 0.0
    s += 2.0 * len(matched)
    s += min(3.0, max(0.0, bmax_usd) / 100.0)      # budget: +1 per $100 USD max, cap 3
    s -= min(3.0, bids / 50.0)                     # bid stampede penalty, cap -3
    s += 2.0 if age_h <= 24 else (1.0 if age_h <= 72 else 0.0)
    s += min(3.0, float(boost))
    return round(s, 2), len(matched), bids, age_h, bmax_usd


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skills", default=",".join(DEFAULT_SKILLS))
    ap.add_argument("--min-max", type=float, default=20.0,
                    help="skip projects whose budget maximum is below this (USD)")
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--pages", type=int, default=2,
                    help="max API pages (100 projects each) per skill")
    ap.add_argument("--quick", action="store_true",
                    help="phone-friendly: 1 page per skill, top 10, one line per job")
    args = ap.parse_args()
    if args.quick:
        args.pages = 1
        args.top = 10

    names = [s.strip() for s in args.skills.split(",") if s.strip()]
    print(f"resolving {len(names)} skills ...", file=sys.stderr)
    ids = resolve_skill_ids(names)
    missing = [n for n in names if n not in ids]
    if missing:
        print(f"skills not found on Freelancer: {missing}", file=sys.stderr)
    my_skill_ids = set(ids.values())
    print(f"skill ids: {ids}", file=sys.stderr)

    seen = {}
    for name, jid in ids.items():
        batch = fetch_active(jid, pages=args.pages)
        print(f"  {name}: {len(batch)} active", file=sys.stderr)
        for p in batch:
            seen.setdefault(p["id"], p)
    print(f"deduped: {len(seen)} projects", file=sys.stderr)

    now = int(time.time())
    ranked = []
    skipped_currency = []
    for p in seen.values():
        if p.get("status") != "active":
            continue
        b = p.get("budget", {}) or {}
        code = (p.get("currency") or {}).get("code") or "USD"
        bmax_usd = to_usd(b.get("maximum"), code)
        if bmax_usd is None:
            # Excluded from the budget filter rather than guessed at.
            # The run reports how many were dropped, so the number is
            # visible instead of becoming a silent hole.
            skipped_currency.append(code)
            continue
        if bmax_usd < args.min_max:
            continue
        s, n_match, bids, age_h, _ = score(p, my_skill_ids, now)
        ranked.append({
            "id": p["id"],
            "title": p.get("title"),
            "url": "https://www.freelancer.com/projects/"
                   f"{p.get('seo_url')}.{p['id']}",
            "budget_min": b.get("minimum"),
            "budget_max": b.get("maximum"),
            "currency": code,
            "budget_max_usd": round(bmax_usd, 2),
            "bid_count": bids,
            "age_hours": round(age_h, 1),
            "skills": [j.get("name") for j in p.get("jobs", [])],
            "matched_skills": n_match,
            "score": s,
            "type": p.get("type"),
        })
    ranked.sort(key=lambda r: (-r["score"], r["age_hours"]))

    stamp = dt.datetime.now().strftime("%Y-%m-%d-%H%M")
    outdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "runs")
    os.makedirs(outdir, exist_ok=True)
    outpath = os.path.join(outdir, f"{stamp}-find.json")
    with open(outpath, "w") as f:
        json.dump({"generated_at": stamp, "skills": ids,
                   "min_max_budget": args.min_max,
                   "total_ranked": len(ranked),
                   "skipped_unknown_currency": {
                       c: skipped_currency.count(c)
                       for c in sorted(set(skipped_currency))},
                   "projects": ranked},
                  f, indent=2)

    print(f"\nranked {len(ranked)} projects (budget max >= ${args.min_max:g} USD) — saved to {outpath}")
    if skipped_currency:
        counts = ", ".join("%s x%d" % (c, skipped_currency.count(c))
                           for c in sorted(set(skipped_currency)))
        print(f"excluded {len(skipped_currency)} job(s) in currencies with no "
              f"FX rate on file ({counts}); add the rate to FX_TO_USD "
              f"rather than letting them score as dollars")
    print()
    for i, r in enumerate(ranked[: args.top], 1):
        age = f"{r['age_hours']:.0f}h ago" if r["age_hours"] < 48 else f"{r['age_hours']/24:.1f}d ago"
        if args.quick:
            print(f"{i:2d}. [{r['score']:>5}] ${r['budget_max_usd']:>7g} | "
                  f"{r['bid_count']:>3} bids | {age:>7} | {r['title'][:70]}")
            continue
        print(f"{i:2d}. [{r['score']:>5}] {r['title']}")
        print(f"     ${r['budget_min']:g}-${r['budget_max']:g} {r['currency']} "
              f"(~${r['budget_max_usd']:g} USD max) | "
              f"{r['bid_count']} bids | {age} | {', '.join(r['skills'][:5])}")
        print(f"     {r['url']}")


if __name__ == "__main__":
    main()
