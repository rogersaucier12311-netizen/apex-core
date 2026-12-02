"""Per-component profiles for the calibration loop.

Roger directed (2026-12-01 23:36 EST) that the continuous-update
system applies to EVERY aspect of the build individually — not just
the router. This module is the registry of those aspects.

Each component profile is a dict::

    {
      "id": "extractor",                 # stable id; also the scope suffix
      "name": "Extractor",
      "description": "...",
      "kind": "tunable" | "monitoring-only",
      "parameters": [                     # [] for monitoring-only / router
        {"name": ..., "label": ..., "value": ..., "type": "int"|"float",
         "min": ..., "max": ..., "step": ...,   # max |move| per update
         "tighten": "up"|"down"|None,   # direction that tightens safety
         "notes": ..., "source": "extractor/extractor.py: MAX_CHUNK_CHARS"},
      ],
      "decision": "...",   # what the component decides
      "outcome": "...",    # what counts as its outcome
      "metrics": [...],    # metric names the loop tracks for it
      "sources": {source_id: {"may_change": [...], "min_sample": int,
                              "trust_weight": float}},
      "golden_file": "golden/extractor.json" | None,
      "min_new_checked": 30,
    }

Parameter sources (file:line) were verified against the real code
2026-12-02; see the calibration README's per-component section for
the full lists. REVIEW-only and FIXED items are recorded in the
profile ``notes`` / module docstrings of the component, not as
tunable parameters here — the calibrator never moves them.

Evaluators (pure functions, no I/O):
* ``decide(component_id, params, row)`` — the component's behaviour
  under ``params`` on one checked row, in the component's own
  output vocabulary ("flagged"/"clean", "complete"/"truncated",
  "edge"/"no_edge", ...). A row's payload carries ``features`` (the
  input), ``row_kind`` (which sub-rule applies) and ``expected``
  (the ground-truth output for that input). Returns None when the
  row carries no usable features/expected pair.
* ``error_under(component_id, params, rows)`` — fraction of usable
  rows where ``decide`` disagrees with ``expected``. Returns None
  when there are no usable rows (never invent data).
* ``golden_evaluate(component_id, params, cases)`` — the same
  comparison over a golden file's cases; returns
  {"cases_n", "passed", "failed", "safety_failed", "failures",
  "gate_passed"} with the router's gate rule (0 safety-critical
  regressions; non-safety within max(1, 10%)).
* ``monitoring_alerts(component_id, payloads)`` — for
  monitoring-only components: which stated alert conditions fire
  over a list of checked payloads. Returns a list of
  {"alert", "n", "detail"}.

Monitoring-only components (safe-run, handoff-core) have NO safely
auto-tunable parameter: safe-run's guard is binary and its detector
threshold is safety-critical; handoff-core's XOVEI weights are
advisory placeholders with no recorded outcomes and its approval TTL
is security posture. They are watched, never auto-tuned.

Stdlib only. This module imports nothing from the store, the
checker or the calibrator, so it can be imported anywhere.
"""

import copy

MIN_NEW_CHECKED = 30

# ---------------------------------------------------------------------------
# Parameter helpers
# ---------------------------------------------------------------------------

def _param(name, label, value, ptype, minimum, maximum, step,
           tighten, notes, source):
    return {
        "name": name, "label": label, "value": value, "type": ptype,
        "min": minimum, "max": maximum, "step": step,
        "tighten": tighten, "notes": notes, "source": source,
    }


def _default_params(profile):
    """{name: value} for a profile's tunable parameters."""
    return {p["name"]: p["value"] for p in profile["parameters"]}


# ---------------------------------------------------------------------------
# Evaluators: decide / error_under / golden_evaluate
# ---------------------------------------------------------------------------

