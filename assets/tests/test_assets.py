"""Tests for the assets package (W6, Dec 8, 2026).

Stdlib only. Run from the repo root (``~/workspace/github-apex-core``)::

    python3 -m unittest discover -s assets/tests -v

Every test uses a fresh temporary registry file, so no test touches
the repo's real state. Time is controlled via ``now_ms`` injection
on the registry/triggers calls — no test sleeps.
"""

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APEX_DIR = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, APEX_DIR)

from assets import profiler, registry, triggers  # noqa: E402

T0 = 1_700_000_000_000  # fixed epoch ms for deterministic time control


def _registry(test_case):
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    test_case.addCleanup(os.unlink, tmp.name)
    # WAL sidecars may also appear; clean those too if present.
    for suffix in ("-wal", "-shm"):
        test_case.addCleanup(
            lambda p=tmp.name + suffix: os.path.exists(p) and os.unlink(p))
    return registry.Registry(tmp.name)


def _caps(**levels):
    return [{"capability": name, "level": level}
            for name, level in levels.items()]


class TestRegistryCrud(unittest.TestCase):
    def setUp(self):
        self.reg = _registry(self)

    def test_schema_version_recorded(self):
        self.assertEqual(self.reg.schema_version(), "assets-1")

    def test_register_and_get(self):
        asset = self.reg.register(
            "meta-muse", "Meta Muse", "researcher",
            _caps(research=0.9, python=0.8),
            cost_value=0.02, cost_unit="usd/call", status="active",
            now_ms=T0)
        self.assertEqual(asset["id"], "meta-muse")
        self.assertEqual(asset["kind"], "researcher")
        self.assertEqual(asset["status"], "active")
        self.assertEqual(asset["capabilities"],
                         _caps(research=0.9, python=0.8))
        self.assertEqual(asset["cost_value"], 0.02)
        self.assertEqual(asset["cost_unit"], "usd/call")
        self.assertEqual(asset["circuit_state"], "closed")
        self.assertEqual(asset["consecutive_failures"], 0)
        fetched = self.reg.get_asset("meta-muse")
        self.assertEqual(fetched, asset)

    def test_register_defaults_to_standby(self):
        asset = self.reg.register("a1", "A One", "tool", [], now_ms=T0)
        self.assertEqual(asset["status"], "standby")

    def test_register_duplicate_refused(self):
        self.reg.register("a1", "A One", "tool", [], now_ms=T0)
        with self.assertRaises(ValueError):
            self.reg.register("a1", "A One Again", "tool", [], now_ms=T0)

    def test_register_invalid_kind_refused(self):
        with self.assertRaises(ValueError):
            self.reg.register("a1", "A One", "wizard", [], now_ms=T0)

    def test_register_invalid_capability_level_refused(self):
        with self.assertRaises(ValueError):
            self.reg.register("a1", "A One", "tool",
                              [{"capability": "x", "level": 1.5}],
                              now_ms=T0)
        with self.assertRaises(ValueError):
            self.reg.register("a1", "A One", "tool",
                              [{"capability": "x", "level": -0.1}],
                              now_ms=T0)

    def test_register_duplicate_capability_refused(self):
        with self.assertRaises(ValueError):
            self.reg.register("a1", "A One", "tool",
                              [{"capability": "x", "level": 0.5},
                               {"capability": "x", "level": 0.6}],
                              now_ms=T0)

    def test_get_unknown_asset_returns_none(self):
        self.assertIsNone(self.reg.get_asset("nope"))

    def test_list_filter_by_status_and_kind(self):
        self.reg.register("a1", "A One", "researcher", [], status="active",
                          now_ms=T0)
        self.reg.register("a2", "A Two", "researcher", [], status="standby",
                          now_ms=T0)
        self.reg.register("a3", "A Three", "verifier", [], status="active",
                          now_ms=T0)
        self.assertEqual([a["id"] for a in self.reg.list_assets()],
                         ["a1", "a2", "a3"])
        self.assertEqual([a["id"] for a in
                          self.reg.list_assets(status="active")],
                         ["a1", "a3"])
        self.assertEqual([a["id"] for a in
                          self.reg.list_assets(kind="researcher")],
                         ["a1", "a2"])
        self.assertEqual([a["id"] for a in self.reg.list_assets(
            status="active", kind="researcher")], ["a1"])

    def test_update_asset_and_set_status(self):
        self.reg.register("a1", "A One", "tool", _caps(x=0.5),
                          status="standby", now_ms=T0)
        updated = self.reg.update_asset(
            "a1", capabilities=_caps(x=0.9, y=0.4), now_ms=T0 + 1)
        self.assertEqual(updated["capabilities"], _caps(x=0.9, y=0.4))
        self.assertEqual(updated["name"], "A One")  # untouched field kept
        active = self.reg.set_status("a1", "active", now_ms=T0 + 2)
        self.assertEqual(active["status"], "active")
        retired = self.reg.set_status("a1", "retired", now_ms=T0 + 3)
        self.assertEqual(retired["status"], "retired")
        with self.assertRaises(ValueError):
            self.reg.set_status("a1", "deleted")
        with self.assertRaises(ValueError):
            self.reg.update_asset("ghost", name="Ghost")


