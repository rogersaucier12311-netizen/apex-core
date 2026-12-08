"""Tests for hardware/audit.py.

Fixtures only — no test asserts a live host value. The audit is
designed to run on the Lenovo / phone; this VM's own measurements
are never asserted here.
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from hardware import audit  # noqa: E402


def fixture_measurements(**overrides):
    """A Lenovo-shaped fixture: 16 GB RAM, 6 cores, 120 GB free."""
    base = {
        "host": "LENOVO-AIO",
        "os": "Windows-10-10.0.19045",
        "cpu": "Intel(R) Core(TM) i5-8400T CPU @ 1.70GHz",
        "cpu_cores": 6,
        "memory_gb": 16.0,
        "memory_free_gb": 9.5,
        "volumes": [{"path": "C:\\", "total_gb": 476.0,
                     "free_gb": 120.0}],
        "primary_volume": "C:\\",
        "network": {"interfaces": [{"index": 1, "name": "Ethernet",
                                    "addresses": []}],
                    "host_addresses": ["192.168.1.10"]},
        "python_version": "3.12.0",
        "tools": {"python": True, "git": True, "ollama": False},
        "unavailable": [],
    }
    base.update(overrides)
    return base


class TestDeriveWorkersMax(unittest.TestCase):
    def test_lenovo_shape(self):
        # (16 - 2) / 0.5 = 28 memory-bound; 6 / 0.25 = 24 cpu-bound;
        # cap 16 wins.
        self.assertEqual(audit.derive_workers_max(16.0, 6), 16)

    def test_small_host(self):
        # (4 - 2) / 0.5 = 4; 2 / 0.25 = 8 -> 4.
        self.assertEqual(audit.derive_workers_max(4.0, 2), 4)

    def test_memory_is_binding(self):
        # (3 - 2) / 0.5 = 2; 8 / 0.25 = 32 -> 2.
        self.assertEqual(audit.derive_workers_max(3.0, 8), 2)

    def test_cpu_is_binding(self):
        # (16 - 2) / 0.5 = 28; 1 / 0.25 = 4 -> 4.
        self.assertEqual(audit.derive_workers_max(16.0, 1), 4)

    def test_below_reserve_is_zero(self):
        self.assertEqual(audit.derive_workers_max(1.5, 4), 0)
        self.assertEqual(audit.derive_workers_max(2.0, 4), 0)

    def test_zero_cores_is_zero(self):
        self.assertEqual(audit.derive_workers_max(16.0, 0), 0)

    def test_cap_applies(self):
        # 64 GB / 16 cores would be 124 / 64 without the cap.
        self.assertEqual(audit.derive_workers_max(64.0, 16), 16)

    def test_rule_is_not_a_magic_number(self):
        # The rule constants are the documented ones; changing them
        # must change the result, proving the rule drives the count.
        self.assertEqual(audit.WORKER_MEMORY_GB, 0.5)
        self.assertEqual(audit.WORKER_CPU_SHARE, 0.25)
        self.assertEqual(audit.OS_RESERVE_GB, 2.0)
        self.assertEqual(audit.WORKERS_CAP, 16)
        self.assertIn("workers_max", audit.DERIVATION_RULE)

    def test_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            audit.derive_workers_max(-1.0, 4)
        with self.assertRaises(ValueError):
            audit.derive_workers_max(16.0, -1)
        with self.assertRaises(ValueError):
            audit.derive_workers_max("16", 4)
        with self.assertRaises(ValueError):
            audit.derive_workers_max(16.0, 4.5)


class TestBuildProfile(unittest.TestCase):
    def test_exact_schema_keys_and_types(self):
        profile = audit.build_profile(fixture_measurements())
        self.assertEqual(list(profile.keys()), audit.PROFILE_KEYS)
        self.assertIsInstance(profile["host"], str)
        self.assertIsInstance(profile["os"], str)
        self.assertIsInstance(profile["cpu"], str)
        self.assertIsInstance(profile["cpu_cores"], int)
        self.assertIsInstance(profile["memory_gb"], float)
        self.assertIsInstance(profile["disk_free_gb"], float)
        self.assertIsInstance(profile["workers_max"], int)
        self.assertEqual(profile["worker_cost_estimate"],
                         {"memory_gb": 0.5, "cpu_share": 0.25})
        self.assertEqual(profile["source"], "hardware_audit")
        self.assertIsInstance(profile["notes"], list)
        self.assertTrue(all(isinstance(n, str) for n in profile["notes"]))

    def test_values_come_from_fixture(self):
        profile = audit.build_profile(fixture_measurements())
        self.assertEqual(profile["host"], "LENOVO-AIO")
        self.assertEqual(profile["cpu_cores"], 6)
        self.assertEqual(profile["memory_gb"], 16.0)
        self.assertEqual(profile["disk_free_gb"], 120.0)
        self.assertEqual(profile["workers_max"], 16)

    def test_disk_free_uses_primary_volume(self):
        m = fixture_measurements(volumes=[
            {"path": "C:\\", "total_gb": 476.0, "free_gb": 120.0},
            {"path": "D:\\", "total_gb": 1000.0, "free_gb": 900.0}])
        self.assertEqual(audit.build_profile(m)["disk_free_gb"], 120.0)

    def test_unavailable_measurements_become_notes(self):
        m = fixture_measurements(
            unavailable=["free RAM could not be read"],
            memory_free_gb=None)
        profile = audit.build_profile(m)
        self.assertIn("free RAM could not be read", profile["notes"])

    def test_missing_required_measurement_raises(self):
        # "cpu" is deliberately NOT in this list: the CPU model
        # string is informational only (see
        # test_missing_cpu_model_becomes_unavailable_placeholder).
        for key in ("cpu_cores", "memory_gb", "volumes"):
            m = fixture_measurements()
            m[key] = None
            with self.assertRaises(ValueError, msg=key):
                audit.build_profile(m)

    def test_missing_cpu_model_becomes_unavailable_placeholder(self):
        # Termux/Android may not expose the CPU model string: the
        # profile is still built, with cpu "unavailable" and a note
        # — the audit must not abort for an informational field.
        # Regression test for CK-2E defect 2.
        profile = audit.build_profile(fixture_measurements(cpu=None))
        self.assertEqual(profile["cpu"], audit.CPU_MODEL_UNAVAILABLE)
        self.assertEqual(profile["cpu"], "unavailable")
        self.assertIn("cpu model string could not be read",
                      profile["notes"])
        # The capacity gate still works: cores/RAM/disk are what it
        # needs, and the schema is unchanged (cpu is still a str).
        self.assertEqual(profile["workers_max"], 16)
        self.assertEqual(list(profile.keys()), audit.PROFILE_KEYS)
        self.assertEqual(audit.validate_profile(profile), [])

    def test_missing_cpu_model_note_not_duplicated(self):
        # collect_measurements() already records the unreadable model
        # in "unavailable"; build_profile must not add the note twice.
        m = fixture_measurements(
            cpu=None,
            unavailable=["cpu model string could not be read"])
        profile = audit.build_profile(m)
        self.assertEqual(
            profile["notes"].count("cpu model string could not be read"),
            1)

    def test_termux_cpu_unreadable_still_writes_profile(self):
        # End-to-end Termux case: mocked _read_cpu_model -> None,
        # main() must exit 0 and write a profile with the placeholder.
        import json
        import tempfile
        with mock.patch.object(audit, "_read_cpu_model",
                               return_value=None):
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "hardware_profile.json")
                self.assertEqual(audit.main(["--out", path]), 0)
                with open(path, "r", encoding="utf-8") as fh:
                    profile = json.load(fh)
                self.assertEqual(profile["cpu"], "unavailable")
                self.assertIn("cpu model string could not be read",
                              profile["notes"])
                self.assertEqual(audit.validate_profile(profile), [])

    def test_validate_profile_accepts_good(self):
        self.assertEqual(
            audit.validate_profile(audit.build_profile(
                fixture_measurements())), [])

    def test_validate_profile_rejects_wrong_keys(self):
        profile = audit.build_profile(fixture_measurements())
        profile["extra"] = 1
        errors = audit.validate_profile(profile)
        self.assertTrue(any("keys must be exactly" in e for e in errors))

    def test_validate_profile_rejects_wrong_types(self):
        profile = audit.build_profile(fixture_measurements())
        profile["workers_max"] = "16"
        profile["source"] = "something_else"
        errors = audit.validate_profile(profile)
        self.assertTrue(any("workers_max" in e for e in errors))
        self.assertTrue(any("source" in e for e in errors))

    def test_validate_profile_rejects_bad_timestamp(self):
        profile = audit.build_profile(fixture_measurements())
        profile["generated_at"] = "not-a-date"
        errors = audit.validate_profile(profile)
        self.assertTrue(any("generated_at" in e for e in errors))


class TestCollectMeasurementsShape(unittest.TestCase):
    def test_shape_only_no_live_values_asserted(self):
        # Shape/type checks only: this VM's values are not the Lenovo's.
        m = audit.collect_measurements()
        for key in ("host", "os", "cpu", "cpu_cores", "memory_gb",
                    "memory_free_gb", "volumes", "primary_volume",
                    "network", "python_version", "tools", "unavailable"):
            self.assertIn(key, m)
        self.assertIsInstance(m["volumes"], list)
        self.assertIsInstance(m["tools"], dict)
        self.assertIsInstance(m["unavailable"], list)
        # If the collector could not read something, it must say so
        # rather than inventing a value.
        if m["memory_gb"] is None:
            self.assertIn("total RAM could not be read",
                          m["unavailable"])

    def test_write_profile_round_trip(self):
        import json
        import tempfile
        profile = audit.build_profile(fixture_measurements())
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "hardware_profile.json")
            audit.write_profile(profile, path)
            with open(path, "r", encoding="utf-8") as fh:
                back = json.load(fh)
            self.assertEqual(back, profile)

    def test_write_profile_refuses_invalid(self):
        import tempfile
        profile = audit.build_profile(fixture_measurements())
        profile["workers_max"] = "many"
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "hardware_profile.json")
            with self.assertRaises(ValueError):
                audit.write_profile(profile, path)
            self.assertFalse(os.path.exists(path))


if __name__ == "__main__":
    unittest.main()