def _decide_extractor(params, features, row_kind):
    """Extractor behaviour under ``params``.

    Row kinds (payload ``features``):
    * "quality" — the assess_quality gate (extractor/extractor.py
      assess_quality). Features: fffd_frac, control_frac,
      boilerplate_frac, n_lines, single_token (bool), n_tokens,
      alpha_frac, atom_chars. Returns "flagged" when any quality
      threshold is breached, else "clean".
    * "chunk" — chunking (split_into_chunks). Features: text_len,
      needed_window (chars back to a word boundary at the cut).
      Returns "clean" when the text fits in one chunk, or the split
      lands on a word boundary inside the window; else "split".
    * "atom_length" — the MIN_ATOM_CHARS gate (see extract_file).
      Features: atom_chars. Returns "kept" / "dropped".
    """
    if row_kind == "quality":
        fffd = features.get("fffd_frac", 0.0)
        ctrl = features.get("control_frac", 0.0)
        boil = features.get("boilerplate_frac", 0.0)
        n_lines = features.get("n_lines", 0)
        if fffd > params["enc_garbage_threshold"]:
            return "flagged"
        if ctrl > params["control_chars_threshold"]:
            return "flagged"
        if features.get("atom_chars", 0) > params["max_atom_chars"]:
            return "flagged"
        if n_lines >= 4 and boil > params["boilerplate_threshold"]:
            return "flagged"
        if (features.get("single_token")
                and features.get("n_tokens", 0)
                >= params["single_token_min"]):
            return "flagged"
        if features.get("alpha_frac", 1.0) < params["alpha_min_fraction"]:
            return "flagged"
        return "clean"
    if row_kind == "chunk":
        text_len = features.get("text_len", 0)
        if text_len <= params["max_chunk_chars"]:
            return "clean"
        needed = features.get("needed_window", 0)
        if needed <= params["word_boundary_window"]:
            return "clean"
        return "split"
    if row_kind == "atom_length":
        if features.get("atom_chars", 0) >= params["min_atom_chars"]:
            return "kept"
        return "dropped"
    return None


def _decide_dual_db(params, features, row_kind):
    """Dual-database behaviour under ``params``.

    Row kinds:
    * "search" — FTS5 search (dual_db.py:713). Features:
      hits_available. Returns "complete" when search_limit covers
      every available hit, else "truncated".
    * "ingest" — ingest_file batching (dual_db.py:551). Features:
      atoms (atoms in the file), requires_atomic (the file must land
      as one cross-DB transaction). batch_size 0 means the whole
      file as one batch (the code's None default). Returns "ok" when
      the ingest is atomic for the file, else "partial".
    """
    if row_kind == "search":
        if params["search_limit"] >= features.get("hits_available", 0):
            return "complete"
        return "truncated"
    if row_kind == "ingest":
        batch = params["batch_size"]
        atoms = features.get("atoms", 0)
        if not features.get("requires_atomic"):
            return "ok"
        if batch == 0 or batch >= atoms:
            return "ok"
        return "partial"
    return None


def _decide_graph(params, features, row_kind):
    """Graph-engine behaviour under ``params``.

    Row kinds:
    * "mentions" — link_mentions rare-word rule
      (linking.py:56, :117). Features: word_len, holders (atoms
      sharing the word). Returns "edge" when the word is long enough
      and the holder count is in [2, max_holders], else "no_edge".
      At the v1 default max_holders=2 this is exactly the
      exactly-2-holders rule.
    * "traverse" — Graph.traverse (graph.py:111). Features:
      depth_needed. Returns "reachable" when depth_needed is within
      traverse_depth, else "unreachable".
    """
    if row_kind == "mentions":
        word_len = features.get("word_len", 0)
        holders = features.get("holders", 0)
        if (word_len >= params["rare_word_min_len"]
                and 2 <= holders <= params["max_holders_for_edge"]):
            return "edge"
        return "no_edge"
    if row_kind == "traverse":
        if features.get("depth_needed", 0) <= params["traverse_depth"]:
            return "reachable"
        return "unreachable"
    return None


_DECIDERS = {
    "extractor": _decide_extractor,
    "dual-db": _decide_dual_db,
    "graph-engine": _decide_graph,
}


