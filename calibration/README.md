# Calibration loop — routing feedback, research, and continuous update

**Status: STAGED, UNCALIBRATED.** The loop is built and tested (71/71
tests pass — 35 router + 36 per-component), but no real routing-outcome
data exists yet — the first real calibration cannot happen until at least 30 checked outcomes
accumulate. Until then the scorer stays on XOVEI Router Score v1.0
weights. Do not call the router calibrated.

**What it does (Roger's words, 2026-12-01 22:58 EST):** "as the data
is routed and the results stored and checked etc., that the results
are used for research and to calibrate and that it should be
continuously updated when the data shows its needed." Plus the scope
expansion (23:01 EST): the research is not limited to the corpus, and
the improvement inputs are not limited to the scorer's own decisions —
all data is a possible source of improvement.

**Safety property (inherited, never weakened):** a route score is an
advisory ranking and NEVER grants permission. Calibration changes
weights, which changes future routing — so every update is bounded,
audited, and reversible (see "Automatic-update rules" below). The
scorer itself is untouched: this module lives in `calibration/` and
reads/imports `handoff-core/` and `xovei-router/` without modifying
either.

## Files

| File | What it is |
|---|---|
| `store.py` | SQLite outcome + evidence store (same file as the Handoff Core ledger). Append-only triggers, record hashes, idempotency keys, heartbeats, dead-letter queue, release manifest, sentinel runs, monitoring table, online backup. |
| `registry.py` | Pluggable evidence-source registry (8 built-in sources). |
| `checker.py` | Judges stored decisions against outcomes (correct / wrong / unknown) and health items (pass / fail). |
| `stats.py` | Platt scaling, Brier, ECE/MCE, AUC, log-loss, Beta-binomial shrinkage, point-biserial, PSI, DDM, evidence decay. |
| `counterfactual.py` | Replay + SNIPS off-policy evaluation, epsilon-greedy and Thompson-sampling exploration. |
| `sentinel.py` | Frozen golden routing set (25 seed cases) + the scorer mirror used to evaluate proposed weights. |
| `calibrator.py` | The update rules: proposal, gates, auto-apply, REVIEW, rollback, freeze/kill. |
| `components.py` | Per-component profiles (registry, parameters, evaluators, template, future components). |
| `component_calibrator.py` | The generic per-component engine: coordinate search, the same gates per component, monitoring-only handling, component rollback/review, per-component golden checks, status. |
| `report.py` | The research report (per-factor value, per-bucket accuracy, reliability, drift, PGR, label delay, monitoring). Per-component sections via `--component` / `--all-components`. |
| `cli.py` | The runner: `init`, `route`, `route-atom`, `record-outcome`, `record-evidence`, `check`, `calibrate`, `apply-review`, `issue-approval`, `rollback`, `report`, `status`, `golden`, `heartbeat-check`, `kill`/`unkill`, `freeze`/`unfreeze`, `backup`, `components`. `check` / `calibrate` / `report` / `status` / `golden` / `rollback` / `kill` / `freeze` accept `--component` (default `router`). |
| `golden/golden_routing.json` | The frozen golden set, v1 (25 cases). Grows only via `golden add`. |
| `golden/extractor.json`, `golden/dual_db.json`, `golden/graph_engine.json` | Per-component golden sets, v1 (8 / 4 / 5 cases). Grows only via `golden add --component <id>`. |
| `golden/safe_run.json`, `golden/handoff_core.json` | Monitoring sentinel files (safe-run T9/T10 expectations, handoff-core test_router_gate + chain-invalid alert). Evaluated for monitoring, never gating an auto-apply (there is none). |
| `tests/test_calibration.py` | 35 tests. Run: `python3 -m unittest calibration.tests.test_calibration` from the repo root. |
| `tests/test_components.py` | 36 tests. Run: `python3 -m unittest calibration.tests.test_components` from the repo root. Full suite: `python3 -m unittest discover -s calibration/tests` (71 tests). |

## How the loop works

1. **Route** (`route` / `route-atom`): scores via the real
   `xovei_scoring` module and records the decision with its factors,
   ranking, propensity, policy version, release id, stage
   (live/shadow/canary), and — for candidate routing — every
   candidate's factors (so a new policy can be replayed). Exploration
   (`--explore epsilon|thompson`) picks a non-top candidate among
   guard-passing ones only; the choice and its propensity are logged.
   Exploration is OFF by default.
2. **Record outcomes** (`record-outcome`): success / failure / partial
   / terminal labels (`hard_error`, `budget_exhausted`, `gave_up`,
   `looped`, `wrong`) / bucket confirmations. Each outcome carries a
   provenance (human / checker / system / router) and an idempotency
   key; a retried write replays instead of double-recording. Outcomes
   are labelled under the versioned label contract (v1.0, in the
   `label_contracts` table).
3. **Check** (`check`): judges every new outcome/evidence item.
   Missing outcomes are `unknown` — never counted as wrong. Partial
   outcomes do not judge a decision. Stale outcomes (> 90 days after
   the decision), self-confirmation (the router agreeing with itself),
   and other per-source disqualifications are recorded as
   `disqualified`, never silently dropped. Router-provenance outcomes
   are judged but EXCLUDED from weight calibration (the loop must not
   learn from its own shadow).
4. **Calibrate** (`calibrate`): aggregates the checked set and either
   applies a bounded update or emits a REVIEW proposal. Idempotent:
   re-running with no new checked outcomes is a no-op.
5. **Report** (`report`): the research view of the same data.
6. **Rollback** (`rollback`): restores the previous weights from the
   ledger; itself a ledgered, reversible calibration row.

## Automatic-update rules (implemented exactly)

An update applies automatically ONLY when ALL hold:

- (a) **≥ 30 newly checked** routing/bucket verdicts since the last
  calibration.
- (b) **Clear improvement**: the proposed weights reduce error on
  the checked set by **≥ 10% relative AND ≥ 0.02 absolute**, AND the
  holdout error (most recent third, by time) is **not worse**. The
  10%/0.02 margin is a noise floor: on 30–100 checked items a smaller
  "improvement" is indistinguishable from sampling noise.
- (c) **No single factor moves > 0.05** in one update.
- (d) **Total weight movement ≤ 0.20 and total threshold movement
  ≤ 0.05** in one update, and the **cumulative drift from the v1.0
  baseline stays within the drift budget (0.50)**. Ten small,
  bounded, "clearly improving" updates can walk the router somewhere
  no one validated — the budget is the envelope that stops that.
- (e) **Ledgered**: the change is written with before/after weights
  and thresholds, sample sizes, error before/after (full set and
  holdout), shadow evaluation, sentinel result, Platt held-out
  result, the evidence checkpoint, and a revert marker. A release
  manifest entry (version `weights/N`, manifest SHA-256) is created.
- (f) **Tightening-only**: the route threshold is not decreased, the
  |risk weight| is not decreased. Gates and bucket keywords are never
  changed by the calibrator at all — those go through REVIEW.
- (g) **No significant drift**: PSI < 0.25 and the DDM error stream
  is not in 'drift'. A drift alarm **freezes** the loop and goes to
  REVIEW — it never triggers a recalibration. (A detector firing says
  the relationship changed, not that recalibration will help; the
  most likely cause in this build is an upstream break, and
  recalibrating would bake it in.)
- (h) **Golden set passes**: no safety-critical regression; non-safety
  regressions within epsilon (max(1, 10% of non-safety cases)). The
  golden file's SHA-256 must match the pinned hash — a mismatch means
  the file changed outside the versioned path, and the loop freezes.
- (i) **Dead-man's switch has not tripped**: the last successful loop
  run is within 7 days. A loop that stopped running three weeks ago
  must not wake up and auto-apply on stale data.
- (j) **Not killed, not frozen.**

If any condition fails, the calibrator emits a REVIEW proposal in the
Handoff Core approval shape (exact plan, human-approved, plan hash
computed with the core's `plan_digest`) and applies NOTHING. A
proposal for the same evidence checkpoint and parameters is never
duplicated. Applying a proposal (`apply-review`) requires a human
approval binding that exact plan, consumed on use. Rollback requires
its own exact approval the same way.

**What the calibrator proposes:** weights from per-factor
point-biserial correlation with correctness (step 0.10 × r, clamped
to ±0.05, positives renormalised to sum 1.00); thresholds from a
cost-weighted grid search (default costs: false-route 1.0,
false-abstain 1.0, review 0.3 — the 0.65/0.45 thresholds assume equal
costs and 50% prevalence, so the costs are human-set and versioned in
the proposal); deterministic guards from constraint mining (recurring
failure clusters become guard PROPOSALS, never auto-applied); Platt
scaling fitted on the training two-thirds and evaluated on the
held-out third — diagnostic only, never applied to the scorer
(applying it would change the scorer's semantics: a scorer change,
REVIEW + version bump).

**Only the `balanced` profile is calibrated.** Conservative and
aggressive are derived by fixed offsets (see
`calibrator.PROFILE_DELTAS`).

## Evidence-source registry

Any data can be a source of improvement. Each source states what it
may change, how much one checked item counts (trust weight), the
minimum sample, and what disqualifies it. Only `routing_outcome`,
`bucket_correction`, `user_override`, and `benchmark` inform weights
and thresholds; the rest inform gates/defaults/keywords through
REVIEW proposals and appear in the report.

| Source | May change | Trust | Min sample |
|---|---|---|---|
| `routing_outcome` | weights, thresholds, gates | 1.0 | 30 |
| `bucket_correction` | bucket_keywords, thresholds, weights | 1.0 | 10 |
| `extractor_check` | gates, defaults | 0.8 | 5 |
| `db_health` | gates, defaults | 0.8 | 5 |
| `ledger_pattern` | gates, defaults | 0.7 | 5 |
| `audit_finding` | gates, defaults | 0.7 | 3 |
| `user_override` | all five | 1.0 | 1 |
| `benchmark` | weights, thresholds, bucket_keywords | 0.6 | 10 |

New sources register with `registry.register_source()` (same keys;
unknown sources are rejected by the store). Evidence is weighted by
trust × time-decay (half-life 90 days) in every aggregate.

## Shadow, canary, release

- **Shadow:** every proposal carries a shadow evaluation — the
  checked set re-scored under the proposed weights (agreement rate
  with live decisions, would-be error). Shadow results are logged,
  never acted on.
- **Canary:** a REVIEW-approved change may name `canary_buckets`;
  the release records the scope and the report surfaces per-bucket
  accuracy for canary vs other buckets afterwards. Weight changes
  apply globally (there is no per-bucket weight in v1.0); the canary
  mechanism is for bucket-keyword/gate changes, which always go
  through REVIEW.
- **Release manifest:** every applied update creates a release
  (`weights/N`) with the full manifest (weights, thresholds, formula
  version, sentinel version, stage, canary scope) and its SHA-256.
  Every decision row carries its `release_id`, so "which version
  decided this?" is answerable from the ledger.
- **Pre-registered rollback criteria:** every release records them
  (error on the next 30 checked outcomes above error-after + 0.05,
  or PSI ≥ 0.25). `report` evaluates them and prints "rollback
  recommended" when they are met. The path back (flip to the previous
  release via `rollback`) is the tested operation.

## Drift, monitoring, heartbeat, kill switch

- **PSI** on score distributions (reference = oldest half of checked
  scores, current = newest half; < 0.1 stable, 0.1–0.25 moderate,
  ≥ 0.25 significant) and **DDM** on the checker error stream
  (warning at p+s ≥ p_min+2s_min, drift at +3s_min). Alarm → freeze +
  investigate, never auto-recalibrate.
- **Monitoring in layers** (`monitoring` table, one row per day per
  bucket): decision counts, mean score, fraction above the route
  threshold, fraction quarantined, outcomes arrived, accuracy so far,
  max PSI. `report` refreshes today's rows.
- **Label delay is explicit**: the report shows median delay and how
  many decisions are still awaiting outcomes after 7/30 days. "No
  outcome yet" is waiting, never bad.
- **Heartbeat / dead-man's switch** (`heartbeats` table): `check`
  and `calibrate` write a heartbeat (job `calibration-loop`,
  expected daily, 6 h grace). `heartbeat-check` lists overdue jobs.
  The checker must run independently of the job it watches — the
  phone should be the second watcher (a single laptop cannot alert
  while it is off).
- **Kill switch** (`kill` / `unkill`): halts all calibration updates
  without deploying code; ledgered, human-cleared.
- **Terminal outcomes**: every run ends in a labelled terminal
  outcome (`success` / `hard_error` / `budget_exhausted` / `gave_up`
  / `looped` / `wrong`) — never just "no exception". All five
  non-success labels are failure-equivalent for the checker.

## Append-only, hashing, backup

- **Triggers** refuse UPDATE of content columns and any DELETE on
  `decisions`, `outcomes`, `evidence`, `calibrations`,
  `review_proposals`, `releases`, `sentinel_runs`. Bookkeeping
  columns (ledger ids; evidence status/verdict; proposal status) may
  still change. Corrections are new rows (`supersedes_outcome_id`),
  never edits.
- **Record hashes**: every content row carries a SHA-256 of the
  canonical JSON of its content fields, computed once at insert.
  `verify_store` (and `status`) recomputes them and runs
  `PRAGMA quick_check`.
- **Idempotency keys**: outcome writes (UNIQUE key) and ledger events
  (`<table>:<record_id>`) replay instead of double-writing.
- **Backup**: `backup --dest PATH` uses the sqlite3 online-backup
  API (never `cp` a live DB — main + `-wal` + `-shm` together are the
  database), runs `quick_check` on the copy, and ledgers the head
  hash. Restore drill: restore to a scratch copy, run `verify_chain`
  + `golden eval` on it. (Verified against the real core: its
  `connect()` already sets WAL + synchronous=FULL + foreign_keys=ON
  and a 30 s busy timeout — the hardening the research report asked
  for is already the core's behaviour; what this module adds is
  `quick_check`, the backup command, and the single-factory
  discipline via `store.connect`.)
- **Dead-letter queue**: malformed evidence/outcomes go to
  `dead_letter` with the raw payload and the failure — never silently
  dropped, never partially processed.

## Reliability: measure before recalibrating

The report's reliability section (ECE / MCE / Brier / AUC) answers
whether "0.7" actually succeeds ~70% of the time — the 0.65/0.45
thresholds are meaningless until that is measured. Platt scaling
(2 parameters, fitted on held-out outcomes) is the first calibrator
for a small outcome store; isotonic regression is NOT implemented
(it overfits below ~1,000 labelled outcomes). A 2026 benchmark found
Platt improves log-loss in only ~50% of runs, so the fitted map is a
diagnostic, never unvalidated truth — the holdout gate is the guard.

The counterfactual section reports replay and SNIPS values for the
current weights against the logged policy (valid only on the
agreement subset; coverage below 0.5 is weak support) and
Performance Gap Recovered (PGR) from the exploration slice: the
exploration slice IS the random-mixing baseline, so PGR =
(Q_router − Q_random) / (Q_best − Q_random). With a deterministic
logging policy, IPS is degenerate (propensity 1 for the winner, 0
for everything else) — that is exactly why the exploration slice
exists. Until exploration data accumulates, PGR is reported as
unavailable, honestly.

## Running the loop

From the apex-core repo root, database at `state/continuity.db`
(override with `--db`):

```sh
python3 -m calibration.cli init
python3 -m calibration.cli route --candidates cands.json [--explore epsilon --epsilon 0.05]
python3 -m calibration.cli route-atom --text "sqlite schema query"
python3 -m calibration.cli record-outcome --decision-id dec_... --outcome success
python3 -m calibration.cli record-evidence --source extractor_check --subject-type run \
    --subject-id run_42 --kind extractor_run --payload '{"atoms_extracted": 100, "atoms_valid": 99, "run_id": "run_42"}'
python3 -m calibration.cli check        # judge new outcomes/evidence
python3 -m calibration.cli calibrate    # apply or propose
python3 -m calibration.cli report       # research view
python3 -m calibration.cli status       # health at a glance
python3 -m calibration.cli backup --dest backups/continuity-20261202.db
```

**Scheduling:** daily. On the Lenovo, Task Scheduler (or cron under
WSL) running `check` then `calibrate`; on the phone, Termux job
scheduler; or on demand. What triggers a run: the schedule, or a
human after a batch of outcomes arrives. The run is idempotent.
`heartbeat-check` (from the other device, or at shell login) is how
a missed run is noticed.

**Human-approval flow for a REVIEW proposal:**

```sh
python3 -m calibration.cli calibrate            # emits proposal prp_...
python3 -m calibration.cli rollback --dry-run   # (for rollbacks) prints the exact plan
python3 -m calibration.cli issue-approval --actor-id roger \
    --action-type calibration.apply --scope calibration \
    --parameters '{"weights": {...}, "thresholds": {...}}'
python3 -m calibration.cli apply-review --proposal-id prp_... \
    --approval-id apr_... --actor-id roger
```

## External sources (what was adopted, and from where)

Research base (prior work): Platt 1999; Niculescu-Mizil & Caruana
2005 (Platt vs isotonic); Manokhin & Grønhaug 2026 (Platt improves
log-loss in only ~50% of runs — holdout validation required);
Lawrence, Gajane & Riezler (counterfactual learning degeneracies
under deterministic logging); Gama et al. (DDM); PSI credit-scorecard
bands (< 0.1 / 0.1–0.25 / ≥ 0.25); Beta-binomial shrinkage;
approval-gated self-modification (Soni 2026, arXiv:2607.13070 —
tightening changes may auto-apply, loosening changes always require
a human merge; proposal authority ≠ release authority).

Internet research, 2026-12-02
(`~/workspace/research_notes/agios-missed-pieces-research-20261202-0402/report.md`,
findings A1–G8, ranked top 10; verified live where noted, the rest
index-level):

- **A1 ECE / reliability** — https://www.rayaq.ca/ml-models/calibration
  (verified live). Adopted: ECE/MCE/Brier/AUC in the report.
- **A2 Platt scaling, isotonic only at 1,000+** — same source; also
  https://www.kdnuggets.com/a-deep-dive-into-calibration-of-language-models-platt-scaling-isotonic-regression-temperature-scaling.
  Adopted: 2-param Platt on held-out outcomes, diagnostic only.
  scikit-learn cited only for the sample-size guidance — NOT adopted
  (heavy dependency; the fit is ~30 lines of stdlib).
- **A3 propensity logging** — https://arxiv.org/pdf/1809.03084,
  https://storage.googleapis.com/arxiv-dataset/arxiv/arxiv/pdf/1811/1811.02672v2.pdf.
  Adopted: propensity + policy_version + all-candidate scores on
  every decision row; deterministic logs make IPS degenerate, hence
  the exploration slice.
- **A4 exploration (ε-greedy / Thompson)** —
  https://app.skillstechtalk.com/lessons/b0c0c51c-ab18-4b9a-a3aa-211a3416d34e/read,
  https://alimiraftab.github.io/blog/2026/03/09/rrr-13-multi-armed-bandits-in-recommendation/.
  Adopted: ε-greedy (default off, ε = 0.05) and Thompson sampling
  (`random.betavariate`) over Beta posteriors, guard-passing
  candidates only.
- **A5 cost-weighted thresholds** —
  https://casrai.org/guides/youdens-j-index-roc-threshold-selection,
  https://www.technolynx.com/post/setting-defensible-thresholds-where-cost-weighted-roc-analysis-applies/.
  Adopted: grid search with human-set costs; Youden's J assumes
  equal costs and 50% prevalence, so it is reported nowhere as an
  optimum.
- **A6 Bayesian updating with forgetting** — same bandit source as
  A4. Adopted: Beta posteriors per candidate + exponential decay
  (half-life 90 days) on evidence weights. Full LinUCB/LinTS
  deferred.
- **B1 PSI + KS** — https://kindatechnical.com/data-science/model-monitoring-drift-detection.html.
  Adopted: PSI (10 bins, ≥ 30 points per side). KS not implemented
  (PSI covers the need at this scale).
- **B2 DDM + ADWIN** — https://mlmonitoring.report/posts/concept-drift-detection-methods/
  (verified live). Adopted: DDM on the checker error stream.
  ADWIN-lite deferred (DDM covers the binary stream).
- **B3 monitor in layers; label delay** — same drift sources.
  Adopted: monitoring table + label-delay stats in the report.
- **B4 never recalibrate on a drift alarm** — same source. Adopted:
  alarm → freeze + investigate.
- **C4 random-mixing baseline / PGR** —
  https://www.chriswirz.com/engineering/aif-03-model-routing/index.html
  (verified live). Adopted: PGR from the exploration slice.
- **D1 frozen sentinel set** —
  https://sensorbook.icsgen-ai.org/part-12-edge-embedded-streaming-and-federated-sensor-ai/module-62-on-device-continual-learning/section-62.7.html
  (verified live). Adopted: `golden/` + gate.
- **D2 shadow → canary, pre-registered rollback criteria** —
  https://aigovernanceengineer.com/patterns/staged-rollout-rollback-criteria,
  https://www.dataknobs.com/agentic-ai/14-ai-agent-deployment.html.
  Adopted: shadow evaluation on every proposal, canary scope on
  releases, pre-registered rollback criteria.
- **D3 versioned release bundle + cumulative-drift budget** —
  sensorbook source above. Adopted: `releases` table + drift budget.
- **D4 constraint mining** — https://www.neurals.ca/agents/concepts/continual-learning/.
  Adopted: guard proposals from recurring failure clusters.
- **D5 feedback-loop / selective-labels defences** —
  https://www.mantramindai.in/courses/ai-safety-guardrails/lessons/how-do-you-prevent-feedback-loops-that-reinforce-bias,
  https://design.babushkai.com/16-ml-systems/10-label-ground-truth-systems.
  Adopted: exploration slice + propensity logging + sentinel set +
  router-provenance exclusion from calibration.
- **D6 label contract** — same ground-truth source. Adopted:
  versioned `label_contracts` table; outcomes pin the contract
  version in force at decision time; corrections append, never
  overwrite.
- **E1 SQLite hardening** — https://llmbestpractices.com/backend/sqlite,
  https://www.productionhardening.org/backup-recovery-data-integrity/.
  Verified: the core already sets WAL + synchronous=FULL +
  foreign_keys=ON + 30 s busy timeout. Added here: `quick_check`,
  the backup command, single-factory discipline.
- **E2 append-only triggers** — https://hlog.dev/blog/append-only-journal-on-workers-and-d1,
  https://www.madgettlaw.com/practice-lab/sqlite-is-enough/.
  Adopted: triggers on the calibration tables. (The core `events`
  table itself has no triggers — adding them would modify
  handoff-core, which is out of scope for this module; flagged as a
  follow-on for the core.)
- **E4 hash chain / idempotency / canonical JSON** —
  https://cybercli.com/docs/engines/audit-log/. Adopted: record
  hashes, idempotency keys, frozen `canonical_json`. (The core's
  chain is the trust anchor; this module's hashes cover its own
  tables. Detached Ed25519 checkpoint signing is a future step —
  it needs a key and a signing step.)
- **E5 event-schema versioning + dead-letter queue** —
  https://dhruvdoshi.github.io/notes/event-driven-architecture-pitfalls-and-how-to-avoid-them/.
  Adopted: dead-letter queue, `schema_version` in state, versioned
  label contracts. Full per-type event versioning is a follow-on.
- **G1 labelled terminal outcomes** —
  https://loopandretry.github.io/posts/measuring-agent-failure-in-production/.
  Adopted: terminal outcome taxonomy.
- **G3 heartbeat / dead-man's switch** —
  https://dev.to/quietpulse-social/how-to-detect-missed-scheduled-tasks-before-they-break-production-194j.
  Adopted: `heartbeats` table + dead-man gate. Hosted heartbeat
  services (Healthchecks.io, Cronitor, Better Stack) NOT adopted —
  paid/cloud; the SQLite table + a manual check is the $0 version.
  Residual gap, stated honestly: a single laptop cannot alert while
  it is off — the phone is the second watcher.
- **G6 backup + restore drill** — production-hardening source above.
  Adopted: online backup + `quick_check` + drill procedure.
- **G7 kill switch** —
  https://dev.to/muhammad_yawar_malik/what-100-production-incidents-taught-me-about-system-design-17h1.
  Adopted: `kill` / `unkill`.

**Deliberately NOT adopted (do not fit the $0/stdlib constraint):**
scikit-learn, River, vector DBs / embedding APIs (Chroma/Qdrant/
Pinecone, OpenAI embeddings), Yjs / Automerge / cr-sqlite,
Electric / PowerSync / Zero, hosted observability (Datadog/
PagerDuty) and hosted heartbeat services. **Deferred, not
rejected:** isotonic regression (needs ≥ 1,000 labelled outcomes),
full LinUCB/LinTS, dense embeddings (only on a measured recall gap),
full CRDT sync, LLM-as-judge as the sole checker (a judge that
shares the router's blind spots is not independent ground truth —
human + sentinel stay the anchor).

## What is still open

- **Real outcome data.** The first real calibration needs ≥ 30
  checked outcomes. Until routing runs through this loop in
  production use, every weight is the uncalibrated v1.0.
- **Human-confirmation path for bucket correctness.** Bucket rows
  are judged by `confirmed` outcomes (human confirmation or
  downstream success) and `bucket_correction` evidence. There is no
  automated bucket checker yet — a human (or a downstream success
  signal) must confirm buckets, or bucket accuracy stays unknown.
- **Golden-set growth.** The seed has 25 cases; the target is
  50–200, grown from real failures (every real failure becomes a
  permanent regression case via `golden add`). The set only grows by
  human addition.
- **Threshold costs.** The default costs (false-route 1.0,
  false-abstain 1.0, review 0.3) are placeholders. Roger should set
  them from what a missed good candidate vs a routed bad candidate
  actually costs him — the threshold search is only as honest as
  the costs.
- **Per-bucket thresholds.** The cost search is global; A5 argues
  for per-bucket thresholds (base rates differ wildly across the 18
  buckets). Not implemented — the v1.0 scorer has one threshold pair.
- **Outcome latency.** How long after a routing decision its outcome
  is known is not yet measured; DDM and the holdout gate assume
  outcomes arrive within weeks, not months. If latency is months,
  the loop's feedback is slow and the label-delay report is the
  early warning.
- **Checker independence.** The checker is rule-based + human; if a
  model-based checker is ever added, D5's warning applies hardest
  there — it must be independent of the router's blind spots.
- **Two-device sync.** The single-writer vs append-only-merge
  decision for the laptop/phone dual DBs is still open (see the V1
  plan addendum). This loop assumes one writer per database file.
- **Core `events` table triggers.** The calibration tables are
  trigger-protected; the core ledger table is not (modifying
  handoff-core is out of scope here).

## Per-component calibration (Roger, 2026-12-01 23:36 EST)

"i want the continuous update and upgrade system to be applied to
every aspect of the AGIOS build individually." Each component gets
its OWN loop — own tunable parameters, own decisions/outcomes, own
golden cases, own calibration state (`component_state`), own
releases (`<component>/v<N>`), own calibration history, own
evidence checkpoint — with the SAME gates as the router loop,
applied per component. No shared pool: calibrating one component
never moves another, and a freeze/kill on one never affects another
or the router. The router loop is untouched (`calibrator.py`
behaviour is unchanged; the 35 router tests still pass).

### Components and parameters

Sources below are `file:line`, verified against the real code
2026-12-02. `step` is the max absolute move per update;
`tighten` is the direction that tightens safety (a move the other
way goes to REVIEW, never auto-applies).

**router** (tunable, descriptive profile only — points at the
existing calibrator; the loop is NOT reimplemented). No parameters
here; weights/thresholds live in the router loop. Golden:
`golden/golden_routing.json`.

**extractor** (tunable). Decision: atom kept / flagged defensive.
Outcome: human/downstream judgement (clean vs flagged).

| Parameter | Value | Type | Range | Step | Tighten | Source |
|---|---|---|---|---|---|---|
| max_chunk_chars | 1800 | int | 200–10000 | 100 | – | `extractor/extractor.py:141` |
| min_atom_chars | 20 | int | 1–200 | 5 | up | `extractor/extractor.py:142` |
| max_atom_chars (flag-only) | 4000 | int | 500–20000 | 250 | down | `extractor/extractor.py:143` |
| word_boundary_window | 100 | int | 0–500 | 25 | – | `extractor/extractor.py:224` |
| enc_garbage_threshold | 0.02 | float | 0–0.20 | 0.01 | down | `extractor/extractor.py:332` |
| control_chars_threshold | 0.05 | float | 0–0.30 | 0.01 | down | `extractor/extractor.py:334-335` |
| boilerplate_threshold | 0.5 | float | 0.1–0.95 | 0.05 | down | `extractor/extractor.py:340-343` |
| single_token_min | 10 | int | 3–50 | 2 | down | `extractor/extractor.py:345` |
| alpha_min_fraction | 0.15 | float | 0–0.6 | 0.05 | up | `extractor/extractor.py:347-348` |

REVIEW-only (never auto-tuned): DEFINITION window 200 chars /
length < 600 (`:290`), type keyword rules + precedence order
(`:274-309`), heading split `#{1,6}` (`:203`). FIXED, never tune:
CHECKPOINT_VERSION, the id formula `atom_+sha256(canonical)[:16]`
(`:164`), PDF parsing bounds. Golden: `golden/extractor.json`
(8 cases: quality-rule, chunk, atom-length). Evidence sources:
`extractor_check` (params, min 5, trust 0.8), `user_override`,
`benchmark`.

**dual-db** (tunable). Decision: ingest batching / search
truncation. Outcome: read-back / ingest check (complete vs
truncated, ok vs partial).

| Parameter | Value | Type | Range | Step | Tighten | Source |
|---|---|---|---|---|---|---|
| batch_size (0 = whole file) | 0 | int | 0–100000 | 100 | – | `dual-db/dual_db.py:551` |
| search_limit | 20 | int | 1–200 | 5 | – | `dual-db/dual_db.py:713` |

`batch_size` 0 is the code's `None` default (whole file as one
batch); min 1 when set (`dual_db.py:581`). REVIEW-only: timeouts
30.0 s / 30000 ms (`:235`, `:239`), WAL / synchronous=NORMAL
(`:237-238`), FTS5 unicode61 tokenizer + default BM25
(`:102-103`). FIXED: SCHEMA_VERSION `dualdb-1`, id formula `[:16]`
(`:179`), 64-hex source hash, gap-free seq, supersedes-must-exist,
INSERT OR IGNORE dedup, hash-chain envelope. Golden:
`golden/dual_db.json` (4 cases). Evidence sources: `db_health`
(params, min 5, trust 0.8), `user_override`, `benchmark`.