class TestHealthCircuit(unittest.TestCase):
    def setUp(self):
        self.reg = _registry(self)
        self.reg.register("a1", "A One", "executor", [], status="active",
                          now_ms=T0)

    def test_heartbeat_success_resets_failures(self):
        self.reg.record_heartbeat("a1", ok=False, now_ms=T0 + 1)
        self.reg.record_heartbeat("a1", ok=False, now_ms=T0 + 2)
        asset = self.reg.record_heartbeat("a1", ok=True, now_ms=T0 + 3)
        self.assertEqual(asset["consecutive_failures"], 0)
        self.assertEqual(asset["circuit_state"], "closed")
        self.assertEqual(asset["last_ok_at_ms"], T0 + 3)
        healthy, reason = self.reg.is_healthy("a1", now_ms=T0 + 4)
        self.assertTrue(healthy)
        self.assertEqual(reason, "ok")

    def test_circuit_opens_after_five_failures(self):
        for i in range(4):
            asset = self.reg.record_heartbeat("a1", ok=False,
                                              now_ms=T0 + i)
            self.assertEqual(asset["circuit_state"], "closed")
            self.assertEqual(asset["consecutive_failures"], i + 1)
        asset = self.reg.record_heartbeat("a1", ok=False, now_ms=T0 + 4)
        self.assertEqual(asset["consecutive_failures"], 5)
        self.assertEqual(asset["circuit_state"], "open")
        self.assertIsNotNone(asset["opened_at_ms"])
        healthy, reason = self.reg.is_healthy("a1", now_ms=T0 + 5)
        self.assertFalse(healthy)
        self.assertEqual(reason, "circuit open")

    def test_half_open_after_cooldown_then_probe_success_closes(self):
        for i in range(5):
            self.reg.record_heartbeat("a1", ok=False, now_ms=T0 + i)
        # Still inside the 60 s cooldown: open.
        healthy, _ = self.reg.is_healthy("a1", now_ms=T0 + 59_000)
        self.assertFalse(healthy)
        # Past the cooldown: half-open probe allowed.
        healthy, reason = self.reg.is_healthy("a1", now_ms=T0 + 61_000)
        self.assertTrue(healthy)
        self.assertEqual(reason, "half-open probe")
        self.assertEqual(self.reg.get_asset("a1")["circuit_state"],
                         "half-open")
        # Probe success closes the circuit.
        asset = self.reg.record_heartbeat("a1", ok=True, now_ms=T0 + 62_000)
        self.assertEqual(asset["circuit_state"], "closed")
        self.assertEqual(asset["consecutive_failures"], 0)

    def test_half_open_probe_failure_reopens(self):
        for i in range(5):
            self.reg.record_heartbeat("a1", ok=False, now_ms=T0 + i)
        self.reg.is_healthy("a1", now_ms=T0 + 61_000)  # -> half-open
        asset = self.reg.record_heartbeat("a1", ok=False, now_ms=T0 + 62_000)
        self.assertEqual(asset["circuit_state"], "open")
        self.assertEqual(asset["consecutive_failures"], 6)

    def test_heartbeat_unknown_asset_refused(self):
        with self.assertRaises(ValueError):
            self.reg.record_heartbeat("ghost", ok=True, now_ms=T0)


