"""Tests for the per-component calibration extension.

Run from the apex-core repo root::

    python3 -m unittest calibration.tests.test_components -v

All tests use a fresh temporary database; nothing touches the real
state. Component evidence is synthetic but judged through the real
checker (payloads carry features + expected + params_at_decision,
and the verdict is computed by the component's own decide() rule),
and applied through the real gated engine.
"""

import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

APEX_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(APEX_DIR))
sys.path.insert(0, str(APEX_DIR / "xovei-router"))
sys.path.insert(0, str(APEX_DIR / "handoff-core"))

from calibration import checker as checker_mod  # noqa: E402
from calibration import component_calibrator as comp_cal  # noqa: E402
from calibration import components as components_mod  # noqa: E402
from calibration import registry as registry_mod  # noqa: E402
from calibration import report as report_mod  # noqa: E402
from calibration import store as store_mod  # noqa: E402
from calibration.calibrator import _emit_proposal  # noqa: E402

# Sources per component (must match the profiles' wiring).
SOURCE = {
    "extractor": "extractor_check",
    "dual-db": "db_health",
    "graph-engine": "graph_check",
    "safe-run": "safe_run_check",
    "handoff-core": "core_health",
}


def _v1_params(db_path, component_id):
    return dict(store_mod.get_component_state(
        db_path, component_id)["params"])


def _seed(db_path, component_id, rows):
    """Seed checked "<component>_check" evidence.

    ``rows`` is a list of (features, expected, row_kind) triples,
    interleaved by the caller where the verdict stream must stay
    stationary. The payload carries no verdict label: the checker
    computes it from expected + params_at_decision via decide().
    Returns the check summary.
    """
    params = _v1_params(db_path, component_id)
    for index, (features, expected, row_kind) in enumerate(rows):
        store_mod.record_evidence(
            db_path, SOURCE[component_id], "component",
            "%s-%d" % (component_id, index), "%s_check" % component_id,
            {"features": features, "expected": expected,
             "row_kind": row_kind, "params_at_decision": params},
            actor_id="tester")
    return checker_mod.check_new(db_path, component=component_id)


def _seed_labelled(db_path, component_id, payloads):
    """Seed evidence whose payload carries its own verdict label."""
    for index, payload in enumerate(payloads):
        store_mod.record_evidence(
            db_path, SOURCE[component_id], "component",
            "%s-%d" % (component_id, index), "%s_check" % component_id,
            payload, actor_id="tester")
    return checker_mod.check_new(db_path, component=component_id)


def _approve(db_path, action_type, scope, parameters,
             actor_id="human"):
    from agios.approvals import issue_approval
    result = issue_approval(db_path, actor_id, action_type, scope,
                            parameters)
    return result["approval_id"]


class ComponentTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "test.db")
        store_mod.initialize(self.db)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def _quality_features(**overrides):
    features = {"fffd_frac": 0.0, "control_frac": 0.0,
                "boilerplate_frac": 0.1, "n_lines": 6,
                "single_token": False, "n_tokens": 40,
                "alpha_frac": 0.8, "atom_chars": 300}
    features.update(overrides)
    return features


# ---------------------------------------------------------------------------
# Profiles / registry
# ---------------------------------------------------------------------------

