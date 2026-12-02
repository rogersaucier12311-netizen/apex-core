"""Evidence-source registry for the calibration loop.

Any data can be a source of improvement, not only the scorer's own
decisions. A source is registered here with:

* ``may_change`` — which parts of the router it is allowed to inform:
  ``weights``, ``thresholds``, ``bucket_keywords``, ``gates``, ``defaults``.
  The registry states what a source *may* inform; the calibrator's
  auto-apply gate decides what actually applies without a human (weights
  and thresholds only, and only under the rules in ``calibrator.py``).
  Bucket keywords, gates and defaults always go through a REVIEW
  proposal, however strong the evidence.
* ``trust_weight`` — how much one checked item from this source counts
  against one item from another source in weighted aggregates (0-1).
  1.0 is the reference (the scorer's own logged outcomes and the
  founder's corrections). Lower means the source is useful but noisier,
  more indirect, or drawn from a different distribution.
* ``min_sample`` — checked items from this source needed before its
  evidence can drive an automatic change on its own.
* ``disqualify_if`` — the condition under which an item from this source
  is excluded from calibration (recorded as disqualified, never silently
  dropped).

Sources are identified by a short stable id. ``register_source()`` lets
a new source be added at runtime; built-ins below are the eight the
loop ships with. Unknown sources are rejected by the store — evidence
must name a registered source.
"""

# What a source may inform. The calibrator enforces the auto-apply
# boundary separately (weights/thresholds only); the registry states the
# full permission surface. "params" is the per-component analogue of
# weights/thresholds: a component's own tunable parameters.
MAY_CHANGE = ("weights", "thresholds", "bucket_keywords", "gates",
              "defaults", "params")