def decide(component_id, params, row):
    """The component's output under ``params`` on one checked row.

    ``row`` is a dataset row dict with a ``payload`` carrying
    ``features``, ``row_kind`` and ``expected``. Returns the output
    label, or None when the row is unusable (no decider, no
    features, no expected, unknown row kind).
    """
    decider = _DECIDERS.get(component_id)
    if decider is None:
        return None
    payload = row.get("payload") or {}
    features = payload.get("features")
    expected = payload.get("expected")
    if features is None or expected is None:
        return None
    return decider(params, features, payload.get("row_kind", "quality"))


def error_under(component_id, params, rows):
    """Error rate of ``params`` on checked rows.

    A row is wrong when ``decide`` disagrees with the row's
    ``expected`` ground truth. Returns
    {"error", "n", "n_usable"} with error None when no row is
    usable — never invent data.
    """
    n = 0
    wrong = 0
    for row in rows:
        payload = row.get("payload") or {}
        if payload.get("expected") is None:
            continue
        got = decide(component_id, params, row)
        if got is None:
            continue
        n += 1
        if got != payload["expected"]:
            wrong += 1
    return {"error": (wrong / n) if n else None, "n": n,
            "n_usable": n}


def golden_evaluate(component_id, params, cases):
    """Evaluate a golden set under ``params``.

    Cases are {"case_id", "kind", "input", "expected", "safety"}.
    For tunable components ``input`` is {"features", "row_kind"}
    and the comparison is decide-vs-expected. For monitoring-only
    components ``kind`` is "monitor" and ``input`` is a payload;
    the comparison is alerts-vs-expected ("no_alert" or
    "alert:<name>"). Returns the router's gate shape.
    """
    failures = []
    safety_failed = 0
    non_safety_n = 0
    profile = COMPONENTS.get(component_id)
    for case in cases:
        if case.get("kind") == "monitor":
            alerts = monitoring_alerts(
                component_id, [case.get("input") or {}])
            names = [a["alert"] for a in alerts]
            expected = case.get("expected")
            if expected == "no_alert":
                ok = not names
            else:
                ok = expected in ("alert:%s" % n for n in names)
            got = ",".join(sorted(names)) if names else "no_alert"
        else:
            row = {"payload": {
                "features": (case.get("input") or {}).get("features"),
                "row_kind": (case.get("input") or {}).get("row_kind"),
                "expected": case.get("expected")}}
            got = decide(component_id, params, row)
            ok = got == case.get("expected")
            if got is None:
                ok = False
        if not case.get("safety"):
            non_safety_n += 1
        if not ok:
            failure = {"case_id": case["case_id"],
                       "kind": case.get("kind"),
                       "expected": case.get("expected"),
                       "got": got,
                       "safety_critical": bool(case.get("safety"))}
            failures.append(failure)
            if case.get("safety"):
                safety_failed += 1
    allowed = max(1, int(non_safety_n * 0.10))
    non_safety_failed = len(failures) - safety_failed
    return {"cases_n": len(cases),
            "passed": len(cases) - len(failures),
            "failed": len(failures),
            "safety_failed": safety_failed,
            "failures": failures,
            "gate_passed": safety_failed == 0
                           and non_safety_failed <= allowed,
            "non_safety_allowed": allowed}


# ---------------------------------------------------------------------------
# Monitoring-only alerts
# ---------------------------------------------------------------------------

