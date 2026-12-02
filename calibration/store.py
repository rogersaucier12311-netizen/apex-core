"""Outcome + evidence store for the calibration loop.

The store lives in the SAME SQLite file as the Handoff Core event
ledger (default ``./state/continuity.db``), so calibration records and
ledger events share one database and one hash chain. The core schema is
created by ``handoff-core/agios/db.py`` ``initialize``; this module adds
its own tables on top and never touches the core tables except through
the core's own functions.

Tables (append-only; content columns are protected by BEFORE UPDATE /
BEFORE DELETE triggers — see ``_TRIGGERS``. Bookkeeping columns that
may change are: ``ledger_event_id`` / ``ledger_event_hash`` everywhere;
``status`` / ``verdict`` / ``verdict_reason`` / ``checked_at_ms`` on
evidence rows; ``status`` / ``calibration_id`` on review proposals):

* ``decisions`` — one row per routing decision as emitted by the
  scorer (candidate routing via ``route()`` or bucket routing via
  ``route_atom()``). Stores the full decision record JSON plus the
  fields calibration needs: factors, score, decision, ranking,
  propensity (default 1.0 — the scorer is a deterministic argmax; see
  ``counterfactual.py`` for why that matters), ``policy_version``,
  ``all_candidate_scores_json`` (every candidate's score under the
  logging policy), ``candidates_json`` (every candidate's factors, so
  a new policy can be replayed), ``exploration`` (1 when the action
  was chosen by the exploration slice), ``stage`` (live/shadow/canary)
  and ``release_id`` (which release manifest decided this).
* ``outcomes`` — one row per outcome recorded for a decision.
  ``outcome`` is one of OUTCOME_VALUES (now including the terminal
  labels from the research report G1: hard_error, budget_exhausted,
  gave_up, looped, wrong). ``detail_json`` carries the specifics
  (e.g. the confirmed bucket, which candidate actually succeeded).
  ``idempotency_key`` (UNIQUE) so a retried outcome write replays
  instead of double-recording. ``provenance`` is human / checker /
  system / router — router-provenance outcomes are recorded and
  judged but EXCLUDED from weight calibration (D5: never train on
  the router's own self-assessment). ``label_contract_version`` pins
  which versioned outcome definition the label was collected under
  (D6). ``supersedes_outcome_id`` links a correction outcome to the
  row it corrects; the old row stays.
* ``evidence`` — generic evidence from any registered source
  (``registry.py``). ``status`` is new / checked / disqualified;
  ``verdict`` is correct / wrong / pass / fail / unknown once checked.
  ``trust_weight`` is copied from the registry at record time so a
  later registry change does not rewrite history.
* ``calibrations`` — one row per calibration event (auto, review, or
  rollback): before/after weights and thresholds, sample sizes, error
  before/after (full checked set and holdout), the evidence checkpoint,
  reasons, the approval id that authorised it (review/rollback rows
  carry the human approval; auto rows carry None and must satisfy the
  auto-apply rules instead), the calibration it reverts (rollback
  rows only), the release it created, the shadow evaluation, the
  sentinel result, the Platt held-out result, the pre-registered
  rollback criteria, and the cumulative drift after the update.
* ``review_proposals`` — REVIEW proposals in the Handoff Core approval
  shape: action_type, scope, exact parameters, plan_hash (computed
  with the core's ``plan_digest`` so ``require_approval`` can verify
  it). The approval itself lives in the core ``approvals`` table; this
  row records what was proposed and whether it was applied.
* ``releases`` — the versioned release manifest (D3): one row per
  release, with the manifest JSON (weights, thresholds, formula
  version, sentinel version, calibration params), its sha256, stage,
  parent release, and the approving approval id.
* ``sentinel_runs`` — one row per golden-set evaluation: weights hash,
  thresholds, cases, pass/fail counts, failures.
* ``label_contracts`` — versioned outcome definitions (D6).
* ``heartbeats`` — one row per scheduled job (G3): expected interval,
  grace, last start/success, last row count, last error. The checker
  that reads this must run independently of the job it watches.
* ``dead_letter`` — malformed evidence/outcomes that failed validation
  (E5): raw payload + error, never silently dropped.
* ``monitoring`` — one row per day per bucket (B3, monitor in layers):
  decision counts, mean score, fractions above the route threshold and
  quarantined, outcomes arrived, accuracy so far, max PSI.
* ``calibration_state`` — singleton: the live weights (balanced
  profile), thresholds, the evidence checkpoint (max evidence rowid
  processed), the last calibration id, the formula version, the
  cumulative drift and its budget, kill/freeze flags, the last
  heartbeat, the sentinel file hash + version, the schema version and
  the label-contract version, the live release id.

Every content row carries a ``record_hash`` — SHA-256 of the canonical
JSON of its content fields, computed once at insert and never changed.
``verify_store`` recomputes the hashes and reports mismatches (E4:
frozen canonical-JSON hashing; the canonical form is
``util.canonical_json`` — sort_keys, compact separators — and must
never change without a schema-version bump).

Weights: only the ``balanced`` profile is calibrated from evidence.
``conservative`` and ``aggressive`` are derived from balanced by fixed
offsets (see ``calibrator.PROFILE_DELTAS``) so every profile keeps its
positive weights summing to 1.00. The state stores balanced; full
profiles are computed on read and recorded in full on every
calibration row.
"""

import json
import sqlite3

from . import ledger as ledger_mod
from .registry import get_source
from .util import canonical_json, new_id, now_ms, sha256_bytes

# XOVEI Router Score v1.0 balanced profile (xovei-router/xovei_scoring.py
# PROFILES["balanced"]). Hardcoded here so this module does not import
# the scorer at runtime; tests/test_calibration.py asserts the two agree.
INITIAL_BALANCED_WEIGHTS = {
    "capability_match": 0.35,
    "performance": 0.25,
    "health": 0.15,
    "availability": 0.15,
    "track_record": 0.10,
    "risk": -0.20,
}
INITIAL_THRESHOLDS = {"route": 0.65, "review": 0.45}
FORMULA_VERSION = "xovei-router-score/1.0"
CALIBRATION_VERSION = "calibration-loop/1.1"
SCHEMA_VERSION = "2"
LABEL_CONTRACT_VERSION = "1.0"
LABEL_CONTRACT_DEFINITION = (
    "v1.0 build-map buckets: a bucket assignment is correct when the "
    "confirmed bucket equals the predicted bucket; a candidate routing "
    "is correct when the routed candidate succeeded, wrong when it "
    "failed, and an abstained candidate that would have succeeded is a "
    "missed opportunity (wrong). Terminal labels: hard_error, "
    "budget_exhausted, gave_up, looped, wrong — all failure-equivalent."
)

OUTCOME_VALUES = (
    "success", "failure", "partial", "correct", "incorrect",
    "confirmed", "refuted", "quarantined_bad", "quarantined_good",
    "no_outcome",
    # Terminal labels (research report G1): a run must end in a labelled
    # terminal outcome, never just "no exception". All five are
    # failure-equivalent for the checker.
    "hard_error", "budget_exhausted", "gave_up", "looped", "wrong",
)

PROVENANCE_VALUES = ("human", "checker", "system", "router")