class TestProfiles(ComponentTestBase):
    def test_all_profiles_registered(self):
        self.assertEqual(components_mod.list_components(),
                         ["router", "extractor", "dual-db",
                          "graph-engine", "safe-run", "handoff-core"])
        for component_id in components_mod.list_components():
            profile = components_mod.get_component(component_id)
            self.assertEqual(profile["min_new_checked"], 30)
            self.assertIn(profile["kind"],
                          ("tunable", "monitoring-only"))
        self.assertEqual(
            components_mod.get_component("router")["kind"], "tunable")
        self.assertEqual(
            components_mod.get_component("router")["parameters"], [])
        for component_id in ("safe-run", "handoff-core"):
            profile = components_mod.get_component(component_id)
            self.assertEqual(profile["kind"], "monitoring-only")
            self.assertEqual(profile["parameters"], [])

    def test_register_component_validates(self):
        with self.assertRaises(ValueError):
            components_mod.register_component(
                dict(components_mod.get_component("extractor")))
        bad = dict(components_mod.TEMPLATE_PROFILE)
        bad["id"] = "new-thing"
        bad["kind"] = "magic"
        with self.assertRaises(ValueError):
            components_mod.register_component(bad)
        bad = dict(components_mod.TEMPLATE_PROFILE)
        bad["id"] = "new-thing"
        bad["parameters"] = [dict(bad["parameters"][0],
                                 type="string")]
        with self.assertRaises(ValueError):
            components_mod.register_component(bad)

    def test_future_components_not_active(self):
        self.assertIn("tri-ladderal",
                      components_mod.FUTURE_COMPONENTS)
        self.assertIn("acls", components_mod.FUTURE_COMPONENTS)
        self.assertNotIn("tri-ladderal",
                         components_mod.list_components())
        self.assertNotIn("acls", components_mod.list_components())

    def test_new_sources_registered(self):
        for source_id, may in (
                ("graph_check", ["params"]),
                ("safe_run_check", ["gates"]),
                ("core_health", ["gates"])):
            source = registry_mod.get_source(source_id)
            self.assertIsNotNone(source, source_id)
            self.assertEqual(source["may_change"], may)
            self.assertEqual(source["trust_weight"], 0.8)
            self.assertEqual(source["min_sample"], 5)
        # Existing sources untouched.
        self.assertEqual(
            registry_mod.get_source("routing_outcome")["trust_weight"],
            1.0)
        self.assertEqual(registry_mod.WEIGHT_SOURCES,
                         ("routing_outcome", "bucket_correction",
                          "user_override", "benchmark"))

    def test_parameter_sources_are_real_files(self):
        for component_id in ("extractor", "dual-db", "graph-engine"):
            profile = components_mod.get_component(component_id)
            for param in profile["parameters"]:
                path, ref = param["source"].rsplit(":", 1)
                full = APEX_DIR / path
                self.assertTrue(full.exists(), param["source"])
                text = full.read_text(encoding="utf-8")
                ref = ref.strip()
                if ref and ref[0].isdigit():
                    # Line citation: "file:123" or "file:123-145".
                    lines = text.splitlines()
                    self.assertTrue(
                        1 <= int(ref.split("-")[0]) <= len(lines),
                        param["source"])
                else:
                    # Symbol citation: "file: SYMBOL" — the symbol must
                    # appear in the file, so the citation cannot drift
                    # when lines move (the extractor/dual-db files are
                    # still being edited by a parallel track).
                    self.assertIn(ref, text, param["source"])


# ---------------------------------------------------------------------------
# Extractor (tunable)
# ---------------------------------------------------------------------------