class TestProfileFit(unittest.TestCase):
    def setUp(self):
        self.reg = _registry(self)
        self.reg.register("a1", "A One", "researcher",
                          _caps(research=0.9, python=0.8), status="active",
                          now_ms=T0)

    def _asset(self):
        return self.reg.get_asset("a1")

    def test_full_match(self):
        result = profiler.profile_fit(self._asset(), [
            {"capability": "research", "min_level": 0.5, "weight": 1.0},
            {"capability": "python", "min_level": 0.5, "weight": 1.0},
        ])
        self.assertFalse(result["hard_fail"])
        self.assertAlmostEqual(result["fit"], 0.85)
        self.assertTrue(all(p["met"] for p in result["per_capability"]))

    def test_partial_match_weighted(self):
        # research met at 0.9 (weight 2), python met at 0.8 (weight 1):
        # (2*0.9 + 1*0.8) / 3 = 0.866...
        result = profiler.profile_fit(self._asset(), [
            {"capability": "research", "min_level": 0.5, "weight": 2.0},
            {"capability": "python", "min_level": 0.5, "weight": 1.0},
        ])
        self.assertFalse(result["hard_fail"])
        self.assertAlmostEqual(result["fit"], round((1.8 + 0.8) / 3.0, 6))

    def test_hard_fail_missing_capability(self):
        result = profiler.profile_fit(self._asset(), [
            {"capability": "research", "min_level": 0.5},
            {"capability": "rust", "min_level": 0.5},
        ])
        self.assertTrue(result["hard_fail"])
        missing = [p for p in result["per_capability"]
                   if p["capability"] == "rust"][0]
        self.assertFalse(missing["met"])
        self.assertIsNone(missing["declared_level"])
        self.assertEqual(missing["contribution"], 0.0)
        # The met capability still contributes, but the asset fails.
        self.assertAlmostEqual(result["fit"], 0.9 / 2.0)

    def test_hard_fail_below_min_level(self):
        result = profiler.profile_fit(self._asset(), [
            {"capability": "python", "min_level": 0.9},
        ])
        self.assertTrue(result["hard_fail"])
        self.assertEqual(result["fit"], 0.0)
        self.assertEqual(
            result["per_capability"][0]["declared_level"], 0.8)

    def test_no_requirements_fits_at_one(self):
        result = profiler.profile_fit(self._asset(), [])
        self.assertFalse(result["hard_fail"])
        self.assertEqual(result["fit"], 1.0)

    def test_invalid_requirement_rejected(self):
        with self.assertRaises(ValueError):
            profiler.profile_fit(self._asset(), [
                {"capability": "research", "min_level": 1.2}])