CALIBRATION_DDL = """
CREATE TABLE IF NOT EXISTS decisions(
  decision_id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  subject_id TEXT NOT NULL,
  formula_version TEXT NOT NULL,
  profile TEXT NOT NULL,
  decision TEXT NOT NULL,
  score REAL,
  candidate_or_bucket TEXT,
  factors_json TEXT NOT NULL,
  contributions_json TEXT,
  reasons_json TEXT,
  defaults_json TEXT,
  ranking_json TEXT,
  gates_json TEXT,
  propensity REAL NOT NULL DEFAULT 1.0,
  authorization TEXT,
  raw_json TEXT NOT NULL,
  policy_version TEXT NOT NULL DEFAULT 'xovei-router-score/1.0',
  all_candidate_scores_json TEXT,
  candidates_json TEXT,
  exploration INTEGER NOT NULL DEFAULT 0,
  stage TEXT NOT NULL DEFAULT 'live',
  release_id TEXT,
  record_hash TEXT,
  ledger_event_id TEXT,
  ledger_event_hash TEXT,
  created_at_ms INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS outcomes(
  outcome_id TEXT PRIMARY KEY,
  decision_id TEXT NOT NULL,
  outcome TEXT NOT NULL,
  detail_json TEXT NOT NULL,
  source TEXT NOT NULL,
  actor_id TEXT NOT NULL,
  idempotency_key TEXT,
  provenance TEXT NOT NULL DEFAULT 'human',
  label_contract_version TEXT NOT NULL DEFAULT '1.0',
  supersedes_outcome_id TEXT,
  record_hash TEXT,
  ledger_event_id TEXT,
  ledger_event_hash TEXT,
  created_at_ms INTEGER NOT NULL,
  FOREIGN KEY(decision_id) REFERENCES decisions(decision_id));
CREATE TABLE IF NOT EXISTS evidence(
  evidence_id TEXT PRIMARY KEY,
  source_id TEXT NOT NULL,
  subject_type TEXT NOT NULL,
  subject_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  trust_weight REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'new',
  verdict TEXT,
  verdict_reason TEXT,
  checked_at_ms INTEGER,
  provenance TEXT NOT NULL DEFAULT 'human',
  record_hash TEXT,
  ledger_event_id TEXT,
  ledger_event_hash TEXT,
  created_at_ms INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS calibrations(
  calibration_id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  created_at_ms INTEGER NOT NULL,
  weights_before_json TEXT NOT NULL,
  weights_after_json TEXT NOT NULL,
  thresholds_before_json TEXT NOT NULL,
  thresholds_after_json TEXT NOT NULL,
  sample_size INTEGER NOT NULL,
  routing_sample_size INTEGER NOT NULL,
  error_before REAL,
  error_after REAL,
  holdout_error_before REAL,
  holdout_error_after REAL,
  evidence_seq_max INTEGER NOT NULL,
  reasons_json TEXT NOT NULL,
  approval_id TEXT,
  reverts_calibration_id TEXT,
  release_id TEXT,
  stage TEXT NOT NULL DEFAULT 'live',
  canary_buckets_json TEXT,
  rollback_criteria_json TEXT,
  shadow_json TEXT,
  sentinel_json TEXT,
  platt_json TEXT,
  cumulative_drift REAL,
  movement REAL,
  record_hash TEXT,
  ledger_event_id TEXT,
  ledger_event_hash TEXT);
CREATE TABLE IF NOT EXISTS review_proposals(
  proposal_id TEXT PRIMARY KEY,
  created_at_ms INTEGER NOT NULL,
  action_type TEXT NOT NULL,
  scope TEXT NOT NULL,
  parameters_json TEXT NOT NULL,
  plan_hash TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open',
  calibration_id TEXT,
  evidence_seq_max INTEGER NOT NULL DEFAULT 0,
  record_hash TEXT,
  ledger_event_id TEXT,
  ledger_event_hash TEXT);
CREATE TABLE IF NOT EXISTS releases(
  release_id TEXT PRIMARY KEY,
  version TEXT NOT NULL,
  created_at_ms INTEGER NOT NULL,
  manifest_json TEXT NOT NULL,
  manifest_sha256 TEXT NOT NULL,
  stage TEXT NOT NULL,
  approval_id TEXT,
  parent_release_id TEXT,
  record_hash TEXT,
  ledger_event_id TEXT,
  ledger_event_hash TEXT);
CREATE TABLE IF NOT EXISTS sentinel_runs(
  run_id TEXT PRIMARY KEY,
  created_at_ms INTEGER NOT NULL,
  weights_hash TEXT NOT NULL,
  thresholds_json TEXT NOT NULL,
  cases_n INTEGER NOT NULL,
  passed INTEGER NOT NULL,
  failed INTEGER NOT NULL,
  failures_json TEXT NOT NULL,
  golden_version TEXT NOT NULL,
  golden_sha256 TEXT NOT NULL,
  record_hash TEXT,
  ledger_event_id TEXT,
  ledger_event_hash TEXT);
CREATE TABLE IF NOT EXISTS label_contracts(
  version TEXT PRIMARY KEY,
  definition TEXT NOT NULL,
  valid_from_ms INTEGER NOT NULL,
  source TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS heartbeats(
  job TEXT PRIMARY KEY,
  expected_interval_s INTEGER NOT NULL,
  grace_s INTEGER NOT NULL,
  last_start_ms INTEGER,
  last_success_ms INTEGER,
  last_row_count INTEGER,
  last_error TEXT);
CREATE TABLE IF NOT EXISTS dead_letter(
  id TEXT PRIMARY KEY,
  received_at_ms INTEGER NOT NULL,
  source_id TEXT,
  raw_json TEXT NOT NULL,
  error TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open');
CREATE TABLE IF NOT EXISTS monitoring(
  date TEXT NOT NULL,
  bucket TEXT NOT NULL,
  n_decisions INTEGER NOT NULL,
  mean_score REAL,
  frac_above_route REAL,
  frac_quarantined REAL,
  n_outcomes INTEGER NOT NULL,
  accuracy_so_far REAL,
  psi_max REAL,
  PRIMARY KEY(date, bucket));
CREATE TABLE IF NOT EXISTS calibration_state(
  key TEXT PRIMARY KEY,
  value_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS component_state(
  component_id TEXT PRIMARY KEY,
  value_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS component_calibrations(
  calibration_id TEXT PRIMARY KEY,
  component_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  created_at_ms INTEGER NOT NULL,
  params_before_json TEXT NOT NULL,
  params_after_json TEXT NOT NULL,
  sample_size INTEGER NOT NULL,
  error_before REAL,
  error_after REAL,
  holdout_error_before REAL,
  holdout_error_after REAL,
  evidence_seq_max INTEGER NOT NULL,
  reasons_json TEXT NOT NULL,
  approval_id TEXT,
  reverts_calibration_id TEXT,
  release_id TEXT,
  rollback_criteria_json TEXT,
  shadow_json TEXT,
  sentinel_json TEXT,
  cumulative_drift REAL,
  movement REAL,
  record_hash TEXT,
  ledger_event_id TEXT,
  ledger_event_hash TEXT);
CREATE TABLE IF NOT EXISTS component_releases(
  release_id TEXT PRIMARY KEY,
  component_id TEXT NOT NULL,
  created_at_ms INTEGER NOT NULL,
  manifest_json TEXT NOT NULL,
  manifest_sha256 TEXT NOT NULL,
  stage TEXT NOT NULL,
  approval_id TEXT,
  parent_release_id TEXT,
  record_hash TEXT,
  ledger_event_id TEXT,
  ledger_event_hash TEXT);
CREATE TABLE IF NOT EXISTS component_sentinel_runs(
  run_id TEXT PRIMARY KEY,
  component_id TEXT NOT NULL,
  created_at_ms INTEGER NOT NULL,
  params_hash TEXT NOT NULL,
  cases_n INTEGER NOT NULL,
  passed INTEGER NOT NULL,
  failed INTEGER NOT NULL,
  failures_json TEXT NOT NULL,
  golden_version TEXT NOT NULL,
  golden_sha256 TEXT NOT NULL,
  record_hash TEXT,
  ledger_event_id TEXT,
  ledger_event_hash TEXT);
CREATE INDEX IF NOT EXISTS idx_outcomes_decision ON outcomes(decision_id);
CREATE INDEX IF NOT EXISTS idx_outcomes_idem ON outcomes(idempotency_key)
  WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_evidence_source ON evidence(source_id, status);
CREATE INDEX IF NOT EXISTS idx_evidence_created ON evidence(created_at_ms);
CREATE INDEX IF NOT EXISTS idx_decisions_created ON decisions(created_at_ms);
"""