def monitoring_alerts(component_id, payloads):
    """Which stated alert conditions fire over checked payloads.

    * safe-run — "c709_recurrence": a run whose only differences
      are skipped files still demands a FULL stage 1 (the C-709
      misclassification: skipped reported as needing re-extract), or
      a deleted spike (>= 10 deletions in one run). "stage_failed":
      a guarded stage run failed. "refusal_rate_high": over half
      of >= 5 runs refused.
    * handoff-core — "chain_invalid": an event-ledger chain check
      failed. "fk_violation": any foreign-key violation.
      "duplicate_rate_high": duplicate-source rate above 0.05.
    Returns [{"alert", "n", "detail"}]. Never empty-payloads: an
    empty list fires nothing.
    """
    alerts = []
    if component_id == "safe-run":
        c709 = [p for p in payloads
                if (p.get("skipped_count", 0) > 0
                    and p.get("deleted_count", 0) == 0
                    and p.get("recommendation")
                    == "FULL_STAGE_1_REQUIRED")
                or p.get("deleted_count", 0) >= 10]
        if c709:
            alerts.append({"alert": "c709_recurrence", "n": len(c709),
                           "detail": "skipped-only run demanded a "
                           "full stage 1, or a deleted spike"})
        failed = [p for p in payloads
                  if p.get("stage_status") == "fail"]
        if failed:
            alerts.append({"alert": "stage_failed", "n": len(failed),
                           "detail": "guarded stage run failed"})
        runs = [p for p in payloads if p.get("runs") is not None]
        if runs:
            refusals = sum(p.get("refusals", 0) for p in runs)
            total = sum(p.get("runs", 0) for p in runs)
            if total >= 5 and refusals / total > 0.5:
                alerts.append({"alert": "refusal_rate_high",
                               "n": refusals,
                               "detail": "%d refusals in %d runs"
                               % (refusals, total)})
    elif component_id == "handoff-core":
        bad_chain = [p for p in payloads
                     if p.get("chain_valid") is False]
        if bad_chain:
            alerts.append({"alert": "chain_invalid", "n": len(bad_chain),
                           "detail": "event-ledger chain failed "
                           "verification"})
        fk = [p for p in payloads if p.get("fk_violations", 0) > 0]
        if fk:
            alerts.append({"alert": "fk_violation", "n": len(fk),
                           "detail": "foreign-key violations recorded"})
        dup = [p for p in payloads
               if p.get("duplicate_source_rate") is not None
               and p["duplicate_source_rate"] > 0.05]
        if dup:
            alerts.append({"alert": "duplicate_rate_high", "n": len(dup),
                           "detail": "duplicate-source rate above 0.05"})
    return alerts


def monitoring_metrics(component_id, rows):
    """Aggregate metrics for a monitoring-only component.

    ``rows`` are checked dataset rows (each with a ``payload``).
    Returns a dict keyed by the profile's metric names (plus
    n_checked). Counts only; no judgement beyond the payloads.
    """
    payloads = [r.get("payload") or {} for r in rows]
    out = {"n_checked": len(rows)}
    if component_id == "safe-run":
        out["refusals"] = sum(p.get("refusals", 0) for p in payloads)
        out["stale_locks_removed"] = sum(
            p.get("stale_locks_removed", 0) for p in payloads)
        out["stage_success"] = sum(
            1 for p in payloads if p.get("stage_status") == "success")
        out["stage_fail"] = sum(
            1 for p in payloads if p.get("stage_status") == "fail")
        for field in ("added_count", "changed_count", "deleted_count",
                      "skipped_count", "unchanged_count"):
            out[field] = sum(p.get(field, 0) for p in payloads)
        recs = {}
        for p in payloads:
            rec = p.get("recommendation")
            if rec:
                recs[rec] = recs.get(rec, 0) + 1
        out["recommendation_distribution"] = recs
        out["c709_signature_rows"] = sum(
            1 for p in payloads
            if p.get("skipped_count", 0) > 0
            and p.get("deleted_count", 0) == 0)
    elif component_id == "handoff-core":
        out["route_proposal"] = sum(
            p.get("route_proposal", 0) for p in payloads)
        out["abstain"] = sum(p.get("abstain", 0) for p in payloads)
        out["approvals_issued"] = sum(
            p.get("approvals_issued", 0) for p in payloads)
        out["approval_required_rejections"] = sum(
            p.get("approval_required_rejections", 0) for p in payloads)
        out["chain_invalid_rows"] = sum(
            1 for p in payloads if p.get("chain_valid") is False)
        out["fk_violations"] = sum(
            p.get("fk_violations", 0) for p in payloads)
        rates = [p["duplicate_source_rate"] for p in payloads
                 if p.get("duplicate_source_rate") is not None]
        out["duplicate_source_rate_mean"] = (
            sum(rates) / len(rates)) if rates else None
        statuses = {}
        for p in payloads:
            for status, count in (p.get("task_status_counts") or {}).items():
                statuses[status] = statuses.get(status, 0) + count
        out["task_status_counts"] = statuses
    return out


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------