class TestBestFit(unittest.TestCase):
    def setUp(self):
        self.reg = _registry(self)
        self.reg.register("a-high", "High", "researcher",
                          _caps(research=0.9, python=0.9),
                          cost_value=0.10, cost_unit="usd/call",
                          status="active", now_ms=T0)
        self.reg.register("a-mid", "Mid", "researcher",
                          _caps(research=0.7, python=0.7),
                          cost_value=0.01, cost_unit="usd/call",
                          status="active", now_ms=T0)
        self.reg.register("a-narrow", "Narrow", "researcher",
                          _caps(research=0.95), status="active", now_ms=T0)
        self.reg.register("a-standby", "Standby", "researcher",
                          _caps(research=1.0, python=1.0),
                          status="standby", now_ms=T0)

    def _task(self):
        return {"task_id": "T-1", "requirements": [
            {"capability": "research", "min_level": 0.5, "weight": 1.0},
            {"capability": "python", "min_level": 0.5, "weight": 1.0},
        ]}

    def test_ranking_order_by_fit(self):
        result = profiler.best_fit(self.reg, self._task(), now_ms=T0)
        self.assertEqual(result["decision"], "BEST_FIT")
        self.assertEqual([e["asset_id"] for e in result["ranking"]],
                         ["a-high", "a-mid"])
        self.assertEqual(result["best"]["asset_id"], "a-high")
        self.assertAlmostEqual(result["best"]["fit"], 0.9)
        # a-narrow hard-fails (no python); a-standby is not eligible at
        # all, so it appears in neither the ranking nor the exclusions.
        self.assertEqual(
            {e["asset_id"] for e in result["excluded"]},
            {"a-narrow"})

    def test_ranking_is_by_fit_not_by_xovei_score(self):
        # a-high: fit 0.9, half-open (health 0.5), never called
        # (track 0.5) -> advisory XOVEI ~0.615.
        # a-mid: fit 0.7, closed (health 1.0), perfect track record
        # (1.0 after one success) -> advisory XOVEI ~0.72.
        # The XOVEI advisory score would rank a-mid first; the
        # best-fit ranking must still rank a-high first (fit is the
        # ranking key), proving the XOVEI scorer does not rank here.
        for i in range(5):
            self.reg.record_heartbeat("a-high", ok=False, now_ms=T0 + i)
        self.reg.is_healthy("a-high", now_ms=T0 + 61_000)  # -> half-open
        self.reg.record_heartbeat("a-mid", ok=True, now_ms=T0 + 1)
        result = profiler.best_fit(self.reg, self._task(),
                                   now_ms=T0 + 62_000)
        self.assertEqual(result["decision"], "BEST_FIT")
        self.assertEqual(result["best"]["asset_id"], "a-high")
        advisory = {e["asset_id"]: e["xovei_advisory"]["score"]
                    for e in result["ranking"]}
        self.assertGreater(advisory["a-mid"], advisory["a-high"])
        self.assertIn("assumptions",
                      result["ranking"][0]["xovei_advisory"])

    def test_cost_breaks_fit_ties(self):
        self.reg.register("a-cheap", "Cheap", "researcher",
                          _caps(research=0.9, python=0.9),
                          cost_value=0.01, cost_unit="usd/call",
                          status="active", now_ms=T0)
        result = profiler.best_fit(self.reg, self._task(), now_ms=T0)
        self.assertEqual(result["best"]["asset_id"], "a-cheap")

    def test_abstain_when_no_asset_meets_every_requirement(self):
        result = profiler.best_fit(self.reg, {
            "task_id": "T-2", "requirements": [
                {"capability": "research", "min_level": 0.5},
                {"capability": "rust", "min_level": 0.5},
            ]}, now_ms=T0)
        self.assertEqual(result["decision"], "ABSTAIN")
        self.assertEqual(result["ranking"], [])
        self.assertIsNone(result["best"])
        self.assertIn("no active, healthy asset meets", result["reason"])

    def test_abstain_when_no_active_assets(self):
        for asset in self.reg.list_assets(status="active"):
            self.reg.set_status(asset["id"], "standby", now_ms=T0)
        result = profiler.best_fit(self.reg, self._task(), now_ms=T0)
        self.assertEqual(result["decision"], "ABSTAIN")
        self.assertEqual(result["ranking"], [])

    def test_circuit_open_asset_excluded_from_best_fit(self):
        for i in range(5):
            self.reg.record_heartbeat("a-high", ok=False, now_ms=T0 + i)
        result = profiler.best_fit(self.reg, self._task(), now_ms=T0 + 5)
        self.assertEqual([e["asset_id"] for e in result["ranking"]],
                         ["a-mid"])
        self.assertEqual(result["best"]["asset_id"], "a-mid")
        excluded = {e["asset_id"]: e["reason"]
                    for e in result["excluded"]}
        self.assertIn("circuit open", excluded["a-high"])