**graph-engine** (tunable). Decision: mentions edge added /
traversal reachability. Outcome: human/downstream judgement
(edge / reachability right or wrong).

| Parameter | Value | Type | Range | Step | Tighten | Source |
|---|---|---|---|---|---|---|
| rare_word_min_len | 8 | int | 4–20 | 1 | up | `graph-engine/graph_engine/linking.py:56` |
| max_holders_for_edge | 2 | int | 2–5 | 1 | down | `graph-engine/graph_engine/linking.py:117` |
| traverse_depth | 3 | int | 0–10 | 1 | down | `graph-engine/graph_engine/graph.py:111` |

At the v1 value 2, `max_holders_for_edge` IS the exactly-2-holders
rule (edge iff 2 ≤ holders ≤ max). FIXED: duplicate gate ≥ 2,
chain min 2 members, relations set, id regex/formulas,
supersedes manual-only (never auto-invent a supersession
heuristic). Golden: `golden/graph_engine.json` (5 cases). Evidence
sources: `graph_check` (params, min 5, trust 0.8),
`user_override`, `benchmark`.

**safe-run** (monitoring-only — NO safely auto-tunable
parameter). The guard is binary (any match → refuse); the detector
recommendation threshold is exactly 0 changed files and its
extension set + 15-pattern list are categorical/safety-critical.
Tracked: refusal rate + reason, stale-lock removals, stage
success/fail + duration (from `stage_run_history.jsonl`), detector
count series (added/changed/deleted/skipped/unchanged),
recommendation distribution, C-709 signature recurrence
(skipped > 0 while deleted = 0, or deleted spikes). Alert:
`c709_recurrence` (skipped-only run demanding a full stage 1, or
≥ 10 deletions), `stage_failed`, `refusal_rate_high`. Golden
(monitoring only): `golden/safe_run.json` (T9/T10 expectations +
C-709 case). Evidence sources: `safe_run_check` (gates, min 5,
trust 0.8), `audit_finding`.