# Columns a later schema version adds to a table created by v1.
# _migrate() adds any that are missing (ALTER TABLE ADD COLUMN).
_MIGRATION_COLUMNS = {
    "decisions": [
        ("policy_version", "TEXT NOT NULL DEFAULT 'xovei-router-score/1.0'"),
        ("all_candidate_scores_json", "TEXT"),
        ("candidates_json", "TEXT"),
        ("exploration", "INTEGER NOT NULL DEFAULT 0"),
        ("stage", "TEXT NOT NULL DEFAULT 'live'"),
        ("release_id", "TEXT"),
        ("record_hash", "TEXT"),
    ],
    "outcomes": [
        ("idempotency_key", "TEXT"),
        ("provenance", "TEXT NOT NULL DEFAULT 'human'"),
        ("label_contract_version", "TEXT NOT NULL DEFAULT '1.0'"),
        ("supersedes_outcome_id", "TEXT"),
        ("record_hash", "TEXT"),
    ],
    "evidence": [
        ("provenance", "TEXT NOT NULL DEFAULT 'human'"),
        ("record_hash", "TEXT"),
    ],
    "calibrations": [
        ("release_id", "TEXT"),
        ("stage", "TEXT NOT NULL DEFAULT 'live'"),
        ("canary_buckets_json", "TEXT"),
        ("rollback_criteria_json", "TEXT"),
        ("shadow_json", "TEXT"),
        ("sentinel_json", "TEXT"),
        ("platt_json", "TEXT"),
        ("cumulative_drift", "REAL"),
        ("movement", "REAL"),
        ("record_hash", "TEXT"),
    ],
    "review_proposals": [
        ("evidence_seq_max", "INTEGER NOT NULL DEFAULT 0"),
        ("record_hash", "TEXT"),
    ],
    "sentinel_runs": [
        ("record_hash", "TEXT"),
    ],
}

# Append-only enforcement (E2). For each table: the content columns
# whose UPDATE is refused, and the bookkeeping columns that may change.
# A trigger on UPDATE OF <content columns> aborts the write; an UPDATE
# that touches only bookkeeping columns never fires it.
_APPEND_ONLY = {
    "decisions": {
        "content": [
            "decision_id", "kind", "subject_id", "formula_version",
            "profile", "decision", "score", "candidate_or_bucket",
            "factors_json", "contributions_json", "reasons_json",
            "defaults_json", "ranking_json", "gates_json", "propensity",
            "authorization", "raw_json", "policy_version",
            "all_candidate_scores_json", "candidates_json",
            "exploration", "stage", "release_id", "record_hash",
            "created_at_ms",
        ],
    },
    "outcomes": {
        "content": [
            "outcome_id", "decision_id", "outcome", "detail_json",
            "source", "actor_id", "idempotency_key", "provenance",
            "label_contract_version", "supersedes_outcome_id",
            "record_hash", "created_at_ms",
        ],
    },
    "evidence": {
        "content": [
            "evidence_id", "source_id", "subject_type", "subject_id",
            "kind", "payload_json", "trust_weight", "provenance",
            "record_hash", "created_at_ms",
        ],
    },
    "calibrations": {
        "content": [
            "calibration_id", "kind", "created_at_ms",
            "weights_before_json", "weights_after_json",
            "thresholds_before_json", "thresholds_after_json",
            "sample_size", "routing_sample_size", "error_before",
            "error_after", "holdout_error_before", "holdout_error_after",
            "evidence_seq_max", "reasons_json", "approval_id",
            "reverts_calibration_id", "release_id", "stage",
            "canary_buckets_json", "rollback_criteria_json",
            "shadow_json", "sentinel_json", "platt_json",
            "cumulative_drift", "movement", "record_hash",
        ],
    },
    "review_proposals": {
        "content": [
            "proposal_id", "created_at_ms", "action_type", "scope",
            "parameters_json", "plan_hash", "evidence_seq_max",
        ],
    },
    "releases": {
        "content": [
            "release_id", "version", "created_at_ms", "manifest_json",
            "manifest_sha256", "stage", "approval_id",
            "parent_release_id",
        ],
    },
    "sentinel_runs": {
        "content": [
            "run_id", "created_at_ms", "weights_hash",
            "thresholds_json", "cases_n", "passed", "failed",
            "failures_json", "golden_version", "golden_sha256",
        ],
    },
    "component_calibrations": {
        "content": [
            "calibration_id", "component_id", "kind", "created_at_ms",
            "params_before_json", "params_after_json", "sample_size",
            "error_before", "error_after", "holdout_error_before",
            "holdout_error_after", "evidence_seq_max", "reasons_json",
            "approval_id", "reverts_calibration_id", "release_id",
            "rollback_criteria_json", "shadow_json", "sentinel_json",
            "cumulative_drift", "movement", "record_hash",
        ],
    },
    "component_releases": {
        "content": [
            "release_id", "component_id", "created_at_ms",
            "manifest_json", "manifest_sha256", "stage",
            "approval_id", "parent_release_id",
        ],
    },
    "component_sentinel_runs": {
        "content": [
            "run_id", "component_id", "created_at_ms", "params_hash",
            "cases_n", "passed", "failed", "failures_json",
            "golden_version", "golden_sha256",
        ],
    },
}