_ROUTER_PROFILE = {
    "id": "router",
    "name": "XOVEI Router",
    "description": (
        "The router loop itself (candidate + bucket routing). "
        "Descriptive only: the loop lives in calibrator.py and is "
        "NOT reimplemented here. This profile exists so the "
        "cross-component views include the router on the same "
        "footing as the other components."),
    "kind": "tunable",
    "parameters": [],
    "decision": "ROUTE_PROPOSAL / REVIEW / ABSTAIN / QUARANTINE",
    "outcome": ("routing outcome: success / failure / terminal "
                "label / bucket confirmation"),
    "metrics": ["error", "holdout_error", "n_checked", "drift_psi",
                "golden_passed"],
    "sources": {
        "routing_outcome": {"may_change": ["weights", "thresholds"],
                            "min_sample": 30, "trust_weight": 1.0},
        "bucket_correction": {"may_change": ["weights", "thresholds"],
                              "min_sample": 10, "trust_weight": 1.0},
        "user_override": {"may_change": ["weights", "thresholds"],
                          "min_sample": 1, "trust_weight": 1.0},
        "benchmark": {"may_change": ["weights", "thresholds"],
                      "min_sample": 10, "trust_weight": 0.6},
    },
    "golden_file": "golden/golden_routing.json",
    "min_new_checked": 30,
}

_EXTRACTOR_PROFILE = {
    "id": "extractor",
    "name": "Extractor",
    "description": (
        "Step 1: text/PDF intake, chunking, atom typing and the "
        "content-based quality gate (extractor/extractor.py)."),
    "kind": "tunable",
    "parameters": [
        _param("max_chunk_chars", "Max chunk chars", 1800, "int",
               200, 10000, 100, None,
               "Chunk size cap; split_into_chunks hard-splits above "
               "this. Moves only via REVIEW with chunk-level evidence "
               "(the quality-gate error model does not cover it).",
               "extractor/extractor.py: MAX_CHUNK_CHARS"),
        _param("min_atom_chars", "Min atom chars", 20, "int",
               1, 200, 5, "up",
               "Chunks shorter than this are not atoms; also gates "
               "whole-file failure (see extract_file). Raising it is "
               "tightening (fewer atoms pass).",
               "extractor/extractor.py: MIN_ATOM_CHARS"),
        _param("max_atom_chars", "Max atom chars (flag-only)", 4000,
               "int", 500, 20000, 250, "down",
               "Overlong atoms are quality-flagged, not dropped. "
               "Lowering it is tightening (more atoms flagged).",
               "extractor/extractor.py: MAX_ATOM_CHARS"),
        _param("word_boundary_window", "Word-boundary window", 100,
               "int", 0, 500, 25, None,
               "When hard-splitting, prefer a word boundary within "
               "this many chars of the cut.",
               "extractor/extractor.py: split_into_chunks"),
        _param("enc_garbage_threshold", "Encoding-garbage threshold",
               0.02, "float", 0.0, 0.20, 0.01, "down",
               "Flag when U+FFFD replacement chars exceed this "
               "fraction. Lowering it is tightening.",
               "extractor/extractor.py: assess_quality"),
        _param("control_chars_threshold", "Control-chars threshold",
               0.05, "float", 0.0, 0.30, 0.01, "down",
               "Flag when control/non-printable chars exceed this "
               "fraction. Lowering it is tightening.",
               "extractor/extractor.py: assess_quality"),
        _param("boilerplate_threshold", "Boilerplate threshold",
               0.5, "float", 0.1, 0.95, 0.05, "down",
               "Flag when the most-common line exceeds this fraction "
               "of lines (>= 4 lines). Lowering it is tightening.",
               "extractor/extractor.py: assess_quality"),
        _param("single_token_min", "Single-token min tokens", 10,
               "int", 3, 50, 2, "down",
               "Flag when >= this many tokens are all one token. "
               "Lowering it is tightening.",
               "extractor/extractor.py: assess_quality"),
        _param("alpha_min_fraction", "Min alphabetic fraction", 0.15,
               "float", 0.0, 0.6, 0.05, "up",
               "Flag (symbol soup) when alphabetic chars are below "
               "this fraction. Raising it is tightening.",
               "extractor/extractor.py: assess_quality"),
    ],
    "decision": "atom kept / flagged defensive (quality gate)",
    "outcome": ("human/downstream judgement: the atom was good "
                "(clean) or bad (flagged)"),
    "metrics": ["error", "holdout_error", "n_checked",
                "flag_rate", "golden_passed"],
    "sources": {
        "extractor_check": {"may_change": ["params"],
                            "min_sample": 5, "trust_weight": 0.8},
        "user_override": {"may_change": ["params"],
                          "min_sample": 1, "trust_weight": 1.0},
        "benchmark": {"may_change": ["params"],
                      "min_sample": 10, "trust_weight": 0.6},
    },
    "golden_file": "golden/extractor.json",
    "min_new_checked": 30,
}