class TestExtractor(ComponentTestBase):
    def _direction_rows(self):
        # Bad atoms: control 0.045, truly flagged — wrong under the
        # v1 threshold 0.05. Good atoms: control 0.01, clean.
        rows = []
        for _ in range(20):
            rows.append((_quality_features(control_frac=0.045),
                         "flagged", "quality"))
            rows.append((_quality_features(control_frac=0.01),
                         "clean", "quality"))
        return rows

    def test_direction_and_apply(self):
        summary = _seed(self.db, "extractor", self._direction_rows())
        self.assertEqual(summary["evidence_checked"], 40)
        self.assertEqual(summary["wrong"], 20)
        self.assertEqual(summary["correct"], 20)
        result = comp_cal.calibrate_component(self.db, "extractor")
        self.assertEqual(result["status"], "applied", result)
        state = store_mod.get_component_state(self.db, "extractor")
        self.assertEqual(state["params"]["control_chars_threshold"],
                         0.04)
        self.assertEqual(state["release_id"], "extractor/v2")
        self.assertEqual(state["last_evidence_seq"], 40)
        rows = store_mod.list_component_calibrations(
            self.db, component_id="extractor")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "auto")
        self.assertEqual(rows[0]["error_after"], 0.0)
        self.assertEqual(rows[0]["error_before"], 0.5)
        releases = store_mod.list_component_releases(
            self.db, component_id="extractor")
        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0]["release_id"], "extractor/v2")

    def test_loosening_move_goes_to_review(self):
        # Raising the encoding-garbage threshold would fix the
        # error, but it is a loosening move (tighten="down") — so
        # it goes to REVIEW and nothing is applied.
        rows = []
        for _ in range(20):
            rows.append((_quality_features(fffd_frac=0.025),
                         "clean", "quality"))
            rows.append((_quality_features(fffd_frac=0.10),
                         "flagged", "quality"))
        _seed(self.db, "extractor", rows)
        result = comp_cal.calibrate_component(self.db, "extractor")
        self.assertEqual(result["status"], "review", result)
        self.assertTrue(any("loosen" in r for r in result["reasons"]))
        state = store_mod.get_component_state(self.db, "extractor")
        self.assertEqual(state["params"]["enc_garbage_threshold"], 0.02)
        self.assertEqual(state["release_id"], "extractor/v1")
        proposals = store_mod.list_proposals(self.db, status="open")
        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0]["scope"],
                         "calibration:extractor")

    def test_below_minimum_goes_to_review(self):
        _seed(self.db, "extractor", self._direction_rows()[:10])
        result = comp_cal.calibrate_component(self.db, "extractor")
        self.assertEqual(result["status"], "review", result)
        self.assertTrue(any("below minimum" in r
                            for r in result["reasons"]))
        state = store_mod.get_component_state(self.db, "extractor")
        self.assertEqual(state["params"]["control_chars_threshold"],
                         0.05)

    def test_wild_swing_goes_to_review(self):
        # The fixing move (threshold 0.02 -> 0.15) is far beyond one
        # step (0.01), so the one-step proposal fixes nothing and
        # the improvement gate sends it to REVIEW, state unchanged.
        rows = []
        for _ in range(20):
            rows.append((_quality_features(fffd_frac=0.15),
                         "clean", "quality"))
            rows.append((_quality_features(fffd_frac=0.90),
                         "flagged", "quality"))
        _seed(self.db, "extractor", rows)
        result = comp_cal.calibrate_component(self.db, "extractor")
        self.assertEqual(result["status"], "review", result)
        state = store_mod.get_component_state(self.db, "extractor")
        self.assertEqual(state["params"]["enc_garbage_threshold"], 0.02)

    def test_no_usable_rows_goes_to_review(self):
        _seed_labelled(self.db, "extractor",
                       [{"verdict": "correct"}] * 40)
        result = comp_cal.calibrate_component(self.db, "extractor")
        self.assertEqual(result["status"], "review", result)
        self.assertTrue(any("no usable" in r
                            for r in result["reasons"]))

    def test_rollback_restores(self):
        _seed(self.db, "extractor", self._direction_rows())
        applied = comp_cal.calibrate_component(self.db, "extractor")
        self.assertEqual(applied["status"], "applied")
        plan = comp_cal.rollback_component(
            self.db, "extractor", dry_run=True)
        self.assertEqual(
            plan["plan"]["params"]["control_chars_threshold"], 0.05)
        approval_id = _approve(
            self.db, "calibration.rollback",
            "calibration:extractor", plan["plan"])
        row = comp_cal.rollback_component(
            self.db, "extractor", approval_id=approval_id)
        self.assertEqual(row["kind"], "rollback")
        state = store_mod.get_component_state(self.db, "extractor")
        self.assertEqual(state["params"]["control_chars_threshold"],
                         0.05)
        self.assertEqual(state["release_id"], "extractor/v3")

    def test_noop_on_rerun(self):
        _seed(self.db, "extractor", self._direction_rows())
        self.assertEqual(
            comp_cal.calibrate_component(
                self.db, "extractor")["status"], "applied")
        result = comp_cal.calibrate_component(self.db, "extractor")
        self.assertEqual(result["status"], "no-op", result)


