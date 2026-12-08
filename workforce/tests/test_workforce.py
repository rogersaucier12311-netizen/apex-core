"""Tests for the workforce package (Batch 2, WF2-02, Dec 8, 2026).

Stdlib only. Run from the repo root (``~/workspace/github-apex-core``)::

    python3 -m unittest discover -s workforce/tests -v

Every test uses fresh temporary files (registry DB, hardware
profile), so no test touches the repo's real state. Time is
controlled via ``now_ms`` injection — no test sleeps. The capacity
gate's "now" is the same injected clock, so stale-profile tests are
deterministic.
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
APEX_DIR = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, APEX_DIR)

from workforce import capacity, generator, roles, templates  # noqa: E402
from workforce.registry import WorkerRegistry  # noqa: E402

T0 = 1_700_000_000_000  # fixed epoch ms for deterministic time control


def _iso(ms):
    return datetime.fromtimestamp(ms / 1000.0,
                                  tz=timezone.utc).isoformat()


def _registry(test_case):
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    test_case.addCleanup(os.unlink, tmp.name)
    for suffix in ("-wal", "-shm"):
        test_case.addCleanup(
            lambda p=tmp.name + suffix: os.path.exists(p) and os.unlink(p))
    return WorkerRegistry(tmp.name)


def _profile(test_case, **overrides):
    """A valid hardware profile file, fresh at T0 by default."""
    profile = {
        "host": "lenovo-aio",
        "os": "Windows 10",
        "cpu": "Intel Core i5 (example)",
        "cpu_cores": 4,
        "memory_gb": 16,
        "disk_free_gb": 100,
        "workers_max": 20,
        "worker_cost_estimate": {"memory_gb": 1.0, "cpu_share": 0.25},
        "generated_at": _iso(T0),
        "source": "hardware_audit",
        "notes": [],
    }
    profile.update(overrides)
    tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False,
                                      mode="w", encoding="utf-8")
    json.dump(profile, tmp)
    tmp.close()
    test_case.addCleanup(os.unlink, tmp.name)
    return tmp.name


def _generate_ok(test_case, registry, role_id="W-LOG", reason="test",
                 profile_path=None, now_ms=T0):
    if profile_path is None:
        profile_path = _profile(test_case)
    result = generator.generate_worker(
        role_id, reason, registry, profile_path=profile_path,
        triggered_by="test", now_ms=now_ms)
    test_case.assertEqual(result["decision"], "generated",
                          result.get("reason"))
    return result["worker"]


class TemplateTests(unittest.TestCase):
    def test_all_fourteen_roles_have_templates(self):
        tpls = templates.list_templates()
        self.assertEqual(len(tpls), 14)
        self.assertEqual([t["role_id"] for t in tpls], list(roles.ROLE_IDS))

    def test_template_matches_spec_table(self):
        # Spot-check the spec §2 table: class, lane, must-not-touch.
        expected = {
            "W-GW-HTTP": ("B", "gateway"),
            "W-GW-MCP": ("A", "gateway"),
            "W-GW-SEC": ("B", "gateway"),
            "W-ROUTER": ("B", "routing"),
            "W-TRI": ("A", "research"),
            "W-ACLS": ("A", "research"),
            "W-DEDUP": ("B", "corpus"),
            "W-OCR": ("A", "corpus"),
            "W-FOOTER": ("B", "corpus"),
            "W-CUTOVER": ("A", "store"),
            "W-BOOT": ("B", "continuity"),
            "W-LMARENA": ("A", "research"),
            "W-IP": ("A", "business"),
            "W-LOG": ("A", "continuity"),
        }
        for role_id, (role_class, lane) in expected.items():
            tpl = templates.get_template(role_id)
            self.assertEqual(tpl["role_class"], role_class, role_id)
            self.assertEqual(tpl["lane"], lane, role_id)
            self.assertTrue(tpl["must_not_touch"], role_id)
            self.assertTrue(tpl["capabilities"], role_id)
            self.assertEqual(tpl["status_on_generation"], "standby")
            self.assertEqual(tpl["template_version"],
                             templates.TEMPLATE_VERSION)
            self.assertEqual(tpl["capabilities_source"],
                             "derived from role definition")

    def test_template_is_a_copy_not_the_role_object(self):
        tpl = templates.get_template("W-LOG")
        tpl["must_not_touch"].append("tampered")
        tpl["capabilities"].append({"capability": "x", "level": 1.0})
        fresh = templates.get_template("W-LOG")
        self.assertNotIn("tampered", fresh["must_not_touch"])
        self.assertNotIn("x", [c["capability"]
                               for c in fresh["capabilities"]])

    def test_unknown_role_raises_and_returns_none(self):
        self.assertIsNone(templates.get_template("W-NOPE"))
        with self.assertRaises(ValueError):
            templates.build_template("W-NOPE")

    def test_role_table_has_fourteen_entries(self):
        self.assertEqual(len(roles.list_roles()), 14)
        self.assertEqual(len(set(roles.ROLE_IDS)), 14)


class RegistryTests(unittest.TestCase):
    def test_register_starts_standby_with_provenance(self):
        reg = _registry(self)
        worker = reg.register("W-LOG-001", "W-LOG",
                              templates.TEMPLATE_VERSION,
                              [{"capability": "continuity_logging",
                                "level": 0.7}],
                              "Continuity logging",
                              "batch 2 test", triggered_by="batch-2",
                              now_ms=T0)
        self.assertEqual(worker["status"], "standby")
        self.assertEqual(worker["reason"], "batch 2 test")
        self.assertEqual(worker["triggered_by"], "batch-2")
        self.assertEqual(worker["template_version"],
                         templates.TEMPLATE_VERSION)
        self.assertEqual(reg.schema_version(), "workforce-1")

    def test_register_duplicate_id_refused(self):
        reg = _registry(self)
        reg.register("W-LOG-001", "W-LOG", templates.TEMPLATE_VERSION,
                     [], "Continuity logging", "first", now_ms=T0)
        with self.assertRaises(ValueError):
            reg.register("W-LOG-001", "W-LOG", templates.TEMPLATE_VERSION,
                         [], "Continuity logging", "second", now_ms=T0)

    def test_register_requires_reason(self):
        reg = _registry(self)
        with self.assertRaises(ValueError):
            reg.register("W-LOG-001", "W-LOG", templates.TEMPLATE_VERSION,
                         [], "Continuity logging", "  ", now_ms=T0)

    def test_list_and_get_workers(self):
        reg = _registry(self)
        self.assertIsNone(reg.get_worker("W-LOG-001"))
        _generate_ok(self, reg, "W-LOG")
        _generate_ok(self, reg, "W-TRI")
        self.assertEqual(len(reg.list_workers()), 2)
        self.assertEqual(len(reg.list_workers(role_id="W-LOG")), 1)
        self.assertEqual(len(reg.list_workers(status="standby")), 2)
        self.assertEqual(len(reg.list_workers(status="active")), 0)
        self.assertEqual(reg.get_worker("W-LOG-001")["role_id"], "W-LOG")

    def test_generation_writes_audit_entry(self):
        reg = _registry(self)
        worker = _generate_ok(self, reg, "W-LOG")
        audit = reg.list_audit(worker["id"])
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["action"], "generated")
        self.assertIsNone(audit[0]["old_status"])
        self.assertEqual(audit[0]["new_status"], "standby")

    def test_count_live_workers_excludes_retired(self):
        reg = _registry(self)
        w1 = _generate_ok(self, reg, "W-LOG")
        _generate_ok(self, reg, "W-TRI")
        self.assertEqual(reg.count_live_workers(), 2)
        generator.retire(w1["id"], "no longer needed", reg, now_ms=T0)
        self.assertEqual(reg.count_live_workers(), 1)


class ActivationTests(unittest.TestCase):
    def test_activate_standby_and_deactivate(self):
        reg = _registry(self)
        worker = _generate_ok(self, reg, "W-LOG")
        active = generator.activate(worker["id"], "batch starting", reg,
                                    actor="coordinator", now_ms=T0)
        self.assertEqual(active["status"], "active")
        paused = generator.deactivate(worker["id"], "batch paused", reg,
                                      actor="coordinator", now_ms=T0)
        self.assertEqual(paused["status"], "paused")
        again = generator.activate(worker["id"], "batch resumed", reg,
                                   actor="coordinator", now_ms=T0)
        self.assertEqual(again["status"], "active")

    def test_activate_records_reason_and_audit(self):
        reg = _registry(self)
        worker = _generate_ok(self, reg, "W-LOG")
        generator.activate(worker["id"], "batch starting", reg,
                           actor="coordinator", now_ms=T0)
        audit = reg.list_audit(worker["id"])
        self.assertEqual(len(audit), 2)
        self.assertEqual(audit[1]["action"], "status_change:standby->active")
        self.assertEqual(audit[1]["reason"], "batch starting")
        self.assertEqual(audit[1]["actor"], "coordinator")

    def test_activate_twice_refused(self):
        reg = _registry(self)
        worker = _generate_ok(self, reg, "W-LOG")
        generator.activate(worker["id"], "first", reg, now_ms=T0)
        with self.assertRaises(ValueError):
            generator.activate(worker["id"], "second", reg, now_ms=T0)

    def test_deactivate_non_active_refused(self):
        reg = _registry(self)
        worker = _generate_ok(self, reg, "W-LOG")
        with self.assertRaises(ValueError):
            generator.deactivate(worker["id"], "not active", reg, now_ms=T0)

    def test_retired_worker_never_reactivated(self):
        reg = _registry(self)
        worker = _generate_ok(self, reg, "W-LOG")
        generator.retire(worker["id"], "done", reg, now_ms=T0)
        with self.assertRaises(ValueError):
            generator.activate(worker["id"], "revive", reg, now_ms=T0)
        with self.assertRaises(ValueError):
            generator.deactivate(worker["id"], "revive", reg, now_ms=T0)

    def test_unknown_worker_refused(self):
        reg = _registry(self)
        with self.assertRaises(ValueError):
            generator.activate("W-LOG-999", "x", reg, now_ms=T0)
        with self.assertRaises(ValueError):
            generator.deactivate("W-LOG-999", "x", reg, now_ms=T0)

    def test_status_change_requires_reason(self):
        reg = _registry(self)
        worker = _generate_ok(self, reg, "W-LOG")
        with self.assertRaises(ValueError):
            generator.activate(worker["id"], "", reg, now_ms=T0)


class GenerationTests(unittest.TestCase):
    def test_generate_from_template(self):
        reg = _registry(self)
        result = generator.generate_worker(
            "W-GW-HTTP", "need http worker", reg,
            profile_path=_profile(self), triggered_by="batch-2",
            now_ms=T0)
        self.assertEqual(result["decision"], "generated")
        worker = result["worker"]
        self.assertEqual(worker["id"], "W-GW-HTTP-001")
        self.assertEqual(worker["role_id"], "W-GW-HTTP")
        self.assertEqual(worker["status"], "standby")
        self.assertEqual(worker["reason"], "need http worker")
        self.assertEqual(worker["triggered_by"], "batch-2")
        self.assertEqual(worker["capabilities"],
                         templates.get_template("W-GW-HTTP")["capabilities"])

    def test_sequential_ids_per_role(self):
        reg = _registry(self)
        w1 = _generate_ok(self, reg, "W-LOG")
        w2 = _generate_ok(self, reg, "W-LOG")
        w3 = _generate_ok(self, reg, "W-TRI")
        self.assertEqual((w1["id"], w2["id"], w3["id"]),
                         ("W-LOG-001", "W-LOG-002", "W-TRI-001"))

    def test_unknown_role_raises_no_worker_no_refusal(self):
        reg = _registry(self)
        with self.assertRaises(ValueError):
            generator.generate_worker("W-NOPE", "x", reg,
                                      profile_path=_profile(self),
                                      now_ms=T0)
        self.assertEqual(reg.list_workers(), [])
        self.assertEqual(reg.list_refusals(), [])

    def test_empty_reason_raises(self):
        reg = _registry(self)
        with self.assertRaises(ValueError):
            generator.generate_worker("W-LOG", " ", reg,
                                      profile_path=_profile(self),
                                      now_ms=T0)


class CapacityGateTests(unittest.TestCase):
    def test_absent_profile_refuses_with_no_hardware_profile(self):
        reg = _registry(self)
        result = generator.generate_worker(
            "W-LOG", "need worker", reg,
            profile_path="/tmp/does-not-exist-workforce-profile.json",
            triggered_by="batch-2", now_ms=T0)
        self.assertEqual(result["decision"], "refused")
        self.assertIsNone(result["worker"])
        self.assertEqual(result["reason"], "no hardware profile")
        self.assertEqual(reg.list_workers(), [])
        refusals = reg.list_refusals()
        self.assertEqual(len(refusals), 1)
        self.assertEqual(refusals[0]["role_id"], "W-LOG")
        self.assertEqual(refusals[0]["reason"], "no hardware profile")

    def test_none_profile_path_refuses(self):
        reg = _registry(self)
        result = generator.generate_worker(
            "W-LOG", "need worker", reg, profile_path=None, now_ms=T0)
        self.assertEqual(result["decision"], "refused")
        self.assertEqual(result["reason"], "no hardware profile")

    def test_stale_profile_refuses(self):
        reg = _registry(self)
        stale_at = _iso(T0 - int(8 * 86400 * 1000))  # 8 days old
        result = generator.generate_worker(
            "W-LOG", "need worker", reg,
            profile_path=_profile(self, generated_at=stale_at), now_ms=T0)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("stale hardware profile", result["reason"])
        self.assertEqual(reg.list_workers(), [])

    def test_profile_exactly_seven_days_old_is_allowed(self):
        reg = _registry(self)
        seven_days = _iso(T0 - int(7 * 86400 * 1000))
        result = generator.generate_worker(
            "W-LOG", "need worker", reg,
            profile_path=_profile(self, generated_at=seven_days), now_ms=T0)
        self.assertEqual(result["decision"], "generated", result.get("reason"))

    def test_profile_seven_days_plus_one_second_is_stale(self):
        reg = _registry(self)
        just_over = _iso(T0 - int(7 * 86400 * 1000) - 1000)
        result = generator.generate_worker(
            "W-LOG", "need worker", reg,
            profile_path=_profile(self, generated_at=just_over), now_ms=T0)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("stale hardware profile", result["reason"])

    def test_at_capacity_refuses(self):
        reg = _registry(self)
        profile = _profile(self, workers_max=2)
        _generate_ok(self, reg, "W-LOG", profile_path=profile)
        _generate_ok(self, reg, "W-TRI", profile_path=profile)
        result = generator.generate_worker(
            "W-ACLS", "one more", reg, profile_path=profile, now_ms=T0)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("at capacity", result["reason"])
        self.assertIn("2 live workers, workers_max 2", result["reason"])
        self.assertEqual(len(reg.list_workers()), 2)

    def test_retired_worker_frees_capacity(self):
        reg = _registry(self)
        profile = _profile(self, workers_max=1)
        worker = _generate_ok(self, reg, "W-LOG", profile_path=profile)
        generator.retire(worker["id"], "done", reg, now_ms=T0)
        result = generator.generate_worker(
            "W-TRI", "replacement", reg, profile_path=profile, now_ms=T0)
        self.assertEqual(result["decision"], "generated", result.get("reason"))

    def test_over_memory_cost_refuses(self):
        reg = _registry(self)
        # 16 GB host, 1 worker at 15 GB each: 1 GB remains, needs 15.
        profile = _profile(
            self, memory_gb=16, workers_max=20,
            worker_cost_estimate={"memory_gb": 15.0, "cpu_share": 0.25})
        _generate_ok(self, reg, "W-LOG", profile_path=profile)
        result = generator.generate_worker(
            "W-TRI", "one more", reg, profile_path=profile, now_ms=T0)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("over cost", result["reason"])
        self.assertIn("memory", result["reason"])
        self.assertEqual(len(reg.list_workers()), 1)

    def test_over_cpu_cost_refuses(self):
        reg = _registry(self)
        # 4 cores, 1 worker at 3.5 cpu share each: 0.5 remains, needs 3.5.
        profile = _profile(
            self, cpu_cores=4, workers_max=20,
            worker_cost_estimate={"memory_gb": 1.0, "cpu_share": 3.5})
        _generate_ok(self, reg, "W-LOG", profile_path=profile)
        result = generator.generate_worker(
            "W-TRI", "one more", reg, profile_path=profile, now_ms=T0)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("over cost", result["reason"])
        self.assertIn("CPU", result["reason"])

    def test_exact_fit_is_allowed(self):
        reg = _registry(self)
        # 2 GB host, 1 GB per worker: first fits (1 GB remains, needs 1);
        # second also exactly fits the remaining 1 GB.
        profile = _profile(
            self, memory_gb=2, cpu_cores=4, workers_max=20,
            worker_cost_estimate={"memory_gb": 1.0, "cpu_share": 0.25})
        _generate_ok(self, reg, "W-LOG", profile_path=profile)
        result = generator.generate_worker(
            "W-TRI", "exact fit", reg, profile_path=profile, now_ms=T0)
        self.assertEqual(result["decision"], "generated", result.get("reason"))

    def test_allowed_generation(self):
        reg = _registry(self)
        gate = capacity.check_capacity(_profile(self), reg, now_ms=T0)
        self.assertTrue(gate["allowed"])
        self.assertEqual(gate["live_workers"], 0)
        self.assertEqual(gate["workers_max"], 20)

    def test_malformed_profile_json_refuses(self):
        reg = _registry(self)
        tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False,
                                          mode="w", encoding="utf-8")
        tmp.write("{not json")
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        result = generator.generate_worker(
            "W-LOG", "x", reg, profile_path=tmp.name, now_ms=T0)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("unreadable", result["reason"])

    def test_profile_wrong_source_refuses(self):
        reg = _registry(self)
        result = generator.generate_worker(
            "W-LOG", "x", reg,
            profile_path=_profile(self, source="manual_guess"), now_ms=T0)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("hardware_audit", result["reason"])

    def test_profile_missing_field_refuses(self):
        reg = _registry(self)
        tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False,
                                          mode="w", encoding="utf-8")
        profile = {"host": "x", "os": "y"}  # missing almost everything
        json.dump(profile, tmp)
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        result = generator.generate_worker(
            "W-LOG", "x", reg, profile_path=tmp.name, now_ms=T0)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("missing field", result["reason"])

    def test_profile_bad_generated_at_refuses(self):
        reg = _registry(self)
        result = generator.generate_worker(
            "W-LOG", "x", reg,
            profile_path=_profile(self, generated_at="not-a-date"),
            now_ms=T0)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("generated_at", result["reason"])

    def test_gate_counts_standby_and_paused_not_just_active(self):
        reg = _registry(self)
        profile = _profile(self, workers_max=1)
        _generate_ok(self, reg, "W-LOG", profile_path=profile)
        # The one worker is only standby — still occupies capacity.
        result = generator.generate_worker(
            "W-TRI", "one more", reg, profile_path=profile, now_ms=T0)
        self.assertEqual(result["decision"], "refused")
        self.assertIn("at capacity", result["reason"])


if __name__ == "__main__":
    unittest.main()
