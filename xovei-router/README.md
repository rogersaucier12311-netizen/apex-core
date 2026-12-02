# xovei-router — XOVEI Router Score v1.0 (C-728 decision, implemented)

**Status: IMPLEMENTED, UNCALIBRATED.** Stdlib-only Python. Tests:
`python3 -m unittest discover -s tests` — **30/30 pass**.

**Decision (delegated by Roger 2026-12-01 22:49 EST):** "whatever one
seems the best or an aggregate of them or do research and develop a
better version if needed." The answer is an **aggregate that develops a
better version**: it takes the Handoff Core's 4-factor advisory scorer as
its base (the only variant that exists as tested code) and folds in the
usable parts of the other five variants. Nothing here is presented as
calibrated — no routing-outcome data exists in the corpus to fit weights
against.

## The six C-728 variants (research)

| # | Variant | Formula / weights | Source | Calibration |
|---|---|---|---|---|
| 1 | W-score 3-term ("known formula") | W = 0.4P + 0.3M − 0.3R | Perplexity idx=271 (0.4·margin + 0.3·demand − 0.3·risk); `AGIOS_OS_CANONICAL_MASTER_SPEC_v9_0.md:171`; L1 #11–14 Pkg 12 (114 records, repetition count not attestations); DBX-B003 idx 037/046, idx 328 | Text only, **uncalibrated**. P/M/R undefined, and their meanings conflict (C-137, below). No code implements it. |
| 2 | W-score 4-term | W = 0.4P + 0.3M − 0.3R + 0.1H | Perplexity idx=24; DRV-B006 #39 (also #19/#48); DRV-B012 S-02 (5× with +0.1H vs 1× without, C-497) | Text only, **uncalibrated**. H is forked: Hardware health (DRV-B006 #39) vs Hardware availability (DBX-B003 idx 295/308 v5.0; DRV-B009 idx 113 — C-171). |
| 3 | Integer router weights | known status +2, entrypoint +2, dependencies ready +3, layer match +2, recent success +1, failure −2; record selection reasons; Guard-Stop: negative margin blocks execution, risk > 0.8 triggers quarantine unless overridden | Perplexity idx=147 JSON (consolidating a Jul 19 chatlog) | JSON only, **uncalibrated**. Perplexity-generated, unverified. |
| 4 | Item score | 0.22R + 0.18C + 0.14A + 0.14P + 0.12U + 0.10L − 0.10K | Perplexity idx=38 | Text only, **uncalibrated**. Factor letters undefined in the processed layer. A product/item scorer, not a router. |
| 5 | 90-video VEVO_SCORE / topic score | Topic weights: demand .20, monetization .18, proof .16, evergreen .14, service fit .12, affiliate .10, low cost .05, low policy risk .05 (sum 1.00) | Perplexity idx=38 entry 3 | Text only, **uncalibrated**. The processed layer gives no separate VEVO_SCORE formula; the topic weights are the only weights stated for the 90-video plan, so the two are recorded as one set (see counting note). A content-topic scorer, not a router. |
| 6 | Handoff Core 4-factor advisory profiles | score = w0·capability_match + w1·performance − w2·risk + w3·health; conservative (.35,.25,.30,.10), balanced (.40,.30,.20,.10), aggressive (.45,.35,.10,.10); hard gates; ROUTE_PROPOSAL or ABSTAIN | `handoff-core/agios/xovei.py` (2026-11-18); `UPLOADED_FILES_REVIEW_2026-11-26.md:48` | **Implemented code, 8/8 tests pass, uncalibrated** — semantics labelled "uncalibrated advisory ranking; not authorization". |

**Counting note.** The Perplexity export's C-728 text lists the item score,
the 90-video VEVO_SCORE, and the topic score as three "vs" items, but the
master file (§16 row 53) counts five schemes in the export (3-term, 4-term,
integer, "two idx=38 VEVO weight sets") plus the Handoff Core as the sixth.
The reconciliation adopted here: the topic weights ARE the 90-video
VEVO_SCORE's weights (the only weights the processed layer states for that
plan), so variants 5 counts once. If a separate VEVO_SCORE formula turns
up in a fuller read, this table gains a row; the implementation is
unaffected.