# ---------------------------------------------------------------------------
# Dual-db (tunable)
# ---------------------------------------------------------------------------

class TestDualDb(ComponentTestBase):
    def _direction_rows(self):
        rows = []
        for _ in range(20):
            rows.append(({"hits_available": 25}, "complete", "search"))
            rows.append(({"hits_available": 5}, "complete", "search"))
        return rows

    def test_direction_and_apply(self):
        _seed(self.db, "dual-db", self._direction_rows())
        result = comp_cal.calibrate_component(self.db, "dual-db")
        self.assertEqual(result["status"], "applied", result)
        state = store_mod.get_component_state(self.db, "dual-db")
        self.assertEqual(state["params"]["search_limit"], 25)
        self.assertEqual(state["release_id"], "dual-db/v2")

    def test_below_minimum_goes_to_review(self):
        _seed(self.db, "dual-db", self._direction_rows()[:10])
        result = comp_cal.calibrate_component(self.db, "dual-db")
        self.assertEqual(result["status"], "review", result)
        state = store_mod.get_component_state(self.db, "dual-db")
        self.assertEqual(state["params"]["search_limit"], 20)

    def test_wild_swing_goes_to_review(self):
        rows = []
        for _ in range(20):
            rows.append(({"hits_available": 100}, "complete", "search"))
            rows.append(({"hits_available": 5}, "complete", "search"))
        _seed(self.db, "dual-db", rows)
        result = comp_cal.calibrate_component(self.db, "dual-db")
        self.assertEqual(result["status"], "review", result)
        state = store_mod.get_component_state(self.db, "dual-db")
        self.assertEqual(state["params"]["search_limit"], 20)

    def test_rollback_restores(self):
        _seed(self.db, "dual-db", self._direction_rows())
        self.assertEqual(
            comp_cal.calibrate_component(
                self.db, "dual-db")["status"], "applied")
        plan = comp_cal.rollback_component(
            self.db, "dual-db", dry_run=True)
        self.assertEqual(plan["plan"]["params"]["search_limit"], 20)
        approval_id = _approve(
            self.db, "calibration.rollback",
            "calibration:dual-db", plan["plan"])
        row = comp_cal.rollback_component(
            self.db, "dual-db", approval_id=approval_id)
        self.assertEqual(row["kind"], "rollback")
        state = store_mod.get_component_state(self.db, "dual-db")
        self.assertEqual(state["params"]["search_limit"], 20)
        self.assertEqual(state["release_id"], "dual-db/v3")

    def test_noop_on_rerun(self):
        _seed(self.db, "dual-db", self._direction_rows())
        self.assertEqual(
            comp_cal.calibrate_component(
                self.db, "dual-db")["status"], "applied")
        self.assertEqual(
            comp_cal.calibrate_component(
                self.db, "dual-db")["status"], "no-op")


# ---------------------------------------------------------------------------
# Graph engine (tunable)
# ---------------------------------------------------------------------------