**handoff-core** (monitoring-only — NO safely auto-tunable
parameter). The XOVEI profile weights are advisory placeholders
with NO recorded outcomes (`route()` is pure, writes nothing — a
weight change is unmeasurable); the approval TTL (default 900,
bounds 1..86400, `approvals.py:6-7`) is security posture and
expiry rejections are not logged. Tracked: XOVEI decision
distribution (ROUTE_PROPOSAL vs ABSTAIN), approval issuance vs
ApprovalRequired rejection counts, task lifecycle counts + dwell
times by status, health_report counts, chain validity, FK
violations, duplicate-source rate. Alerts: `chain_invalid`,
`fk_violation`, `duplicate_rate_high`. Golden (monitoring only):
`golden/handoff_core.json` (test_router_gate + chain-invalid
case). Evidence sources: `core_health` (gates, min 5, trust 0.8),
`ledger_pattern`.

### How to run each component's loop

```sh
python3 -m calibration.cli check --db state/continuity.db --component extractor
python3 -m calibration.cli calibrate --db state/continuity.db --component extractor
python3 -m calibration.cli report --db state/continuity.db --component extractor
python3 -m calibration.cli status --db state/continuity.db --component extractor
python3 -m calibration.cli components --db state/continuity.db   # cross-component view
python3 -m calibration.cli golden list --db state/continuity.db --component extractor
python3 -m calibration.cli golden add --db state/continuity.db --component extractor --file case.json
python3 -m calibration.cli rollback --db state/continuity.db --component extractor --dry-run
```

