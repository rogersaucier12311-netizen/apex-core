#!/usr/bin/env python3
"""Tests for host/link_budget.py — FSPL, materials, LoRa margin, the
M16/M17 WiFi gate, and time on air / dwell.

Stdlib only. Run from shed-bridge/::

    python3 -m unittest discover -s tests -v

The FSPL values are hand-computed: at 915 MHz and 10 m,
20log10(10) + 20log10(915) - 27.55 = 20 + 59.23 - 27.55 = 51.68 dB.
"""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "host"))

from link_budget import (  # noqa: E402
    dwell_ok, fspl_db, fspl_db_buggy, link_budget, lora_margin,
    time_on_air_ms, wifi_phase2_gate,
)


class TestFspl(unittest.TestCase):
    def test_known_value_10m_915mhz(self):
        self.assertAlmostEqual(fspl_db(10, 915.0), 51.68, places=1)

    def test_doubling_distance_adds_6db(self):
        self.assertAlmostEqual(fspl_db(20, 915.0) - fspl_db(10, 915.0),
                               6.02, places=1)

    def test_2_4ghz_loses_more_than_915mhz(self):
        self.assertGreater(fspl_db(10, 2400.0), fspl_db(10, 915.0))

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            fspl_db(0, 915.0)
        with self.assertRaises(ValueError):
            fspl_db(10, 0)

    def test_buggy_snros_formula_is_60db_high(self):
        # The SNROS defect (L1_DRV_B005.md): constant 32.45 applied to
        # metres instead of -27.55 — exactly 60 dB too high, because
        # 20*log10(1000) = 60. This test pins the defect so it can
        # never silently come back.
        for d in (1, 10, 50, 100):
            self.assertAlmostEqual(fspl_db_buggy(d, 915.0)
                                   - fspl_db(d, 915.0), 60.0, places=6)


class TestLinkBudget(unittest.TestCase):
    def test_open_air_short_link(self):
        b = link_budget(10, 915.0, 17, ["open_air"])
        self.assertAlmostEqual(b["fspl_db"], 51.68, places=1)
        self.assertEqual(b["material_atten_db"], 0)
        self.assertAlmostEqual(b["rx_power_dbm"], 17 - 51.68, places=1)

    def test_metal_siding_costs_25db(self):
        b = link_budget(10, 915.0, 17, ["metal_corrugated_steel"])
        self.assertEqual(b["material_atten_db"], 25)
        self.assertAlmostEqual(b["rx_power_dbm"], 17 - 51.68 - 25,
                               places=1)

    def test_materials_sum(self):
        b = link_budget(10, 915.0, 17, ["wood", "glass"])
        self.assertEqual(b["material_atten_db"], 8)

    def test_unknown_material_rejected(self):
        with self.assertRaises(ValueError):
            link_budget(10, 915.0, 17, ["unobtainium"])


class TestLoraMargin(unittest.TestCase):
    def test_shed_link_closes_with_big_margin(self):
        # 30 m through one metal wall at SF7, 17 dBm TX.
        m = lora_margin(30, 17, 7, ["metal_corrugated_steel"])
        self.assertEqual(m["sf"], 7)
        self.assertEqual(m["rate_kbps"], 5.5)
        self.assertEqual(m["sensitivity_dbm"], -123)
        # rx = 17 - (20log10(30)+59.23-27.55) - 25 = 17 - 61.22 - 25
        self.assertAlmostEqual(m["rx_power_dbm"], -69.22, places=1)
        self.assertAlmostEqual(m["margin_db"], 53.78, places=1)
        self.assertGreater(m["margin_db"], 0)

    def test_higher_sf_buys_margin_at_lower_rate(self):
        m7 = lora_margin(30, 17, 7, ["metal_corrugated_steel"])
        m12 = lora_margin(30, 17, 12, ["metal_corrugated_steel"])
        self.assertGreater(m12["margin_db"], m7["margin_db"])
        self.assertLess(m12["rate_kbps"], m7["rate_kbps"])


class TestWifiGate(unittest.TestCase):
    def test_phase2_gate(self):
        # M16/M17 Phase 2 gate (DRV-B015): stable upstream RSSI
        # better than -75 dBm.
        self.assertTrue(wifi_phase2_gate(-70))
        self.assertTrue(wifi_phase2_gate(-74))
        self.assertFalse(wifi_phase2_gate(-75))
        self.assertFalse(wifi_phase2_gate(-80))
        self.assertFalse(wifi_phase2_gate(None))


class TestTimeOnAir(unittest.TestCase):
    def test_sf7_max_frame_under_dwell(self):
        # Max 211-byte frame at SF7/125 kHz: ~333 ms < 400 ms.
        toa = time_on_air_ms(211, 7, 125)
        self.assertLess(toa, 400.0)
        self.assertAlmostEqual(toa, 333.1, places=0)
        self.assertTrue(dwell_ok(211, 7, 125))

    def test_sf9_max_frame_over_dwell(self):
        # Same frame at SF9/125 kHz: ~1,066 ms > 400 ms. This is why
        # the runbook says: SF9+ means small payloads or 500 kHz.
        toa = time_on_air_ms(211, 9, 125)
        self.assertGreater(toa, 400.0)
        self.assertAlmostEqual(toa, 1066.0, places=0)
        self.assertFalse(dwell_ok(211, 9, 125))

    def test_sf9_small_payload_under_dwell(self):
        self.assertTrue(dwell_ok(50, 9, 125))
        self.assertAlmostEqual(time_on_air_ms(50, 9, 125), 328.7,
                               places=0)

    def test_wider_bandwidth_shortens_airtime(self):
        self.assertLess(time_on_air_ms(211, 9, 500),
                        time_on_air_ms(211, 9, 125))
        self.assertTrue(dwell_ok(211, 9, 500))

    def test_longer_payload_longer_airtime(self):
        self.assertLess(time_on_air_ms(10, 7, 125),
                        time_on_air_ms(100, 7, 125))


if __name__ == "__main__":
    unittest.main()
