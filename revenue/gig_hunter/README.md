# gig_hunter

Find freelance work, track bids, draft proposals. Three scripts, stdlib
only, no API key, no login, no pip install.

Promoted here from `rogersaucier12311-netizen/proof-of-work` on
2026-12-06 (audit §4.2, work-queue item 10). It is the only component in
this repository with a path to revenue that does not depend on a market
thesis.

```
gig_hunter_find.py     # search Freelancer, rank, save a run
bid_tracker.py         # JSON bid ledger; records, never bids
proposal_draft.py      # fills the Phase-1 template; never sends
runs/                  # run files; only the test fixture is committed
tests/                 # 65 tests
```

## Run it

```bash
python3 gig_hunter_find.py --quick            # 1 page/skill, top 10
python3 gig_hunter_find.py --skills "Python,Automation" --min-max 20
python3 proposal_draft.py --from-run runs/<stamp>-find.json --id 40845917 \
        --description-file desc.txt --bid-amount 20 --bid-days 7 --out draft.txt
python3 bid_tracker.py --help
```

It reads the public projects API only. It never logs in, never places a
bid, never sends a message. A person decides and sends; the software
tracks.

## Ranking, stated plainly

```
score = 2.0 * matched_skills
      + min(3.0, budget_max_usd / 100)
      - min(3.0, bid_count / 50)
      + 2.0 if posted <= 24h else 1.0 if <= 72h else 0
      + 1.0 per BOOST_WORD in title+preview (capped by list length)
```

Every term is capped except the skill term, which is what makes exact
skill matching matter more than anything else.

### Known ranking limits

These are properties of the formula, not bugs. Changing them is a product
decision.

- **A skill match is worth the same as recency.** +2 for one exact match,
  +2 for being under 24h old, so a month-old exact-match job ties a fresh
  unrelated one. If you want freshness to break ties, lower the recency
  term or raise the skill term — do not "fix" it silently.
- **The budget term saturates at $300.** Everything above $300 scores the
  same. That is deliberate for a $20–$200 job market and wrong if you
  start chasing larger contracts.
- **`BOOST_WORDS` is a flat list**, so "python" in a title scores the same
  as "ai agent". It is a tiebreaker, not a model.
- **FX rates are hardcoded** in `FX_TO_USD` and drift. They were last set
  for late-2026 levels. Refresh before trusting cross-currency ranking.
- **Currencies with no rate are excluded**, not guessed. The run file
  records them under `skipped_unknown_currency` and the console names
  them. Add the rate to `FX_TO_USD` to include a currency.

## Tests

```bash
python3 -m unittest discover -s tests -p 'test_*.py'
```

`runs/2026-12-01-2140-find.json` is a committed **fixture** in the real
output shape, not a live run. Live runs are ignored by git: they contain
third-party listing text and go stale in hours.