class TestGraphEngine(ComponentTestBase):
    def _direction_rows(self):
        # 8-letter words in 2 atoms that are NOT real key phrases
        # (wrong under min length 8); 9-letter words that ARE.
        rows = []
        for _ in range(20):
            rows.append(({"word_len": 8, "holders": 2},
                         "no_edge", "mentions"))
            rows.append(({"word_len": 9, "holders": 2},
                         "edge", "mentions"))
        return rows

    def test_direction_and_apply(self):
        _seed(self.db, "graph-engine", self._direction_rows())
        result = comp_cal.calibrate_component(self.db, "graph-engine")
        self.assertEqual(result["status"], "applied", result)
        state = store_mod.get_component_state(self.db, "graph-engine")
        self.assertEqual(state["params"]["rare_word_min_len"], 9)
        self.assertEqual(state["release_id"], "graph-engine/v2")

    def test_below_minimum_goes_to_review(self):
        _seed(self.db, "graph-engine", self._direction_rows()[:10])
        result = comp_cal.calibrate_component(self.db, "graph-engine")
        self.assertEqual(result["status"], "review", result)
        state = store_mod.get_component_state(self.db, "graph-engine")
        self.assertEqual(state["params"]["rare_word_min_len"], 8)

    def test_wild_swing_goes_to_review(self):
        # Reachability at depth 9 needs traverse_depth 3 -> 9, far
        # beyond one step (1): the one-step proposal fixes nothing.
        rows = []
        for _ in range(20):
            rows.append(({"depth_needed": 9}, "reachable", "traverse"))
            rows.append(({"depth_needed": 2}, "reachable", "traverse"))
        _seed(self.db, "graph-engine", rows)
        result = comp_cal.calibrate_component(self.db, "graph-engine")
        self.assertEqual(result["status"], "review", result)
        state = store_mod.get_component_state(self.db, "graph-engine")
        self.assertEqual(state["params"]["traverse_depth"], 3)

    def test_rollback_restores(self):
        _seed(self.db, "graph-engine", self._direction_rows())
        self.assertEqual(
            comp_cal.calibrate_component(
                self.db, "graph-engine")["status"], "applied")
        plan = comp_cal.rollback_component(
            self.db, "graph-engine", dry_run=True)
        self.assertEqual(plan["plan"]["params"]["rare_word_min_len"], 8)
        approval_id = _approve(
            self.db, "calibration.rollback",
            "calibration:graph-engine", plan["plan"])
        row = comp_cal.rollback_component(
            self.db, "graph-engine", approval_id=approval_id)
        self.assertEqual(row["kind"], "rollback")
        state = store_mod.get_component_state(self.db, "graph-engine")
        self.assertEqual(state["params"]["rare_word_min_len"], 8)
        self.assertEqual(state["release_id"], "graph-engine/v3")

    def test_noop_on_rerun(self):
        _seed(self.db, "graph-engine", self._direction_rows())
        self.assertEqual(
            comp_cal.calibrate_component(
                self.db, "graph-engine")["status"], "applied")
        self.assertEqual(
            comp_cal.calibrate_component(
                self.db, "graph-engine")["status"], "no-op")


# ---------------------------------------------------------------------------
# Monitoring-only components
# ---------------------------------------------------------------------------