Omit `--component` (default `router`) for the router loop's exact
existing behaviour. Per-component heartbeats use job
`calibration-loop:<component>` (daily); the dead-man's switch is
per component (7 days). `kill` / `freeze` / `unkill` / `unfreeze`
also accept `--component` and affect only that component.

Component evidence is recorded with kind `<component>_check`
(e.g. `extractor_check`) and judged by a generic component judge
reading payload verdict/outcome labels (correct/wrong/pass/fail),
with the same disqualification rules as the router path (stale
> 90 days, provenance `router` excluded from calibration,
self-confirmation recorded as disqualified, never silently
dropped). A payload may instead carry `expected` +
`params_at_decision`, from which the verdict is computed with the
component's own `decide()` rule. `check --component <id>` judges
only that component's evidence; the router path is unchanged when
no filter is given.

### The template for future components

`components.py` carries `TEMPLATE_PROFILE` (copy it, fill every
field) and `register_component(profile)` (validates; raises on
duplicate/malformed, mirroring `registry.register_source`).
`FUTURE_COMPONENTS` records what Tri-Ladderal and ACLS profiles
will need once built — they are NOT built yet and are NOT
registered as active. Tri-Ladderal: pairing outcomes recorded as
evidence; the KNOWN shape register stays FIXED. ACLS: the
mechanism chosen + allow/deny outcomes logged; expect
monitoring-only (access control is security posture) with
tightening-only REVIEW proposals.

### Open gaps (carried, not fixed here)

- **Safe-run refusals are NOT currently logged** by the guard, so
  refusal counts in `safe_run_check` evidence are under-counted
  until the guard logs them. Recorded in the `safe_run_check`
  registry entry.
- **Handoff-core routing outcomes are NOT recorded**: `route()` is
  pure and writes nothing, and downstream task outcomes are not
  logged in the event ledger. Prerequisite for any future
  handoff-core tuning: log each routing decision + downstream task
  outcome in the event ledger. Recorded in the `core_health`
  registry entry and the handoff-core profile.
- **No real component outcome data yet.** Every component is
  UNCALIBRATED (v1 params) until ≥ 30 checked outcomes per
  component accumulate. Golden cases are seeded from the
  components' existing tests, not from field failures yet.
