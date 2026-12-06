#!/usr/bin/env python3
"""Tests for host/bridge_host.py source filtering.

The endpoint binds 0.0.0.0, so any host on the LAN could previously
inject records into the operational log. serve() now accepts only the
configured bridge address (audit finding 1.2).

Run from shed-bridge/::

    python3 -m unittest discover -s tests -v
"""

import json
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "host"))

import bridge_host  # noqa: E402


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class SourceFilterTests(unittest.TestCase):
    def test_pure_filter(self):
        bridge = ("127.0.0.1", 49153)
        self.assertTrue(bridge_host._source_allowed(bridge, bridge, False))
        self.assertFalse(bridge_host._source_allowed(
            ("10.0.0.66", 49153), bridge, False))
        self.assertFalse(bridge_host._source_allowed(
            ("127.0.0.1", 9999), bridge, False))
        self.assertTrue(bridge_host._source_allowed(
            ("10.0.0.66", 9999), bridge, True))

    def test_foreign_datagram_is_not_logged(self):
        port = _free_port()
        bridge_port = _free_port()
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "bridge.jsonl"
            t = threading.Thread(
                target=bridge_host.serve,
                args=(port, ("127.0.0.1", bridge_port), str(log)),
                kwargs={"run_seconds": 1.2},
                daemon=True,
            )
            t.start()
            time.sleep(0.3)

            # A sibling socket is NOT the bridge address: drop it.
            foreign = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            foreign.sendto(json.dumps({"kind": "poison"}).encode(),
                           ("127.0.0.1", port))
            foreign.close()
            time.sleep(0.2)
            t.join(timeout=3)

            text = log.read_text() if log.exists() else ""
            self.assertNotIn("poison", text)

    def test_bridge_datagram_is_logged(self):
        port = _free_port()
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "bridge.jsonl"
            # Bind the "bridge" first so its port is known and stable.
            bridge = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            bridge.bind(("127.0.0.1", 0))
            bridge_port = bridge.getsockname()[1]

            t = threading.Thread(
                target=bridge_host.serve,
                args=(port, ("127.0.0.1", bridge_port), str(log)),
                kwargs={"run_seconds": 1.2},
                daemon=True,
            )
            t.start()
            time.sleep(0.3)

            bridge.sendto(json.dumps({"kind": "status", "rssi_dbm": -71}).encode(),
                          ("127.0.0.1", port))
            bridge.close()
            time.sleep(0.2)
            t.join(timeout=3)

            text = log.read_text() if log.exists() else ""
            self.assertIn("status", text)
            self.assertIn("-71", text)


if __name__ == "__main__":
    unittest.main()