class TestMonitoringOnly(ComponentTestBase):
    def test_safe_run_never_auto_applies_and_reports_metrics(self):
        _seed_labelled(self.db, "safe-run", [{
            "verdict": "pass", "deleted_count": 1, "skipped_count": 0,
            "added_count": 0, "changed_count": 0, "unchanged_count": 9,
            "recommendation": "FULL_STAGE_1_REQUIRED",
            "stage_status": "success", "refusals": 0,
            "stale_locks_removed": 1,
        }] * 5)
        result = comp_cal.calibrate_component(self.db, "safe-run")
        self.assertEqual(result["status"], "monitoring-only", result)
        self.assertEqual(result["metrics"]["deleted_count"], 5)
        self.assertEqual(result["metrics"]["stale_locks_removed"], 5)
        self.assertEqual(result["metrics"]["stage_success"], 5)
        self.assertEqual(result["alerts"], [])
        self.assertEqual(store_mod.list_component_calibrations(
            self.db, component_id="safe-run"), [])
        self.assertEqual(
            store_mod.list_proposals(self.db, status="open"), [])

    def test_safe_run_c709_alert_emits_review_only(self):
        _seed_labelled(self.db, "safe-run", [{
            "verdict": "fail", "deleted_count": 0, "skipped_count": 3,
            "added_count": 0, "changed_count": 0, "unchanged_count": 9,
            "recommendation": "FULL_STAGE_1_REQUIRED",
            "stage_status": "success", "refusals": 0,
            "stale_locks_removed": 0,
        }] * 3)
        result = comp_cal.calibrate_component(self.db, "safe-run")
        self.assertEqual(result["status"], "review", result)
        self.assertEqual([a["alert"] for a in result["alerts"]],
                         ["c709_recurrence"])
        self.assertIsNotNone(result["proposal_id"])
        proposals = store_mod.list_proposals(self.db, status="open")
        self.assertEqual(len(proposals), 1)
        self.assertEqual(proposals[0]["scope"], "calibration:safe-run")
        # Nothing applied: no calibration rows, params untouched.
        self.assertEqual(store_mod.list_component_calibrations(
            self.db, component_id="safe-run"), [])
        state = store_mod.get_component_state(self.db, "safe-run")
        self.assertEqual(state["params"], {})
        self.assertEqual(state["release_id"], "safe-run/v1")

    def test_handoff_core_chain_alert_emits_review_only(self):
        _seed_labelled(self.db, "handoff-core", [{
            "verdict": "fail", "chain_valid": False,
            "fk_violations": 0, "duplicate_source_rate": 0.01,
            "route_proposal": 4, "abstain": 1, "approvals_issued": 2,
            "approval_required_rejections": 0,
            "task_status_counts": {"COMPLETED": 3},
        }] * 2)
        result = comp_cal.calibrate_component(self.db, "handoff-core")
        self.assertEqual(result["status"], "review", result)
        self.assertEqual([a["alert"] for a in result["alerts"]],
                         ["chain_invalid"])
        self.assertEqual(store_mod.list_component_calibrations(
            self.db, component_id="handoff-core"), [])

    def test_handoff_core_healthy_is_monitoring_only(self):
        _seed_labelled(self.db, "handoff-core", [{
            "verdict": "pass", "chain_valid": True,
            "fk_violations": 0, "duplicate_source_rate": 0.01,
            "route_proposal": 4, "abstain": 1, "approvals_issued": 2,
            "approval_required_rejections": 0,
            "task_status_counts": {"COMPLETED": 3},
        }] * 5)
        result = comp_cal.calibrate_component(self.db, "handoff-core")
        self.assertEqual(result["status"], "monitoring-only", result)
        self.assertEqual(result["metrics"]["route_proposal"], 20)
        self.assertEqual(result["metrics"]["abstain"], 5)
        self.assertEqual(result["metrics"]["approvals_issued"], 10)
        self.assertEqual(
            result["metrics"]["task_status_counts"], {"COMPLETED": 15})


# ---------------------------------------------------------------------------
# Checker scoping, isolation, namespacing
# ---------------------------------------------------------------------------