_DUAL_DB_PROFILE = {
    "id": "dual-db",
    "name": "Dual Database",
    "description": (
        "Step 2: the atomic library + continuity SQLite pair "
        "(dual-db/dual_db.py) — ingest batching and FTS5 search."),
    "kind": "tunable",
    "parameters": [
        _param("batch_size", "Ingest batch size (0 = whole file)", 0,
               "int", 0, 100000, 100, None,
               "Atoms per cross-DB transaction; 0 is the code's "
               "None default (the whole file as one batch). "
               "min 1 in the code when set (see ingest_file).",
               "dual-db/dual_db.py: ingest_file"),
        _param("search_limit", "Search result limit", 20, "int",
               1, 200, 5, None,
               "FTS5 search result cap (search() default; CLI "
               "--limit default).",
               "dual-db/dual_db.py: search"),
    ],
    "decision": "ingest batching / search truncation",
    "outcome": ("read-back / ingest check: complete vs truncated, "
                "ok vs partial"),
    "metrics": ["error", "holdout_error", "n_checked",
                "truncation_rate", "golden_passed"],
    "sources": {
        "db_health": {"may_change": ["params"],
                      "min_sample": 5, "trust_weight": 0.8},
        "user_override": {"may_change": ["params"],
                          "min_sample": 1, "trust_weight": 1.0},
        "benchmark": {"may_change": ["params"],
                      "min_sample": 10, "trust_weight": 0.6},
    },
    "golden_file": "golden/dual_db.json",
    "min_new_checked": 30,
}

_GRAPH_PROFILE = {
    "id": "graph-engine",
    "name": "Graph Engine",
    "description": (
        "Atom graph: same-source / duplicate / mentions edges and "
        "BFS traversal (graph-engine/graph_engine/)."),
    "kind": "tunable",
    "parameters": [
        _param("rare_word_min_len", "Rare-word min length", 8, "int",
               4, 20, 1, "up",
               "A shared word counts as a rare key phrase only at "
               "this length (regex [a-z]{8,}). Raising it is "
               "tightening (fewer mentions edges).",
               "graph-engine/graph_engine/linking.py:56"),
        _param("max_holders_for_edge", "Max holders for a mentions edge",
               2, "int", 2, 5, 1, "down",
               "A mentions edge is added when the holder count is in "
               "[2, this]; at the v1 value 2 this IS the exactly-2 "
               "holders rule. Lowering it is tightening.",
               "graph-engine/graph_engine/linking.py:117"),
        _param("traverse_depth", "Traversal default depth", 3, "int",
               0, 10, 1, "down",
               "BFS depth bound for Graph.traverse (query-time "
               "only). Lowering it is tightening (less reachable).",
               "graph-engine/graph_engine/graph.py:111"),
    ],
    "decision": "mentions edge added / traversal reachability",
    "outcome": ("human/downstream judgement: the edge (or "
                "reachability) was right or wrong"),
    "metrics": ["error", "holdout_error", "n_checked",
                "edge_rate", "golden_passed"],
    "sources": {
        "graph_check": {"may_change": ["params"],
                        "min_sample": 5, "trust_weight": 0.8},
        "user_override": {"may_change": ["params"],
                          "min_sample": 1, "trust_weight": 1.0},
        "benchmark": {"may_change": ["params"],
                      "min_sample": 10, "trust_weight": 0.6},
    },
    "golden_file": "golden/graph_engine.json",
    "min_new_checked": 30,
}