class TestTriggers(unittest.TestCase):
    def setUp(self):
        self.reg = _registry(self)
        self.reg.register("meta-muse", "Meta Muse", "researcher",
                          _caps(research=0.9, python=0.8),
                          status="active", now_ms=T0)
        self.reg.register("checker", "Checker", "verifier",
                          _caps(review=0.8), status="active", now_ms=T0)
        self.reg.register("human-1", "Human Reviewer", "verifier",
                          _caps(review=0.9, human_review=0.8),
                          status="active", now_ms=T0)

    def test_task_ready_produces_proposal_with_event_id(self):
        result = triggers.evaluate([{
            "id": "evt-1", "kind": "task_ready",
            "payload": {"task_id": "T-1", "requirements": [
                {"capability": "research", "min_level": 0.5},
                {"capability": "python", "min_level": 0.5}]},
        }], self.reg, now_ms=T0)
        self.assertEqual(result["events_seen"], 1)
        self.assertEqual(len(result["proposals"]), 1)
        self.assertEqual(result["unmatched"], [])
        proposal = result["proposals"][0]
        self.assertEqual(proposal["event_id"], "evt-1")
        self.assertEqual(proposal["event_kind"], "task_ready")
        self.assertEqual(proposal["asset_id"], "meta-muse")
        self.assertEqual(proposal["task_id"], "T-1")
        self.assertEqual(proposal["status"], "proposed")
        # The proposal is stored and retrievable.
        self.assertEqual(self.reg.get_proposal(proposal["id"]), proposal)

    def test_task_ready_abstain_is_unmatched_not_proposal(self):
        result = triggers.evaluate([{
            "id": "evt-2", "kind": "task_ready",
            "payload": {"task_id": "T-2", "requirements": [
                {"capability": "rust", "min_level": 0.5}]},
        }], self.reg, now_ms=T0)
        self.assertEqual(result["proposals"], [])
        self.assertEqual(len(result["unmatched"]), 1)
        self.assertEqual(result["unmatched"][0]["event_id"], "evt-2")

    def test_checkpoint_created_proposes_review_asset(self):
        result = triggers.evaluate([{
            "id": "evt-3", "kind": "checkpoint_created",
            "payload": {"checkpoint_id": "v1.8"},
        }], self.reg, now_ms=T0)
        self.assertEqual(len(result["proposals"]), 1)
        proposal = result["proposals"][0]
        self.assertEqual(proposal["event_id"], "evt-3")
        # human-1 has the higher review level (0.9 vs 0.8).
        self.assertEqual(proposal["asset_id"], "human-1")
        self.assertIn("v1.8", proposal["reason"])

    def test_needs_review_escalated_proposes_human_review_asset(self):
        result = triggers.evaluate([{
            "id": "evt-4", "kind": "needs_review_escalated",
            "payload": {"review_id": "R-1"},
        }], self.reg, now_ms=T0)
        self.assertEqual(len(result["proposals"]), 1)
        self.assertEqual(result["proposals"][0]["asset_id"], "human-1")

    def test_needs_review_escalated_unmatched_without_human_review_asset(self):
        self.reg.set_status("human-1", "retired", now_ms=T0)
        result = triggers.evaluate([{
            "id": "evt-5", "kind": "needs_review_escalated",
            "payload": {"review_id": "R-2"},
        }], self.reg, now_ms=T0)
        self.assertEqual(result["proposals"], [])
        self.assertEqual(len(result["unmatched"]), 1)
        self.assertIn("no human-review asset", result["unmatched"][0]["reason"])

    def test_asset_unhealthy_proposes_same_kind_replacement(self):
        result = triggers.evaluate([{
            "id": "evt-6", "kind": "asset_unhealthy",
            "payload": {"asset_id": "checker"},
        }], self.reg, now_ms=T0)
        self.assertEqual(len(result["proposals"]), 1)
        proposal = result["proposals"][0]
        self.assertEqual(proposal["asset_id"], "human-1")
        self.assertIn("checker", proposal["reason"])

    def test_unknown_kind_is_unmatched(self):
        result = triggers.evaluate([{
            "id": "evt-7", "kind": "something_new",
            "payload": {},
        }], self.reg, now_ms=T0)
        self.assertEqual(result["proposals"], [])
        self.assertEqual(len(result["unmatched"]), 1)
        self.assertIn("no trigger rule", result["unmatched"][0]["reason"])

    def test_rule_table_lists_four_rules(self):
        kinds = [r["event_kind"] for r in triggers.rule_table()]
        self.assertEqual(kinds, ["task_ready", "checkpoint_created",
                                 "needs_review_escalated",
                                 "asset_unhealthy"])