class TestCheckerAndIsolation(ComponentTestBase):
    def test_component_check_judges_only_that_component(self):
        rows = [(_quality_features(), "clean", "quality")] * 2
        _seed(self.db, "extractor", rows)
        _seed(self.db, "dual-db",
              [({"hits_available": 5}, "complete", "search")] * 2)
        # Both already checked by _seed; re-seed unchecked rows and
        # check one component at a time.
        params = _v1_params(self.db, "extractor")
        store_mod.record_evidence(
            self.db, "extractor_check", "component", "x-1",
            "extractor_check",
            {"features": _quality_features(), "expected": "clean",
             "row_kind": "quality", "params_at_decision": params})
        store_mod.record_evidence(
            self.db, "db_health", "component", "d-1", "dual-db_check",
            {"features": {"hits_available": 5}, "expected": "complete",
             "row_kind": "search",
             "params_at_decision": _v1_params(self.db, "dual-db")})
        summary = checker_mod.check_new(self.db, component="extractor")
        self.assertEqual(summary["evidence_checked"], 1)
        remaining = store_mod.list_evidence(
            self.db, status="new")
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["kind"], "dual-db_check")
        summary = checker_mod.check_new(self.db, component="dual-db")
        self.assertEqual(summary["evidence_checked"], 1)

    def test_router_provenance_component_evidence_disqualified(self):
        store_mod.record_evidence(
            self.db, "extractor_check", "component", "x-1",
            "extractor_check",
            {"features": _quality_features(), "expected": "clean",
             "row_kind": "quality",
             "params_at_decision": _v1_params(self.db, "extractor")},
            provenance="router")
        summary = checker_mod.check_new(self.db, component="extractor")
        self.assertEqual(summary["disqualified"], 1)
        rows = store_mod.list_evidence(self.db, status="disqualified")
        self.assertEqual(len(rows), 1)

    def test_stale_component_evidence_disqualified(self):
        conn = sqlite3.connect(self.db)
        try:
            from calibration.util import canonical_json, sha256_bytes
            payload = {"features": _quality_features(),
                       "expected": "clean", "row_kind": "quality",
                       "params_at_decision":
                           _v1_params(self.db, "extractor")}
            old_ms = 200 * 24 * 60 * 60 * 1000  # ~200 days ago
            conn.execute(
                "INSERT INTO evidence VALUES(?,?,?,?,?,?,?,?,?,?,"
                "?,?,?,?,?,?)",
                ("evd_old", "extractor_check", "component", "x-old",
                 "extractor_check", canonical_json(payload), 0.8,
                 "new", None, None, None, "human", None, None, None,
                 old_ms))
            conn.commit()
        finally:
            conn.close()
        summary = checker_mod.check_new(self.db, component="extractor")
        self.assertEqual(summary["disqualified"], 1)

    def test_component_state_isolation(self):
        rows = []
        for _ in range(20):
            rows.append((_quality_features(control_frac=0.045),
                         "flagged", "quality"))
            rows.append((_quality_features(control_frac=0.01),
                         "clean", "quality"))
        _seed(self.db, "extractor", rows)
        result = comp_cal.calibrate_component(self.db, "extractor")
        self.assertEqual(result["status"], "applied")
        dual = store_mod.get_component_state(self.db, "dual-db")
        self.assertEqual(dual["params"], {"batch_size": 0,
                                          "search_limit": 20})
        self.assertEqual(dual["release_id"], "dual-db/v1")
        self.assertEqual(dual["last_evidence_seq"], 0)
        self.assertEqual(store_mod.list_component_calibrations(
            self.db, component_id="dual-db"), [])
        self.assertEqual(store_mod.list_component_releases(
            self.db, component_id="dual-db"), [])
        router = store_mod.get_state(self.db)
        self.assertEqual(router["balanced_weights"]["capability_match"],
                         0.35)
        self.assertEqual(router["release_id"], "weights/1")

    def test_scope_namespacing_no_cross_dedup(self):
        first = _emit_proposal(
            self.db, "calibration.apply", "calibration",
            {"weights": {"capability_match": 0.4},
             "thresholds": {"route": 0.65, "review": 0.45}},
            ["router test"], 0)
        second = comp_cal._review_proposal(
            self.db, "extractor", {"control_chars_threshold": 0.04},
            ["component test"], 0)
        self.assertNotEqual(first["proposal_id"],
                            second["proposal_id"])
        self.assertNotEqual(first["plan_hash"], second["plan_hash"])
        # Re-emitting the same component proposal dedups to itself.
        third = comp_cal._review_proposal(
            self.db, "extractor", {"control_chars_threshold": 0.04},
            ["component test"], 0)
        self.assertEqual(second["proposal_id"], third["proposal_id"])
        open_props = store_mod.list_proposals(self.db, status="open")
        self.assertEqual(len(open_props), 2)


# ---------------------------------------------------------------------------
# Golden sets, report, CLI
# ---------------------------------------------------------------------------