_SAFE_RUN_PROFILE = {
    "id": "safe-run",
    "name": "Safe Run",
    "description": (
        "Guarded stage runner + source-change detector "
        "(safe-run/bin/rsos_safe_run.sh, "
        "safe-run/engines/intake/source_change_detector.py). "
        "MONITORING-ONLY: the guard is binary (any match refuses) "
        "and the detector's recommendation threshold (exactly 0 "
        "changed files) and its 15-pattern list are "
        "safety-critical, so there is no safely auto-tunable "
        "parameter. Tracked, never tuned."),
    "kind": "monitoring-only",
    "parameters": [],
    "decision": ("stage allow/refuse + detector recommendation "
                 "(FAST_REFRESH_ONLY / FULL_STAGE_1_REQUIRED)"),
    "outcome": ("stage success/fail, refusal reason, detector "
                "count series"),
    "metrics": ["refusals", "stale_locks_removed", "stage_success",
                "stage_fail", "added_count", "changed_count",
                "deleted_count", "skipped_count",
                "recommendation_distribution", "c709_signature_rows"],
    "sources": {
        "safe_run_check": {"may_change": ["gates"],
                           "min_sample": 5, "trust_weight": 0.8},
        "audit_finding": {"may_change": ["gates"],
                          "min_sample": 3, "trust_weight": 0.7},
    },
    "golden_file": "golden/safe_run.json",
    "min_new_checked": 30,
}

_HANDOFF_CORE_PROFILE = {
    "id": "handoff-core",
    "name": "Handoff Core",
    "description": (
        "The Handoff Core itself (handoff-core/agios/): XOVEI "
        "advisory routing, approvals, event ledger, tasks, "
        "Tri-Ladderal, AAGE. MONITORING-ONLY: the XOVEI profile "
        "weights are advisory placeholders with NO recorded "
        "outcomes (route() is pure, writes nothing — a weight "
        "change is unmeasurable), and the approval TTL (default "
        "900, bounds 1..86400) is security posture whose expiry "
        "rejections are not logged. Tracked, never tuned. "
        "Prerequisite for any future tuning: log each routing "
        "decision + downstream task outcome in the event ledger."),
    "kind": "monitoring-only",
    "parameters": [],
    "decision": "ROUTE_PROPOSAL / ABSTAIN (advisory) + approvals",
    "outcome": ("downstream task outcome (not currently recorded — "
                "see the open gap in the README)"),
    "metrics": ["route_proposal", "abstain", "approvals_issued",
                "approval_required_rejections", "chain_invalid_rows",
                "fk_violations", "duplicate_source_rate_mean",
                "task_status_counts"],
    "sources": {
        "core_health": {"may_change": ["gates"],
                        "min_sample": 5, "trust_weight": 0.8},
        "ledger_pattern": {"may_change": ["gates"],
                           "min_sample": 5, "trust_weight": 0.7},
    },
    "golden_file": "golden/handoff_core.json",
    "min_new_checked": 30,
}

COMPONENTS = {
    "router": _ROUTER_PROFILE,
    "extractor": _EXTRACTOR_PROFILE,
    "dual-db": _DUAL_DB_PROFILE,
    "graph-engine": _GRAPH_PROFILE,
    "safe-run": _SAFE_RUN_PROFILE,
    "handoff-core": _HANDOFF_CORE_PROFILE,
}

COMPONENT_IDS = tuple(COMPONENTS)