EVIDENCE_SOURCES = {
    "routing_outcome": {
        "name": "Routing decisions + outcomes",
        "description": (
            "A decision emitted by xovei_scoring (candidate routing or "
            "bucket routing) plus the outcome that later arrived for it: "
            "the routed candidate succeeded or failed, a quarantined "
            "candidate turned out good or bad, an abstained candidate "
            "would have succeeded, a bucket assignment confirmed or "
            "corrected. This is the loop's primary evidence."
        ),
        "may_change": ["weights", "thresholds", "gates"],
        "trust_weight": 1.0,
        "min_sample": 30,
        "disqualify_if": (
            "Outcome recorded more than 90 days after the decision "
            "(stale: the world that produced the outcome is not the "
            "world the decision was made in), or two outcomes for the "
            "same decision contradict each other with no resolution."
        ),
    },
    "bucket_correction": {
        "name": "Bucket accuracy + human corrections",
        "description": (
            "A bucket assignment checked after the fact: confirmed by a "
            "human, confirmed by downstream success (the material was "
            "used from that bucket and worked), or corrected to a "
            "different bucket."
        ),
        "may_change": ["bucket_keywords", "thresholds", "weights"],
        "trust_weight": 1.0,
        "min_sample": 10,
        "disqualify_if": (
            "The correction comes from the router itself "
            "(self-confirmation: the scorer agreeing with its own "
            "assignment is not evidence). Only a human or a downstream "
            "success counts."
        ),
    },
    "extractor_check": {
        "name": "Extractor outputs + correctness (Step 1 data)",
        "description": (
            "Extractor runs and their measured correctness: atoms "
            "extracted, fraction passing validation, duplicate rate on "
            "re-run, PDF runs that yielded real content vs the stub. "
            "Speaks to intake defaults and extraction quality gates, "
            "not to routing weights."
        ),
        "may_change": ["gates", "defaults"],
        "trust_weight": 0.8,
        "min_sample": 5,
        "disqualify_if": (
            "The run has no run id / fixture id, or it is not "
            "reproducible (same input, different output with no code "
            "change recorded)."
        ),
    },
    "db_health": {
        "name": "Dual-database health + read-back (Step 2 data)",
        "description": (
            "Read-back and integrity results for the dual-database: "
            "integrity checks, row counts, read-back queries returning "
            "atoms, schema-migration results. Speaks to storage gates "
            "and defaults, not to routing weights."
        ),
        "may_change": ["gates", "defaults"],
        "trust_weight": 0.8,
        "min_sample": 5,
        "disqualify_if": (
            "The check ran against a database state whose provenance "
            "is unknown (not one of the known canonical states), or "
            "the check itself errored instead of returning a result."
        ),
    },
    "ledger_pattern": {
        "name": "Handoff Core event-ledger patterns",
        "description": (
            "Patterns read off the hash-linked event ledger: chain "
            "verification results, approval usage (granted / expired / "
            "consumed), replay rates, event-type frequencies. A healthy "
            "ledger is a precondition for trusting any of the other "
            "evidence; a failing chain disqualifies the batch it covers."
        ),
        "may_change": ["gates", "defaults"],
        "trust_weight": 0.7,
        "min_sample": 5,
        "disqualify_if": (
            "The ledger chain failed verification over the window the "
            "pattern covers (the data underneath is untrustworthy), or "
            "the pattern is computed over fewer than the minimum "
            "sample."
        ),
    },
    "audit_finding": {
        "name": "Audit findings (phone / Lenovo)",
        "description": (
            "Findings from the phone and Lenovo audit scripts: storage "
            "state, tool availability, database locations, Syncthing "
            "state, AGIOS target hunts. Speaks to gates and defaults "
            "(e.g. where the RSOS data actually is, which changes what "
            "the pipeline may assume)."
        ),
        "may_change": ["gates", "defaults"],
        "trust_weight": 0.7,
        "min_sample": 3,
        "disqualify_if": (
            "The audit is older than 180 days, or a newer audit "
            "supersedes it on the same subject."
        ),
    },
    "user_override": {
        "name": "User corrections / overrides",
        "description": (
            "A correction or override stated by Roger (the founder): a "
            "routing decision overturned, a bucket reassigned, a "
            "parameter changed by hand. Highest trust — the founder's "
            "word outranks logged data — but an override is still "
            "evidence, not an application: a parameter change it names "
            "goes through a REVIEW proposal so the ledger shows what "
            "changed, why, and who approved it."
        ),
        "may_change": ["weights", "thresholds", "bucket_keywords",
                       "gates", "defaults"],
        "trust_weight": 1.0,
        "min_sample": 1,
        "disqualify_if": (
            "The override does not name the decision or subject it "
            "corrects (an override with no target cannot be checked)."
        ),
    },
    "benchmark": {
        "name": "External benchmarks / reference data",
        "description": (
            "Labelled reference data from outside the system: a test "
            "set of atoms with known-correct buckets, a reference "
            "scoring task, published routing benchmarks. Useful for "
            "weights, thresholds and bucket keywords — but drawn from "
            "a different distribution than Roger's data, so it counts "
            "less than the system's own logged outcomes."
        ),
        "may_change": ["weights", "thresholds", "bucket_keywords"],
        "trust_weight": 0.6,
        "min_sample": 10,
        "disqualify_if": (
            "Provenance unknown, or its label definition differs from "
            "the scorer's (e.g. its 'correct bucket' means something "
            "else than the build map's buckets)."
        ),
    },
    "graph_check": {
        "name": "Graph-engine outputs + correctness",
        "description": (
            "Graph-engine runs and their measured correctness: "
            "mentions edges added or missed, traversal reachability "
            "judged against the expected neighbourhood. Speaks to the "
            "graph-engine component's parameters, never to routing "
            "weights."
        ),
        "may_change": ["params"],
        "trust_weight": 0.8,
        "min_sample": 5,
        "disqualify_if": (
            "The check names no atom set / run id, or the expected "
            "edge set is not reproducible (same atoms, different "
            "expected edges with no rule change recorded)."
        ),
    },
    "safe_run_check": {
        "name": "Safe-run guard + detector checks",
        "description": (
            "Guarded stage runs and source-change detector reports: "
            "refusals and their reasons, stale-lock removals, stage "
            "success/fail and duration, detector count series "
            "(added/changed/deleted/skipped/unchanged) and the "
            "recommendation. Monitoring-only: the guard and detector "
            "are safety-critical, so this source informs gates via "
            "REVIEW, never an auto-applied parameter change. Note the "
            "open gap: refusals are NOT currently logged by the "
            "guard, so refusal counts in this source are "
            "under-counted until the guard logs them."
        ),
        "may_change": ["gates"],
        "trust_weight": 0.8,
        "min_sample": 5,
        "disqualify_if": (
            "The run has no stage name / report id, or the detector "
            "report is missing its count fields."
        ),
    },
    "core_health": {
        "name": "Handoff Core health + routing distribution",
        "description": (
            "Handoff Core health: XOVEI decision distribution "
            "(ROUTE_PROPOSAL vs ABSTAIN), approval issuance vs "
            "ApprovalRequired rejections, task lifecycle counts and "
            "dwell times, health_report counts, chain validity, "
            "foreign-key violations, duplicate-source rate. "
            "Monitoring-only: the core's XOVEI weights are advisory "
            "placeholders with no recorded outcomes, so this source "
            "informs gates via REVIEW, never an auto-applied change. "
            "Note the open gap: routing decisions and their "
            "downstream task outcomes are NOT currently recorded in "
            "the event ledger, so decision distribution here is "
            "counted from health reports, not from a decision log."
        ),
        "may_change": ["gates"],
        "trust_weight": 0.8,
        "min_sample": 5,
        "disqualify_if": (
            "The health report names no database state, or the "
            "ledger chain failed verification over the window the "
            "report covers."
        ),
    },
}

# Sources whose checked verdicts (correct/wrong) inform the router
# weights and thresholds. Other sources inform gates/defaults/keywords
# through REVIEW proposals and appear in the research report, but their
# items do not count toward the 30-sample auto-update gate for weights.
WEIGHT_SOURCES = ("routing_outcome", "bucket_correction", "user_override",
                  "benchmark")


def get_source(source_id):
    """Return the registry entry for a source id, or None."""
    return EVIDENCE_SOURCES.get(source_id)


def register_source(source_id, entry):
    """Register a new evidence source at runtime.

    ``entry`` must carry the same keys as the built-ins. Raises
    ValueError on a duplicate id or a malformed entry. Registration
    itself is not ledgered here — the caller records it; built-ins are
    part of this module's versioned definition.
    """
    required = ("name", "description", "may_change", "trust_weight",
                "min_sample", "disqualify_if")
    if source_id in EVIDENCE_SOURCES:
        raise ValueError("source already registered: %r" % source_id)
    missing = [k for k in required if k not in entry]
    if missing:
        raise ValueError("source entry missing keys: %s" % ", ".join(missing))
    bad = [m for m in entry["may_change"] if m not in MAY_CHANGE]
    if bad:
        raise ValueError("unknown may_change values: %s" % ", ".join(bad))
    if not 0.0 < entry["trust_weight"] <= 1.0:
        raise ValueError("trust_weight must be in (0, 1]")
    EVIDENCE_SOURCES[source_id] = dict(entry)
    return EVIDENCE_SOURCES[source_id]


def list_sources():
    """Registered source ids, in definition order."""
    return list(EVIDENCE_SOURCES)