class TestActivation(unittest.TestCase):
    def setUp(self):
        self.reg = _registry(self)
        self.reg.register("meta-muse", "Meta Muse", "researcher",
                          _caps(research=0.9, python=0.8),
                          status="active", now_ms=T0)
        result = triggers.evaluate([{
            "id": "evt-1", "kind": "task_ready",
            "payload": {"task_id": "T-1", "requirements": [
                {"capability": "research", "min_level": 0.5}]},
        }], self.reg, now_ms=T0)
        self.proposal = result["proposals"][0]

    def test_activate_without_proposal_refused(self):
        with self.assertRaises(ValueError) as ctx:
            triggers.activate(self.reg, "no-such-proposal", "roger",
                              now_ms=T0)
        self.assertIn("no proposal", str(ctx.exception))
        self.assertEqual(self.reg.list_activations(), [])

    def test_activate_records_activation_row(self):
        activation = triggers.activate(
            self.reg, self.proposal["id"], "roger", now_ms=T0 + 1)
        self.assertEqual(activation["proposal_id"], self.proposal["id"])
        self.assertEqual(activation["asset_id"], "meta-muse")
        self.assertEqual(activation["task_id"], "T-1")
        self.assertEqual(activation["actor"], "roger")
        self.assertEqual(activation["activated_at_ms"], T0 + 1)
        stored = self.reg.list_activations()
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["id"], activation["id"])
        self.assertEqual(self.reg.get_proposal(self.proposal["id"])["status"],
                         "activated")

    def test_activate_twice_refused(self):
        triggers.activate(self.reg, self.proposal["id"], "roger",
                          now_ms=T0 + 1)
        with self.assertRaises(ValueError) as ctx:
            triggers.activate(self.reg, self.proposal["id"], "roger",
                              now_ms=T0 + 2)
        self.assertIn("already activated", str(ctx.exception))
        self.assertEqual(len(self.reg.list_activations()), 1)

    def test_activate_open_circuit_asset_refused(self):
        for i in range(5):
            self.reg.record_heartbeat("meta-muse", ok=False, now_ms=T0 + i)
        with self.assertRaises(ValueError) as ctx:
            triggers.activate(self.reg, self.proposal["id"], "roger",
                              now_ms=T0 + 5)
        self.assertIn("unhealthy", str(ctx.exception))
        self.assertEqual(self.reg.list_activations(), [])

    def test_activate_retired_asset_refused(self):
        self.reg.set_status("meta-muse", "retired", now_ms=T0)
        with self.assertRaises(ValueError) as ctx:
            triggers.activate(self.reg, self.proposal["id"], "roger",
                              now_ms=T0)
        self.assertIn("retired", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
