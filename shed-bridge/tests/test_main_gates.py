#!/usr/bin/env python3
"""Tests for firmware/main.py startup gates.

The gate that matters most: a node flashed from the SHIPPED config.py
must refuse to boot, because LORA_KEY is None and ALLOW_PLAINTEXT is
False. Before this test existed, that config came up with a plaintext
LoRa link, printed ``encrypted=False``, and passed every other test.

Run from shed-bridge/::

    python3 -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "firmware"))

import config  # noqa: E402
import main  # noqa: E402

# Reaching hardware after the gates raises one of these on the host.
HARDWARE = (ImportError, AttributeError, NameError, OSError, SystemExit)


class ConfigStub:
    """Stand-in for the config module with only the gate fields."""

    WIFI_PASSWORD = "a-real-wifi-password"
    AP_PASSWORD = "a-real-ap-passphrase"
    ALLOW_PLAINTEXT = False
    AP_FALLBACK_ENABLED = False
    LORA_KEY = None

    def __init__(self, lora_key=None, allow_plaintext=False,
                 wifi_password=None, ap_enabled=False,
                 ap_password="a-real-ap-passphrase"):
        self.LORA_KEY = lora_key
        self.ALLOW_PLAINTEXT = allow_plaintext
        self.AP_FALLBACK_ENABLED = ap_enabled
        self.AP_PASSWORD = ap_password
        if wifi_password is not None:
            self.WIFI_PASSWORD = wifi_password


class GateTests(unittest.TestCase):
    def setUp(self):
        self._real = main.config

    def tearDown(self):
        main.config = self._real

    def boot(self, stub):
        main.config = stub
        # Every case here is expected to stop at a gate; if one leaks
        # through, main() touches hardware and the assertion above the
        # call is what fails, not a silent pass.
        return main.main()


class ShippedConfigTests(GateTests):
    def test_shipped_config_refuses_to_boot(self):
        """The checked-in config.py has no key: boot must fail.

        Gate order decides the message: on the shipped file the WiFi
        placeholder check fires first. The finding is that the node
        never boots into a plaintext link — so also clear the WiFi
        placeholder and assert the plaintext gate is next.
        """
        main.config = config
        self.assertIsNone(config.LORA_KEY)
        self.assertFalse(getattr(config, "ALLOW_PLAINTEXT", False))
        with self.assertRaises(SystemExit) as caught:
            main.main()
        self.assertIn("placeholder", str(caught.exception))

    def test_shipped_key_blocks_once_wifi_is_filled(self):
        stub = ConfigStub(lora_key=config.LORA_KEY,
                          allow_plaintext=getattr(
                              config, "ALLOW_PLAINTEXT", False))
        with self.assertRaises(SystemExit) as caught:
            self.boot(stub)
        self.assertIn("UNENCRYPTED", str(caught.exception))


class KeyTests(GateTests):
    def test_none_key_without_optin_refuses(self):
        with self.assertRaises(SystemExit) as caught:
            self.boot(ConfigStub(lora_key=None, allow_plaintext=False))
        self.assertIn("UNENCRYPTED", str(caught.exception))

    def test_missing_flag_fails_closed(self):
        """An older config.py with no ALLOW_PLAINTEXT must still refuse."""
        stub = ConfigStub(lora_key=None)
        del stub.ALLOW_PLAINTEXT
        with self.assertRaises(SystemExit) as caught:
            self.boot(stub)
        self.assertIn("UNENCRYPTED", str(caught.exception))

    def test_explicit_optin_passes_the_gate(self):
        with self.assertRaises(HARDWARE):
            self.boot(ConfigStub(lora_key=None, allow_plaintext=True))

    def test_wrong_key_length_refused(self):
        with self.assertRaises(SystemExit) as caught:
            self.boot(ConfigStub(lora_key=b"short"))
        self.assertIn("16 bytes", str(caught.exception))

    def test_good_key_passes_the_gate(self):
        with self.assertRaises(HARDWARE):
            self.boot(ConfigStub(lora_key=bytes(range(16))))


class PasswordTests(GateTests):
    def test_placeholder_wifi_refused(self):
        with self.assertRaises(SystemExit) as caught:
            self.boot(ConfigStub(lora_key=bytes(range(16)),
                                 wifi_password="YOUR_HOUSE_WIFI_PASSWORD"))
        self.assertIn("placeholder", str(caught.exception))

    def test_placeholder_ap_refused_when_enabled(self):
        with self.assertRaises(SystemExit) as caught:
            self.boot(ConfigStub(lora_key=bytes(range(16)), ap_enabled=True,
                                 ap_password="CHANGE_ME_STRONG_PASSPHRASE"))
        self.assertIn("AP", str(caught.exception))

    def test_short_ap_passphrase_refused(self):
        with self.assertRaises(SystemExit) as caught:
            self.boot(ConfigStub(lora_key=bytes(range(16)), ap_enabled=True,
                                 ap_password="short"))
        self.assertIn("12", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