**C-137 (why the W letters were not reused).** The same formula carries
incompatible variable meanings: idx 063 (hardware/cluster leg) —
P = Processing capability, M = Memory (RAM), R = Route latency/friction,
H = Hardware health, dispatch by sign/magnitude; idx 081 (business leg) —
P = Profit potential, M = Momentum, R = Risk, H = Hardware availability
coefficient, thresholds ≥0.65 EXECUTE, 0.45–0.64 WATCH, <0.45 PASS
(`L1_DRV_B009.md:2357`). Same symbols, two different jobs. The aggregate
therefore keeps the *roles* (capability, performance, risk) under
unambiguous names and never reuses the letters P/M/R as factor names.

**Threshold provenance.** The 0.65 / 0.45 thresholds come from the idx 081
business leg (EXECUTE / WATCH / PASS) and are attested again in DRV-B006
#39 (W ≥ 0.65 execution trigger) and DBX-B007 idx 22 (≥0.65/0.45). They
are adopted as advisory bands, mapped to ROUTE_PROPOSAL / REVIEW /
ABSTAIN — the scorer proposes, it never executes.

## What the aggregate keeps, drops, and adds

**Kept**
- Variant 6 as the base: the factor shape (capability_match, performance,
  risk, health), the hard-gate philosophy, the ABSTAIN behaviour, the
  ROUTE_PROPOSAL/ABSTAIN return shape, and the safety property (advisory
  only, never authorization). Its balanced profile (.40/.30/.20/.10) is
  the weight anchor.
- The W-shape ordering (dominant factor 0.4, secondary 0.3, risk as a
  subtractive term) from variants 1–2.
- Variant 2's hardware term, taken as **availability** (the idx 081/v5.0
  meaning). Health already exists as a factor in variant 6, so H-as-health
  would double-count; H-as-availability answers a question the router
  actually needs (is the target up and reachable with capacity now?).
- Variant 3's **dependencies ready** (+3, the largest single integer
  weight in the corpus) — as a hard gate, not a score term: a candidate
  that cannot run now must not win on points.
- Variant 3's **selection reasons** — every decision carries its
  per-factor breakdown, gates, and defaults, so future calibration has
  data. (This is also the evidence base for fixing C-707 score drift:
  identical inputs must give identical scores; tested.)
- Variant 3's **Guard-Stop**: risk > 0.8 → QUARANTINE (release only by an
  approval record outside this module); negative margin blocks routing
  when a margin is supplied.
- Variant 5's **normalisation discipline**: the only variant whose weights
  sum to 1.00. All positive weights in every profile sum to 1.00.

**Dropped**
- The letters P/M/R as factor names (C-137 — same symbols, two jobs).
- Variant 4 (item score): wrong job — a product/appraisal scorer, factor
  letters undefined. Recorded here, not used.
- Variant 5 as a router: wrong job — a content-topic scorer. Its factors
  are noted as a future CONTENT-bucket sub-score, not built here.
- Variant 2's H-as-health (double-counts the health factor).