# Content fields hashed into record_hash, per table. The hash pins the
# record's content at insert time; lifecycle fields (ledger ids,
# evidence status/verdict, proposal status) are excluded so a
# legitimate lifecycle update does not break the hash.
_HASH_CONTENT = {
    "decisions": [
        "decision_id", "kind", "subject_id", "formula_version",
        "profile", "decision", "score", "candidate_or_bucket",
        "factors_json", "contributions_json", "reasons_json",
        "defaults_json", "ranking_json", "gates_json", "propensity",
        "authorization", "raw_json", "policy_version",
        "all_candidate_scores_json", "candidates_json", "exploration",
        "stage", "release_id", "created_at_ms",
    ],
    "outcomes": [
        "outcome_id", "decision_id", "outcome", "detail_json", "source",
        "actor_id", "idempotency_key", "provenance",
        "label_contract_version", "supersedes_outcome_id",
        "created_at_ms",
    ],
    "evidence": [
        "evidence_id", "source_id", "subject_type", "subject_id",
        "kind", "payload_json", "trust_weight", "provenance",
        "created_at_ms",
    ],
    "calibrations": [
        "calibration_id", "kind", "created_at_ms",
        "weights_before_json", "weights_after_json",
        "thresholds_before_json", "thresholds_after_json",
        "sample_size", "routing_sample_size", "error_before",
        "error_after", "holdout_error_before", "holdout_error_after",
        "evidence_seq_max", "reasons_json", "approval_id",
        "reverts_calibration_id", "release_id", "stage",
        "canary_buckets_json", "rollback_criteria_json", "shadow_json",
        "sentinel_json", "platt_json", "cumulative_drift", "movement",
    ],
    "review_proposals": [
        "proposal_id", "created_at_ms", "action_type", "scope",
        "parameters_json", "plan_hash", "evidence_seq_max",
    ],
    "releases": [
        "release_id", "version", "created_at_ms", "manifest_json",
        "manifest_sha256", "stage", "approval_id",
        "parent_release_id",
    ],
    "sentinel_runs": [
        "run_id", "created_at_ms", "weights_hash", "thresholds_json",
        "cases_n", "passed", "failed", "failures_json",
        "golden_version", "golden_sha256",
    ],
    "component_calibrations": [
        "calibration_id", "component_id", "kind", "created_at_ms",
        "params_before_json", "params_after_json", "sample_size",
        "error_before", "error_after", "holdout_error_before",
        "holdout_error_after", "evidence_seq_max", "reasons_json",
        "approval_id", "reverts_calibration_id", "release_id",
        "rollback_criteria_json", "shadow_json", "sentinel_json",
        "cumulative_drift", "movement",
    ],
    "component_releases": [
        "release_id", "component_id", "created_at_ms",
        "manifest_json", "manifest_sha256", "stage", "approval_id",
        "parent_release_id",
    ],
    "component_sentinel_runs": [
        "run_id", "component_id", "created_at_ms", "params_hash",
        "cases_n", "passed", "failed", "failures_json",
        "golden_version", "golden_sha256",
    ],
}


def compute_record_hash(table, row):
    """SHA-256 of the canonical JSON of a row's content fields."""
    content = {field: row.get(field) for field in _HASH_CONTENT[table]}
    return sha256_bytes(canonical_json(content).encode())


def connect(db_path):
    """Open the shared database (core schema + calibration schema)."""
    import sys
    from pathlib import Path
    core_dir = Path(__file__).resolve().parent.parent / "handoff-core"
    if str(core_dir) not in sys.path:
        sys.path.insert(0, str(core_dir))
    from agios.db import connect as core_connect, initialize as core_init
    core_init(db_path)
    conn = core_connect(db_path)
    conn.executescript(CALIBRATION_DDL)
    _migrate(conn)
    conn.commit()
    return conn


def _migrate(conn):
    """Add columns added by schema v2 and (re)create append-only triggers.

    Runs on every connect; idempotent. The core's own schema is never
    migrated here — only the calibration tables.
    """
    for table, columns in _MIGRATION_COLUMNS.items():
        existing = {r[1] for r in conn.execute(
            "PRAGMA table_info(%s)" % table).fetchall()}
        for name, definition in columns:
            if name not in existing:
                conn.execute(
                    "ALTER TABLE %s ADD COLUMN %s %s"
                    % (table, name, definition))
    for table, spec in _APPEND_ONLY.items():
        conn.execute("DROP TRIGGER IF EXISTS trg_%s_no_update" % table)
        conn.execute("DROP TRIGGER IF EXISTS trg_%s_no_delete" % table)
        columns = ", ".join(spec["content"])
        conn.execute(
            "CREATE TRIGGER trg_%s_no_update BEFORE UPDATE OF %s "
            "ON %s BEGIN SELECT RAISE(ABORT, 'append-only: %s is "
            "immutable'); END" % (table, columns, table, table))
        conn.execute(
            "CREATE TRIGGER trg_%s_no_delete BEFORE DELETE ON %s "
            "BEGIN SELECT RAISE(ABORT, 'append-only: %s is immutable'); "
            "END" % (table, table, table))


def _default_state():
    return {
        "balanced_weights": dict(INITIAL_BALANCED_WEIGHTS),
        "thresholds": dict(INITIAL_THRESHOLDS),
        "last_evidence_seq": 0,
        "last_calibration_id": None,
        "formula_version": FORMULA_VERSION,
        "calibration_version": CALIBRATION_VERSION,
        "schema_version": SCHEMA_VERSION,
        "label_contract_version": LABEL_CONTRACT_VERSION,
        "release_id": "weights/1",
        "cumulative_drift": 0.0,
        "drift_budget": 0.50,
        "killed": False,
        "kill_reason": None,
        "frozen": False,
        "freeze_reason": None,
        "last_heartbeat_ms": None,
        "deadman_days": 7,
        "sentinel_hash": None,
        "sentinel_version": None,
    }


def initialize(db_path):
    """Create the schema and seed the calibration state if absent."""
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT value_json FROM calibration_state WHERE key='state'"
        ).fetchone()
        if row is None:
            state = _default_state()
            conn.execute(
                "INSERT INTO calibration_state VALUES('state', ?)",
                (canonical_json(state),))
        else:
            # Merge new keys into an existing state (schema v1 -> v2).
            state = json.loads(row["value_json"])
            changed = False
            for key, value in _default_state().items():
                if key not in state:
                    state[key] = value
                    changed = True
            if changed:
                _set_state(conn, state)
        # Seed the label contract and the v1.0 baseline release.
        existing = conn.execute(
            "SELECT version FROM label_contracts WHERE version=?",
            (LABEL_CONTRACT_VERSION,)).fetchone()
        if existing is None:
            conn.execute(
                "INSERT INTO label_contracts VALUES(?,?,?,?)",
                (LABEL_CONTRACT_VERSION, LABEL_CONTRACT_DEFINITION,
                 now_ms(), "calibration-loop"))
        existing = conn.execute(
            "SELECT release_id FROM releases WHERE release_id=?",
            ("weights/1",)).fetchone()
        if existing is None:
            manifest = {
                "weights": dict(INITIAL_BALANCED_WEIGHTS),
                "thresholds": dict(INITIAL_THRESHOLDS),
                "formula_version": FORMULA_VERSION,
                "calibration_version": CALIBRATION_VERSION,
                "sentinel_version": None,
                "stage": "live",
            }
            manifest_json = canonical_json(manifest)
            content = {
                "release_id": "weights/1",
                "version": "weights/1",
                "created_at_ms": now_ms(),
                "manifest_json": manifest_json,
                "manifest_sha256": sha256_bytes(manifest_json.encode()),
                "stage": "live",
                "approval_id": None,
                "parent_release_id": None,
            }
            content["record_hash"] = compute_record_hash(
                "releases", content)
            conn.execute(
                "INSERT INTO releases VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                ("weights/1", "weights/1", content["created_at_ms"],
                 manifest_json, content["manifest_sha256"], "live",
                 None, None, content["record_hash"], None, None))
        # Seed one component_state row per profile in
        # components.COMPONENTS (per-component calibration state:
        # params, per-component evidence checkpoint, drift budget,
        # kill/freeze, release, golden pin). Existing rows are left
        # alone; new keys are merged in like the global state above.
        from .components import COMPONENTS as _COMPONENTS
        from pathlib import Path as _Path
        for _cid, _profile in _COMPONENTS.items():
            _row = conn.execute(
                "SELECT value_json FROM component_state "
                "WHERE component_id=?", (_cid,)).fetchone()
            _params = {p["name"]: p["value"]
                       for p in _profile["parameters"]}
            _golden_sha = None
            _golden_version = None
            if _profile.get("golden_file"):
                _gpath = (_Path(__file__).resolve().parent
                          / _profile["golden_file"])
                if _gpath.exists():
                    _raw = _gpath.read_bytes()
                    _golden_sha = sha256_bytes(_raw)
                    try:
                        _golden_version = json.loads(
                            _raw.decode("utf-8")).get("version")
                    except ValueError:
                        _golden_version = None
            _default = {
                "params": dict(_params),
                "baseline_params": dict(_params),
                "last_evidence_seq": 0,
                "last_calibration_id": None,
                "cumulative_drift": 0.0,
                "drift_budget": 0.50,
                "killed": False,
                "kill_reason": None,
                "frozen": False,
                "freeze_reason": None,
                "release_id": "%s/v1" % _cid,
                "golden_sha256": _golden_sha,
                "golden_version": _golden_version,
                "last_heartbeat_ms": None,
                "deadman_days": 7,
            }
            if _row is None:
                conn.execute(
                    "INSERT INTO component_state VALUES(?, ?)",
                    (_cid, canonical_json(_default)))
            else:
                _state = json.loads(_row["value_json"])
                _changed = False
                for _key, _value in _default.items():
                    if _key not in _state:
                        _state[_key] = _value
                        _changed = True
                if _changed:
                    conn.execute(
                        "INSERT OR REPLACE INTO component_state "
                        "VALUES(?, ?)",
                        (_cid, canonical_json(_state)))
        conn.commit()
    finally:
        conn.close()