class TestGoldenReportCli(ComponentTestBase):
    def test_component_golden_passes_v1(self):
        for component_id in ("extractor", "dual-db", "graph-engine",
                             "safe-run", "handoff-core"):
            state = store_mod.get_component_state(
                self.db, component_id)
            result = comp_cal.check_component_golden(
                self.db, component_id, dict(state["params"]))
            self.assertTrue(result["hash_ok"], component_id)
            self.assertTrue(result["gate_passed"], result)
            self.assertEqual(result["failed"], 0, component_id)

    def test_golden_add_versioned_path(self):
        tmp_golden = Path(self.tmp) / "golden"
        tmp_golden.mkdir()
        shutil.copy(
            APEX_DIR / "calibration" / "golden" / "extractor.json",
            tmp_golden / "extractor.json")
        with mock.patch.object(comp_cal, "GOLDEN_DIR", tmp_golden):
            result = comp_cal.add_component_golden_case(
                self.db, "extractor",
                {"case_id": "ext-new-case", "kind": "quality",
                 "input": {"features": _quality_features(
                     fffd_frac=0.09), "row_kind": "quality"},
                 "expected": "flagged", "safety": False})
        self.assertEqual(result["golden_version"], "2")
        with mock.patch.object(comp_cal, "GOLDEN_DIR", tmp_golden):
            data, _sha = comp_cal.load_component_golden("extractor")
        self.assertEqual(len(data["cases"]), 9)
        state = store_mod.get_component_state(self.db, "extractor")
        self.assertEqual(state["golden_version"], "2")

    def test_report_per_component_section(self):
        rows = []
        for _ in range(20):
            rows.append((_quality_features(control_frac=0.045),
                         "flagged", "quality"))
            rows.append((_quality_features(control_frac=0.01),
                         "clean", "quality"))
        _seed(self.db, "extractor", rows)
        comp_cal.calibrate_component(self.db, "extractor")
        rep = report_mod.collect_report(self.db, component="extractor")
        section = rep["per_component"]
        self.assertEqual(section["component_id"], "extractor")
        self.assertEqual(section["params"]["control_chars_threshold"],
                         0.04)
        self.assertEqual(section["error"], 0.0)
        self.assertEqual(len(section["calibration_history"]), 1)
        text = report_mod.print_report(self.db, component="extractor")
        self.assertIn("Per-component: extractor", text)
        self.assertIn("extractor/v2", text)
        # The plain router report has no per-component section.
        rep_plain = report_mod.collect_report(self.db)
        self.assertNotIn("per_component", rep_plain)
        # The overview lists every component.
        rep_all = report_mod.collect_report(
            self.db, all_components=True)
        self.assertEqual(len(rep_all["components_overview"]), 6)

    def test_cli_components(self):
        from calibration import cli as cli_mod
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(
                cli_mod.main(["components", "--db", self.db]), 0)
        self.assertIn("extractor", out.getvalue())
        self.assertIn("dual-db", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli_mod.main(
                ["check", "--db", self.db,
                 "--component", "extractor"]), 0)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli_mod.main(
                ["calibrate", "--db", self.db,
                 "--component", "dual-db"]), 0)
            self.assertEqual(cli_mod.main(
                ["status", "--db", self.db,
                 "--component", "graph-engine"]), 0)
            self.assertEqual(cli_mod.main(
                ["report", "--db", self.db,
                 "--component", "extractor"]), 0)
            self.assertEqual(cli_mod.main(
                ["report", "--db", self.db, "--all-components"]), 0)
            self.assertEqual(cli_mod.main(
                ["golden", "list", "--db", self.db,
                 "--component", "extractor"]), 0)
            # Router default behaviour is unchanged.
            self.assertEqual(cli_mod.main(
                ["status", "--db", self.db]), 0)

    def test_apply_review_flow_for_component(self):
        rows = []
        for _ in range(5):
            rows.append((_quality_features(control_frac=0.045),
                         "flagged", "quality"))
            rows.append((_quality_features(control_frac=0.01),
                         "clean", "quality"))
        _seed(self.db, "extractor", rows)
        result = comp_cal.calibrate_component(self.db, "extractor")
        self.assertEqual(result["status"], "review")
        proposal_id = result["proposal_id"]
        proposals = store_mod.list_proposals(self.db, status="open")
        parameters = json.loads(proposals[0]["parameters_json"])
        approval_id = _approve(
            self.db, "calibration.apply",
            "calibration:extractor", parameters)
        row = comp_cal.apply_component_review(
            self.db, proposal_id, approval_id, "human")
        self.assertEqual(row["kind"], "review")
        proposals = store_mod.list_proposals(self.db, status="open")
        self.assertEqual(proposals, [])


if __name__ == "__main__":
    unittest.main()