**Added (new in v1.0)**
- `track_record` (recent success, from variant 3's +1): the smallest
  positive weight, matching the integer evidence that it is the weakest
  signal. Unknown → neutral 0.5, recorded as a default.
- `availability` as a graded factor (see above).
- **Bucketing** (the build map's score → bucket step): 18 buckets from
  `02_XOVEI_ROUTER_BUILD_MAP.md`, each with a keyword set derived from
  its Purpose line. Affinity is word-boundary token overlap
  (hits / 3, capped at 1.0) — word-boundary on purpose, because the RSOS
  keyword-lane router's substring matching is a proven defect class
  (plan §3, F-13). Below the review threshold an atom abstains to
  UNCLASSIFIED_BUT_INDEXED, the build map's own bucket for material
  needing later routing, decoding, or human review.
- **Fail-closed defaults**: `dependencies_ready` defaults to False.
  Unknown `availability` / `track_record` default to neutral 0.5 and are
  listed in `defaults_applied` on the decision — never silent.

## The formula (v1.0)

Balanced (default); positive weights sum to 1.00 in every profile:

| Factor | Conservative | Balanced | Aggressive |
|---|---|---|---|
| capability_match | 0.30 | **0.35** | 0.45 |
| performance | 0.20 | **0.25** | 0.30 |
| health | 0.20 | **0.15** | 0.10 |
| availability | 0.20 | **0.15** | 0.05 |
| track_record | 0.10 | **0.10** | 0.10 |
| risk (subtractive) | −0.30 | **−0.20** | −0.10 |

```
score = w_match*capability_match + w_perf*performance
      + w_health*health + w_avail*availability + w_track*track_record
      - w_risk*risk
```

**Why these numbers (stated, not fitted).** Match and performance keep
the top two slots (the W 0.4/0.3 ordering and variant 6's ordering).
Health 0.15 splits variant 6's 0.10 and variant 2's +0.10 H-term;
availability takes the other half of that H-term at 0.15 (0.10 from the
H-term plus 0.05 reallocated from match/performance to hold the sum at
1.00). Track_record 0.10 is the smallest positive weight, matching
variant 3's evidence (recent success +1 is its smallest positive
integer). Risk −0.20 keeps variant 6's balanced penalty; conservative
and aggressive move it to −0.30 / −0.10. **All weights are initial and
uncalibrated** — they are a reasoned starting point, not a fitted model.
Recalibration needs labelled routing outcomes, which do not exist yet;
the decision records this module emits are the data that calibration
will be fitted to.

**Thresholds:** score ≥ 0.65 → ROUTE_PROPOSAL; 0.45 ≤ score < 0.65 →
REVIEW (hold for a human or an approval record); score < 0.45 → ABSTAIN.
Totals are rounded to 6 decimals *before* banding (binary floats make
exact-threshold totals land a hair below the threshold otherwise).

**Bucket arithmetic (balanced):** bucket candidates use neutral 0.5 for
performance/health/availability/track_record and risk 0.0 by design
(buckets are output files, not executors — a bucket carries no execution
risk; misrouting risk is the affinity itself). So total = 0.35·affinity
+ 0.325: 3+ keyword hits → 0.675 ROUTE_PROPOSAL; 2 hits → 0.558 REVIEW;
1 hit → 0.442 ABSTAIN; 0 hits → 0.325 ABSTAIN (to
UNCLASSIFIED_BUT_INDEXED).

## Relation to handoff-core/agios/xovei.py

**Extends, alongside — does not replace.** The Handoff Core files are
untouched. This module reuses the Candidate field names, the hard-gate
philosophy, and the ROUTE_PROPOSAL/ABSTAIN shape, and provides
`from_handoff_candidate()` to convert a Handoff Core Candidate (with
`dependencies_ready` as a required argument — a safety gate is never
defaulted silently). Use the Handoff Core scorer where a 4-factor
advisory ranking is enough; use this module where the router needs
availability, track record, thresholds, guard-stops, selection reasons,
or bucketing.

## Usage

```python
from xovei_scoring import RouteCandidate, score, route, route_atom

# Score candidates for a task/engine.
rec = route([
    RouteCandidate(name="lenovo", capability_match=0.9, performance=0.8,
                   risk=0.2, health=0.9, availability=0.9,
                   track_record=0.7, dependencies_ready=True),
])
# -> {"decision": "ROUTE_PROPOSAL", "candidate": "lenovo",
#     "score": 0.815, "authorization": None, ...}

# Route an atom's text to a build-map bucket.
rec = route_atom("This architecture spec is a build manual and user guide.")
# -> {"decision": "ROUTE_PROPOSAL", "bucket": "DOCS", "score": 0.675, ...}

rec = route_atom("zebra xylophone quantum banana")
# -> {"decision": "ABSTAIN", "bucket": "UNCLASSIFIED_BUT_INDEXED", ...}
```

## What is still open

- **Calibration.** The weights are reasoned, not fitted. Fitting needs
  labelled routing outcomes (atom → correct bucket, candidate → outcome),
  which do not exist in the corpus. Do not call v1.0 calibrated.
- **Bucket affinity is keyword-based.** Word-boundary overlap is a v1.0
  heuristic, not semantic routing. A real affinity model (embeddings or
  a learned classifier) is a later step; it needs the canonical atom set
  from plan Step 1–2 first.
- **Per-bucket factor data.** Bucket routing uses neutral defaults for
  performance/health/availability/track_record. Real per-bucket values
  need the canonical dual-database (plan Step 2) to measure them.
- **CONTENT-bucket sub-score.** Variant 5's topic weights (demand,
  monetization, proof, evergreen, service fit, affiliate, low cost,
  policy risk) are a natural sub-score for CONTENT decisions; not built
  here — it belongs to the DECISION_ENGINE bucket work.
- **Factor definitions for variant 4's letters** (R/C/A/P/U/L/K) remain
  undefined in the processed layer; if they turn up, record them — do
  not guess them.
- **DBX-B001 unread blocks** (136 blocks / ~143,400 words) may hold
  further routing formulas; the variant list is "as known from the
  processed layer" until that read closes.