def update_state(db_path, **kwargs):
    """Merge keys into the singleton calibration state. Returns it."""
    conn = connect(db_path)
    try:
        state = _read_state(conn)
        state.update(kwargs)
        _set_state(conn, state)
        conn.commit()
        return state
    finally:
        conn.close()


def get_state(db_path):
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT value_json FROM calibration_state WHERE key='state'"
        ).fetchone()
        if row is None:
            raise RuntimeError("calibration state missing — run initialize()")
        return json.loads(row["value_json"])
    finally:
        conn.close()


def _read_state(conn):
    """State dict from an open connection; defaults when unseeded."""
    row = conn.execute(
        "SELECT value_json FROM calibration_state WHERE key='state'"
    ).fetchone()
    if row is None:
        return _default_state()
    return json.loads(row["value_json"])


def _set_state(conn, state):
    conn.execute(
        "INSERT OR REPLACE INTO calibration_state VALUES('state', ?)",
        (canonical_json(state),))


def get_component_state(db_path, component_id):
    """The per-component state dict (params, checkpoint, drift,
    kill/freeze, release, golden pin). Raises when unseeded."""
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT value_json FROM component_state "
            "WHERE component_id=?", (component_id,)).fetchone()
        if row is None:
            raise RuntimeError(
                "component state missing for %r — run initialize()"
                % component_id)
        return json.loads(row["value_json"])
    finally:
        conn.close()


def update_component_state(db_path, component_id, **kwargs):
    """Merge keys into one component's state. Returns it."""
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT value_json FROM component_state "
            "WHERE component_id=?", (component_id,)).fetchone()
        if row is None:
            raise RuntimeError(
                "component state missing for %r — run initialize()"
                % component_id)
        state = json.loads(row["value_json"])
        state.update(kwargs)
        conn.execute(
            "INSERT OR REPLACE INTO component_state VALUES(?, ?)",
            (component_id, canonical_json(state)))
        conn.commit()
        return state
    finally:
        conn.close()


def list_component_states(db_path):
    """All per-component states, as {component_id: state}."""
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT component_id, value_json FROM component_state"
            ).fetchall()
        return {r["component_id"]: json.loads(r["value_json"])
                for r in rows}
    finally:
        conn.close()


def record_component_calibration(db_path, content, link_ledger=True):
    """Insert one component_calibrations row (already a dict with
    the content fields; record_hash is computed here). Returns the
    stored row. Mirrors the calibrations insert pattern."""
    content = dict(content)
    content["record_hash"] = compute_record_hash(
        "component_calibrations", content)
    conn = connect(db_path)
    try:
        columns = ", ".join(content.keys())
        placeholders = ", ".join("?" * len(content))
        conn.execute(
            "INSERT INTO component_calibrations(%s) VALUES(%s)"
            % (columns, placeholders), tuple(content.values()))
        conn.commit()
        if link_ledger:
            _link(conn, db_path, "component_calibrations",
                  content["calibration_id"],
                  "calibration.component_applied",
                  {"calibration_id": content["calibration_id"],
                   "component_id": content["component_id"],
                   "kind": content["kind"],
                   "release_id": content.get("release_id")},
                  link_ledger)
        row = conn.execute(
            "SELECT * FROM component_calibrations "
            "WHERE calibration_id=?",
            (content["calibration_id"],)).fetchone()
        return dict(row)
    finally:
        conn.close()