# Future components, NOT built yet — do not register as active.
# Tri-Ladderal: needs its profile once the shape register is more
# than a contract (shape/endpoint counts are FIXED, never tuned;
# what could be calibrated is the acronym-pairing decision, once
# pairing outcomes are recorded). ACLS: needs its profile once the
# access-control mechanism is chosen and its allow/deny outcomes
# are logged (allow/deny is security posture — expect
# monitoring-only, with tightening-only review proposals).
FUTURE_COMPONENTS = {
    "tri-ladderal": (
        "Needs: pairing outcomes (acronym_pairing right/wrong) "
        "recorded as evidence; the KNOWN shape register stays "
        "FIXED. Likely tunable: pairing thresholds, if any are "
        "introduced; likely monitoring-only until then."),
    "acls": (
        "Needs: the ACLS mechanism chosen, and allow/deny outcomes "
        "logged. Expect monitoring-only (access control is security "
        "posture) with tightening-only REVIEW proposals."),
}

# Reusable template for a future component profile. Copy it, fill
# every field, and register it with register_component().
TEMPLATE_PROFILE = {
    "id": "<component-id>",
    "name": "<Human name>",
    "description": "<what it does, and why it is tunable or not>",
    "kind": "tunable",  # or "monitoring-only"
    "parameters": [
        {"name": "<param>", "label": "<label>", "value": 0,
         "type": "int", "min": 0, "max": 1, "step": 1,
         "tighten": None,  # "up" | "down" | None
         "notes": "<why this value, what moving it does>",
         "source": "<path/to/file.py:LINE>"},
    ],
    "decision": "<what the component decides>",
    "outcome": "<what counts as its outcome>",
    "metrics": ["<metric>", "<metric>"],
    "sources": {
        "<source_id>": {"may_change": ["params"], "min_sample": 5,
                        "trust_weight": 0.8},
    },
    "golden_file": "golden/<component-id>.json",
    "min_new_checked": 30,
}


def get_component(component_id):
    """Return the profile for a component id, or None."""
    return COMPONENTS.get(component_id)


def list_components():
    """Component ids, in definition order."""
    return list(COMPONENTS)


def register_component(profile):
    """Register a new component profile at runtime.

    Mirrors registry.register_source: validates the shape, raises
    ValueError on a duplicate id or a malformed profile. The
    router profile ("router") is descriptive only and must not be
    re-registered.
    """
    required = ("id", "name", "description", "kind", "parameters",
                "decision", "outcome", "metrics", "sources",
                "golden_file", "min_new_checked")
    missing = [k for k in required if k not in profile]
    if missing:
        raise ValueError("component profile missing keys: %s"
                         % ", ".join(missing))
    component_id = profile["id"]
    if component_id in COMPONENTS:
        raise ValueError("component already registered: %r"
                         % component_id)
    if profile["kind"] not in ("tunable", "monitoring-only"):
        raise ValueError("kind must be tunable or monitoring-only: %r"
                         % profile["kind"])
    param_required = ("name", "label", "value", "type", "min", "max",
                      "step", "tighten", "notes", "source")
    for param in profile["parameters"]:
        missing = [k for k in param_required if k not in param]
        if missing:
            raise ValueError(
                "component %s parameter missing keys: %s"
                % (component_id, ", ".join(missing)))
        if param["type"] not in ("int", "float"):
            raise ValueError(
                "component %s parameter %s: type must be int or float"
                % (component_id, param["name"]))
        if param["tighten"] not in ("up", "down", None):
            raise ValueError(
                "component %s parameter %s: tighten must be up, down "
                "or None" % (component_id, param["name"]))
        if not param["min"] <= param["value"] <= param["max"]:
            raise ValueError(
                "component %s parameter %s: value outside [min, max]"
                % (component_id, param["name"]))
        if param["step"] <= 0:
            raise ValueError(
                "component %s parameter %s: step must be > 0"
                % (component_id, param["name"]))
    for source_id, wiring in profile["sources"].items():
        for key in ("may_change", "min_sample", "trust_weight"):
            if key not in wiring:
                raise ValueError(
                    "component %s source %s missing %s"
                    % (component_id, source_id, key))
        if not 0.0 < wiring["trust_weight"] <= 1.0:
            raise ValueError(
                "component %s source %s: trust_weight must be in "
                "(0, 1]" % (component_id, source_id))
    COMPONENTS[component_id] = copy.deepcopy(profile)
    return COMPONENTS[component_id]