def list_component_calibrations(db_path, component_id=None, limit=50):
    conn = connect(db_path)
    try:
        if component_id:
            rows = conn.execute(
                "SELECT * FROM component_calibrations "
                "WHERE component_id=? ORDER BY created_at_ms DESC "
                "LIMIT ?", (component_id, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM component_calibrations "
                "ORDER BY created_at_ms DESC LIMIT ?",
                (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def add_component_release(db_path, component_id, version, manifest,
                          stage, approval_id=None,
                          parent_release_id=None, link_ledger=True):
    """Add one component_releases row. ``version`` is the full
    release id ("<component>/v<N>"). Returns the row."""
    conn = connect(db_path)
    try:
        created = now_ms()
        manifest_json = canonical_json(manifest)
        content = {
            "release_id": version,
            "component_id": component_id,
            "created_at_ms": created,
            "manifest_json": manifest_json,
            "manifest_sha256": sha256_bytes(manifest_json.encode()),
            "stage": stage,
            "approval_id": approval_id,
            "parent_release_id": parent_release_id,
        }
        content["record_hash"] = compute_record_hash(
            "component_releases", content)
        conn.execute(
            "INSERT INTO component_releases VALUES(?,?,?,?,?,?,?,?,"
            "?,?,?)",
            (version, component_id, created, manifest_json,
             content["manifest_sha256"], stage, approval_id,
             parent_release_id, content["record_hash"], None, None))
        conn.commit()
        _link(conn, db_path, "component_releases", version,
              "calibration.component_release_created",
              {"release_id": version, "component_id": component_id,
               "stage": stage,
               "manifest_sha256": content["manifest_sha256"]},
              link_ledger)
        row = conn.execute(
            "SELECT * FROM component_releases WHERE release_id=?",
            (version,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def list_component_releases(db_path, component_id=None, limit=50):
    conn = connect(db_path)
    try:
        if component_id:
            rows = conn.execute(
                "SELECT * FROM component_releases WHERE component_id=?"
                " ORDER BY created_at_ms DESC LIMIT ?",
                (component_id, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM component_releases ORDER BY "
                "created_at_ms DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def record_component_sentinel_run(db_path, component_id, result,
                                  link_ledger=True):
    """Store one per-component golden evaluation. ``result`` is the
    golden_evaluate dict plus params_hash / golden_version /
    golden_sha256. Returns the row."""
    conn = connect(db_path)
    try:
        run_id = new_id("csen")
        created = now_ms()
        content = {
            "run_id": run_id,
            "component_id": component_id,
            "created_at_ms": created,
            "params_hash": result["params_hash"],
            "cases_n": result["cases_n"],
            "passed": result["passed"],
            "failed": result["failed"],
            "failures_json": canonical_json(result["failures"]),
            "golden_version": result["golden_version"],
            "golden_sha256": result["golden_sha256"],
        }
        content["record_hash"] = compute_record_hash(
            "component_sentinel_runs", content)
        conn.execute(
            "INSERT INTO component_sentinel_runs VALUES(?,?,?,?,?,"
            "?,?,?,?,?,?,?,?)",
            (run_id, component_id, created, content["params_hash"],
             content["cases_n"], content["passed"],
             content["failed"], content["failures_json"],
             content["golden_version"], content["golden_sha256"],
             content["record_hash"], None, None))
        conn.commit()
        _link(conn, db_path, "component_sentinel_runs", run_id,
              "calibration.component_sentinel_run",
              {"run_id": run_id, "component_id": component_id,
               "passed": content["passed"],
               "failed": content["failed"],
               "cases_n": content["cases_n"]},
              link_ledger)
        row = conn.execute(
            "SELECT * FROM component_sentinel_runs WHERE run_id=?",
            (run_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def list_component_sentinel_runs(db_path, component_id=None, limit=20):
    conn = connect(db_path)
    try:
        if component_id:
            rows = conn.execute(
                "SELECT * FROM component_sentinel_runs "
                "WHERE component_id=? ORDER BY created_at_ms DESC "
                "LIMIT ?", (component_id, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM component_sentinel_runs ORDER BY "
                "created_at_ms DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _link(conn, db_path, table, record_id, event_type, payload,
          link_ledger):
    """Append the ledger event for a record; return (event_id, hash)."""
    if not link_ledger:
        return None, None
    result = ledger_mod.append_linked_event(
        db_path, table, record_id, event_type, payload)
    conn.execute(
        "UPDATE %s SET ledger_event_id=?, ledger_event_hash=? "
        "WHERE %s=?" % (table, _id_column(table),),
        (result["event_id"], result.get("event_hash"), record_id))
    conn.commit()
    return result["event_id"], result.get("event_hash")


def _id_column(table):
    return {
        "decisions": "decision_id",
        "outcomes": "outcome_id",
        "evidence": "evidence_id",
        "calibrations": "calibration_id",
        "review_proposals": "proposal_id",
        "releases": "release_id",
        "sentinel_runs": "run_id",
        "component_calibrations": "calibration_id",
        "component_releases": "release_id",
        "component_sentinel_runs": "run_id",
    }[table]


def record_decision(db_path, decision_record, kind, subject_id,
                    propensity=1.0, link_ledger=True, policy_version=None,
                    all_candidate_scores=None, candidates=None,
                    exploration=False, stage="live", release_id=None):
    """Record one scorer decision. Idempotent on decision_id.

    ``decision_record`` is the dict returned by ``xovei_scoring.score``,
    ``route`` or ``route_atom``. ``kind`` is 'candidate' or 'bucket'.
    ``candidates`` is the full scored list (each entry with candidate,
    factors, score) — recorded so a new policy can be replayed
    (counterfactual evaluation needs every candidate's factors, not
    just the winner's). ``exploration`` marks an action chosen by the
    exploration slice; ``stage`` is live / shadow / canary.
    Returns the stored row as a dict. A second call with the same
    decision_id returns the existing row and appends no second ledger
    event.
    """
    if kind not in ("candidate", "bucket"):
        raise ValueError("kind must be 'candidate' or 'bucket': %r" % kind)
    if decision_record.get("authorization") is not None:
        raise ValueError(
            "refusing to record a decision that carries an authorization "
            "— scores never grant permission")
    if stage not in ("live", "shadow", "canary"):
        raise ValueError("stage must be live, shadow or canary: %r" % stage)
    decision_id = decision_record.get("decision_id") or new_id("dec")
    conn = connect(db_path)
    try:
        existing = conn.execute(
            "SELECT * FROM decisions WHERE decision_id=?",
            (decision_id,)).fetchone()
        if existing is not None:
            return dict(existing)
        state = _read_state(conn)
        factors = decision_record.get("factors") or {}
        created = now_ms()
        content = {
            "decision_id": decision_id,
            "kind": kind,
            "subject_id": subject_id,
            "formula_version": decision_record.get(
                "formula", FORMULA_VERSION),
            "profile": decision_record.get("profile", "balanced"),
            "decision": decision_record.get("decision"),
            "score": decision_record.get("score"),
            "candidate_or_bucket": decision_record.get("candidate")
                or decision_record.get("bucket"),
            "factors_json": canonical_json(factors),
            "contributions_json": canonical_json(
                decision_record.get("contributions") or {}),
            "reasons_json": canonical_json(
                decision_record.get("reasons") or []),
            "defaults_json": canonical_json(
                decision_record.get("defaults_applied") or []),
            "ranking_json": canonical_json(
                decision_record.get("ranking") or []),
            "gates_json": canonical_json(
                decision_record.get("gates") or {}),
            "propensity": float(propensity),
            "authorization": None,
            "raw_json": canonical_json(decision_record),
            "policy_version": policy_version or FORMULA_VERSION,
            "all_candidate_scores_json": canonical_json(
                all_candidate_scores) if all_candidate_scores is not None
                else None,
            "candidates_json": canonical_json(candidates)
                if candidates is not None else None,
            "exploration": 1 if exploration else 0,
            "stage": stage,
            "release_id": release_id or state.get("release_id"),
            "created_at_ms": created,
        }
        content["record_hash"] = compute_record_hash("decisions", content)
        columns = ", ".join(content.keys())
        placeholders = ", ".join("?" * len(content))
        conn.execute(
            "INSERT INTO decisions(%s) VALUES(%s)"
            % (columns, placeholders),
            tuple(content.values()))
        conn.commit()
        event_id, event_hash = _link(
            conn, db_path, "decisions", decision_id,
            "calibration.decision_recorded",
            {"decision_id": decision_id, "kind": kind,
             "decision": decision_record.get("decision"),
             "score": decision_record.get("score"),
             "subject_id": subject_id, "stage": stage,
             "exploration": bool(exploration)},
            link_ledger)
        row = conn.execute(
            "SELECT * FROM decisions WHERE decision_id=?",
            (decision_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def record_outcome(db_path, decision_id, outcome, detail=None,
                   source="routing_outcome", actor_id="system",
                   link_ledger=True, idempotency_key=None,
                   provenance="human", supersedes_outcome_id=None):
    """Record an outcome for a decision. Returns the outcome row.

    ``outcome`` must be one of OUTCOME_VALUES. ``detail`` is a dict —
    for bucket outcomes it should carry ``confirmed_bucket``; for
    candidate outcomes it may carry which candidate actually succeeded.
    ``source`` must be a registered evidence source. ``provenance``
    is human / checker / system / router; router-provenance outcomes
    are recorded and judged but excluded from weight calibration (the
    router must not train on its own self-assessment). With an
    ``idempotency_key`` a retried write returns the existing row
    instead of recording a duplicate.
    """
    if outcome not in OUTCOME_VALUES:
        raise ValueError("unknown outcome: %r" % outcome)
    if get_source(source) is None:
        raise ValueError("unknown evidence source: %r" % source)
    if provenance not in PROVENANCE_VALUES:
        raise ValueError("unknown provenance: %r" % provenance)
    detail = detail or {}
    conn = connect(db_path)
    try:
        if idempotency_key is not None:
            existing = conn.execute(
                "SELECT * FROM outcomes WHERE idempotency_key=?",
                (idempotency_key,)).fetchone()
            if existing is not None:
                return dict(existing)
        found = conn.execute(
            "SELECT decision_id FROM decisions WHERE decision_id=?",
            (decision_id,)).fetchone()
        if found is None:
            raise ValueError("no such decision: %r" % decision_id)
        state = _read_state(conn)
        outcome_id = new_id("out")
        created = now_ms()
        content = {
            "outcome_id": outcome_id,
            "decision_id": decision_id,
            "outcome": outcome,
            "detail_json": canonical_json(detail),
            "source": source,
            "actor_id": actor_id,
            "idempotency_key": idempotency_key,
            "provenance": provenance,
            "label_contract_version": state.get(
                "label_contract_version", LABEL_CONTRACT_VERSION),
            "supersedes_outcome_id": supersedes_outcome_id,
            "created_at_ms": created,
        }
        content["record_hash"] = compute_record_hash("outcomes", content)
        columns = ", ".join(content.keys())
        placeholders = ", ".join("?" * len(content))
        conn.execute(
            "INSERT INTO outcomes(%s) VALUES(%s)"
            % (columns, placeholders),
            tuple(content.values()))
        conn.commit()
        _link(conn, db_path, "outcomes", outcome_id,
              "calibration.outcome_recorded",
              {"outcome_id": outcome_id, "decision_id": decision_id,
               "outcome": outcome, "source": source,
               "provenance": provenance},
              link_ledger)
        row = conn.execute(
            "SELECT * FROM outcomes WHERE outcome_id=?",
            (outcome_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def record_evidence(db_path, source_id, subject_type, subject_id, kind,
                    payload, actor_id="system", link_ledger=True,
                    provenance="human"):
    """Record one evidence item from any registered source.

    ``kind`` is free text naming what the evidence is (e.g.
    'extractor_run', 'db_readback', 'audit_finding',
    'bucket_correction', 'benchmark_run'). ``payload`` is a JSON-able
    dict; its shape is per-source (see ``checker.py`` for what each
    source's payload must carry). Returns the evidence row. Unknown
    sources are rejected.
    """
    source = get_source(source_id)
    if source is None:
        raise ValueError("unknown evidence source: %r" % source_id)
    if provenance not in PROVENANCE_VALUES:
        raise ValueError("unknown provenance: %r" % provenance)
    evidence_id = new_id("evd")
    conn = connect(db_path)
    try:
        created = now_ms()
        content = {
            "evidence_id": evidence_id,
            "source_id": source_id,
            "subject_type": subject_type,
            "subject_id": subject_id,
            "kind": kind,
            "payload_json": canonical_json(payload),
            "trust_weight": float(source["trust_weight"]),
            "provenance": provenance,
            "created_at_ms": created,
        }
        content["record_hash"] = compute_record_hash("evidence", content)
        conn.execute(
            "INSERT INTO evidence(evidence_id, source_id, subject_type,"
            " subject_id, kind, payload_json, trust_weight, status,"
            " verdict, verdict_reason, checked_at_ms, provenance,"
            " record_hash, ledger_event_id, ledger_event_hash,"
            " created_at_ms) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (evidence_id, source_id, subject_type, subject_id, kind,
             canonical_json(payload), float(source["trust_weight"]),
             "new", None, None, None, provenance,
             content["record_hash"], None, None, created))
        conn.commit()
        _link(conn, db_path, "evidence", evidence_id,
              "calibration.evidence_recorded",
              {"evidence_id": evidence_id, "source_id": source_id,
               "kind": kind, "subject_id": subject_id},
              link_ledger)
        row = conn.execute(
            "SELECT * FROM evidence WHERE evidence_id=?",
            (evidence_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def record_heartbeat(db_path, job, expected_interval_s, grace_s,
                     row_count=None, error=None, success=True):
    """Record a heartbeat for a scheduled job (G3).

    Called by the CLI after a successful ``check`` / ``calibrate``
    run (and at run start, with success=False semantics via error).
    Also updates the state's last_heartbeat_ms on success — the
    dead-man's switch in the calibrator reads it.
    """
    conn = connect(db_path)
    try:
        now = now_ms()
        conn.execute(
            "INSERT INTO heartbeats VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(job) DO UPDATE SET "
            "expected_interval_s=excluded.expected_interval_s, "
            "grace_s=excluded.grace_s, "
            "last_start_ms=excluded.last_start_ms, "
            "last_success_ms=excluded.last_success_ms, "
            "last_row_count=excluded.last_row_count, "
            "last_error=excluded.last_error",
            (job, expected_interval_s, grace_s, now,
             now if success else None, row_count, error))
        if success:
            state = _read_state(conn)
            state["last_heartbeat_ms"] = now
            _set_state(conn, state)
        conn.commit()
    finally:
        conn.close()


def heartbeat_status(db_path):
    """Heartbeat rows with overdue computation. Returns a list of dicts."""
    conn = connect(db_path)
    try:
        rows = conn.execute("SELECT * FROM heartbeats").fetchall()
        now = now_ms()
        out = []
        for row in rows:
            row = dict(row)
            last = row["last_success_ms"]
            if last is None:
                overdue = True
                age_s = None
            else:
                age_s = (now - last) / 1000.0
                overdue = age_s > (row["expected_interval_s"]
                                   + row["grace_s"])
            row["age_s"] = age_s
            row["overdue"] = overdue
            out.append(row)
        return out
    finally:
        conn.close()


def dead_letter_add(db_path, source_id, raw, error):
    """Quarantine a malformed evidence/outcome payload (E5).

    Never silently dropped: the raw payload and the failure are kept
    for a human to inspect and re-ingest.
    """
    conn = connect(db_path)
    try:
        row_id = new_id("dlq")
        conn.execute(
            "INSERT INTO dead_letter VALUES(?,?,?,?,?,?)",
            (row_id, now_ms(), source_id, canonical_json(raw),
             str(error), "open"))
        conn.commit()
        return row_id
    finally:
        conn.close()


def list_dead_letter(db_path, status=None, limit=50):
    conn = connect(db_path)
    try:
        if status:
            rows = conn.execute(
                "SELECT * FROM dead_letter WHERE status=? "
                "ORDER BY received_at_ms DESC LIMIT ?",
                (status, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM dead_letter ORDER BY received_at_ms DESC "
                "LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def add_release(db_path, version, manifest, stage, approval_id=None,
                parent_release_id=None, link_ledger=True):
    """Add a versioned release-manifest row (D3). Returns the row."""
    conn = connect(db_path)
    try:
        state = _read_state(conn)
        release_id = version
        created = now_ms()
        manifest_json = canonical_json(manifest)
        content = {
            "release_id": release_id,
            "version": version,
            "created_at_ms": created,
            "manifest_json": manifest_json,
            "manifest_sha256": sha256_bytes(manifest_json.encode()),
            "stage": stage,
            "approval_id": approval_id,
            "parent_release_id": parent_release_id
                or state.get("release_id"),
        }
        content["record_hash"] = compute_record_hash("releases", content)
        conn.execute(
            "INSERT INTO releases VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (release_id, version, created, manifest_json,
             content["manifest_sha256"], stage, approval_id,
             content["parent_release_id"], content["record_hash"],
             None, None))
        conn.commit()
        _link(conn, db_path, "releases", release_id,
              "calibration.release_created",
              {"release_id": release_id, "version": version,
               "stage": stage,
               "manifest_sha256": content["manifest_sha256"]},
              link_ledger)
        row = conn.execute(
            "SELECT * FROM releases WHERE release_id=?",
            (release_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def list_releases(db_path, limit=50):
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM releases ORDER BY created_at_ms DESC LIMIT ?",
            (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def record_sentinel_run(db_path, result, link_ledger=True):
    """Store one golden-set evaluation result. Returns the row."""
    conn = connect(db_path)
    try:
        run_id = new_id("sen")
        created = now_ms()
        content = {
            "run_id": run_id,
            "created_at_ms": created,
            "weights_hash": result["weights_hash"],
            "thresholds_json": canonical_json(result["thresholds"]),
            "cases_n": result["cases_n"],
            "passed": result["passed"],
            "failed": result["failed"],
            "failures_json": canonical_json(result["failures"]),
            "golden_version": result["golden_version"],
            "golden_sha256": result["golden_sha256"],
        }
        content["record_hash"] = compute_record_hash(
            "sentinel_runs", content)
        conn.execute(
            "INSERT INTO sentinel_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, created, content["weights_hash"],
             content["thresholds_json"], content["cases_n"],
             content["passed"], content["failed"],
             content["failures_json"], content["golden_version"],
             content["golden_sha256"], content["record_hash"],
             None, None))
        conn.commit()
        _link(conn, db_path, "sentinel_runs", run_id,
              "calibration.sentinel_run",
              {"run_id": run_id, "passed": content["passed"],
               "failed": content["failed"],
               "cases_n": content["cases_n"]},
              link_ledger)
        row = conn.execute(
            "SELECT * FROM sentinel_runs WHERE run_id=?",
            (run_id,)).fetchone()
        return dict(row)
    finally:
        conn.close()


def list_sentinel_runs(db_path, limit=20):
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM sentinel_runs ORDER BY created_at_ms DESC "
            "LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def record_monitoring(db_path, date, bucket, stats):
    """Upsert one monitoring row (one day, one bucket)."""
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT INTO monitoring VALUES(?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(date, bucket) DO UPDATE SET "
            "n_decisions=excluded.n_decisions, "
            "mean_score=excluded.mean_score, "
            "frac_above_route=excluded.frac_above_route, "
            "frac_quarantined=excluded.frac_quarantined, "
            "n_outcomes=excluded.n_outcomes, "
            "accuracy_so_far=excluded.accuracy_so_far, "
            "psi_max=excluded.psi_max",
            (date, bucket, stats["n_decisions"], stats.get("mean_score"),
             stats.get("frac_above_route"), stats.get("frac_quarantined"),
             stats["n_outcomes"], stats.get("accuracy_so_far"),
             stats.get("psi_max")))
        conn.commit()
    finally:
        conn.close()


def list_monitoring(db_path, limit=200):
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM monitoring ORDER BY date DESC, bucket LIMIT ?",
            (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def verify_store(db_path):
    """Recompute every record_hash and run PRAGMA quick_check.

    Returns {"hashes_ok", "mismatches": [table, id, ...],
    "quick_check": "ok" | <error text>}. A mismatch means a content
    column was changed after insert (the triggers should prevent that;
    a mismatch therefore also means the triggers were bypassed, e.g.
    by direct file editing — investigate, do not recalibrate).
    """
    conn = connect(db_path)
    try:
        mismatches = []
        for table in _HASH_CONTENT:
            id_col = _id_column(table) if table in (
                "decisions", "outcomes", "evidence", "calibrations",
                "review_proposals", "releases", "sentinel_runs",
                "component_calibrations", "component_releases",
                "component_sentinel_runs") else None
            if id_col is None:
                continue
            rows = conn.execute(
                "SELECT * FROM %s" % table).fetchall()
            for row in rows:
                row = dict(row)
                stored = row.get("record_hash")
                if stored is None:
                    mismatches.append((table, row[id_col], "missing hash"))
                    continue
                recomputed = compute_record_hash(table, row)
                if recomputed != stored:
                    mismatches.append(
                        (table, row[id_col], "hash mismatch"))
        quick = conn.execute("PRAGMA quick_check").fetchone()[0]
        return {"hashes_ok": not mismatches, "mismatches": mismatches,
                "quick_check": quick}
    finally:
        conn.close()


def backup(db_path, dest_path):
    """Online backup with the sqlite3 backup API (G6) — never cp a live DB.

    Copies the live database (main + WAL) consistently, runs
    quick_check on the copy, and returns the copy's size and check
    result. The caller records the head hash in the ledger.
    """
    import os
    src = sqlite3.connect(str(db_path))
    try:
        dest = sqlite3.connect(str(dest_path))
        try:
            src.backup(dest)
            quick = dest.execute("PRAGMA quick_check").fetchone()[0]
        finally:
            dest.close()
    finally:
        src.close()
    return {"dest": str(dest_path),
            "bytes": os.path.getsize(dest_path),
            "quick_check": quick}


def list_decisions(db_path, kind=None, limit=100):
    conn = connect(db_path)
    try:
        if kind:
            rows = conn.execute(
                "SELECT * FROM decisions WHERE kind=? "
                "ORDER BY created_at_ms DESC LIMIT ?",
                (kind, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM decisions ORDER BY created_at_ms DESC "
                "LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_outcomes(db_path, decision_id=None, limit=100):
    conn = connect(db_path)
    try:
        if decision_id:
            rows = conn.execute(
                "SELECT * FROM outcomes WHERE decision_id=? "
                "ORDER BY created_at_ms DESC LIMIT ?",
                (decision_id, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM outcomes ORDER BY created_at_ms DESC "
                "LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_evidence(db_path, source_id=None, status=None, limit=100):
    conn = connect(db_path)
    try:
        query = "SELECT * FROM evidence"
        args = []
        clauses = []
        if source_id:
            clauses.append("source_id=?")
            args.append(source_id)
        if status:
            clauses.append("status=?")
            args.append(status)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at_ms DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in conn.execute(query, args).fetchall()]
    finally:
        conn.close()


def list_calibrations(db_path, limit=50):
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM calibrations ORDER BY created_at_ms DESC "
            "LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_proposals(db_path, status=None, limit=50):
    conn = connect(db_path)
    try:
        if status:
            rows = conn.execute(
                "SELECT * FROM review_proposals WHERE status=? "
                "ORDER BY created_at_ms DESC LIMIT ?",
                (status, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM review_proposals "
                "ORDER BY created_at_ms DESC LIMIT ?",
                (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
