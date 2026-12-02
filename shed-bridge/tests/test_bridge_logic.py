#!/usr/bin/env python3
"""Tests for firmware/bridge_logic.py — queue, retry, dedup, failure
modes. Stdlib only; a fake clock drives retries deterministically.

Run from shed-bridge/::

    python3 -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "firmware"))

from bridge_logic import BridgeLogic  # noqa: E402
from framing import (  # noqa: E402
    TYPE_DATA, decode_packet, encode_packet,
)

KEY = bytes(range(16))


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def now(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


class BridgeHarness:
    """A BridgeLogic with its callbacks captured."""

    def __init__(self, node_id=0x01, peer_id=0x00, key=None, **kw):
        self.clock = FakeClock()
        self.bridge = BridgeLogic(node_id, peer_id, lora_key=key,
                                  now=self.clock.now, **kw)
        self.wifi_out = []   # payloads forwarded to WiFi
        self.lora_out = []   # frames handed to the radio
        self.failed = []     # (seq, reason)
        self.events = []     # (name, detail)
        self.bridge.on_wifi_send = self.wifi_out.append
        self.bridge.on_lora_send = self.lora_out.append
        self.bridge.on_failed = lambda s, r: self.failed.append((s, r))
        self.bridge.on_event = lambda n, d: self.events.append((n, d))

    def pump(self, seconds=0.0, step=0.1):
        """Advance the clock, calling tick() as time passes."""
        end = self.clock.t + seconds
        while self.clock.t < end:
            self.bridge.tick()
            self.clock.advance(step)
        self.bridge.tick()


class TestForwardPath(unittest.TestCase):
    def test_wifi_to_lora_queues_and_transmits(self):
        h = BridgeHarness()
        seq = h.bridge.wifi_received(b'{"cmd": "ping"}')
        self.assertIsNotNone(seq)
        self.assertEqual(h.lora_out, [])
        h.bridge.tick()
        self.assertEqual(len(h.lora_out), 1)
        pkt = decode_packet(h.lora_out[0])
        self.assertEqual(pkt["payload"], b'{"cmd": "ping"}')
        self.assertEqual(pkt["src"], 0x01)
        self.assertEqual(pkt["dst"], 0x00)
        self.assertTrue(pkt["ack_requested"])

    def test_lora_to_wifi_forwards_payload(self):
        h = BridgeHarness()
        frame = encode_packet(5, 0x00, 0x01, TYPE_DATA, b'{"t": 21.5}')
        h.bridge.lora_received(frame)
        self.assertEqual(h.wifi_out, [b'{"t": 21.5}'])
        self.assertEqual(h.bridge.counters["wifi_tx"], 1)

    def test_lora_frame_acks_sender(self):
        h = BridgeHarness()
        frame = encode_packet(5, 0x00, 0x01, TYPE_DATA, b"hi",
                              flags=0x02)  # FLAG_ACK_REQ
        h.bridge.lora_received(frame)
        self.assertEqual(len(h.lora_out), 1)
        ack = decode_packet(h.lora_out[0])
        self.assertTrue(ack["is_ack"])
        self.assertEqual(int.from_bytes(ack["payload"], "big"), 5)

    def test_no_ack_when_not_requested(self):
        h = BridgeHarness()
        frame = encode_packet(5, 0x00, 0x01, TYPE_DATA, b"hi")
        h.bridge.lora_received(frame)
        self.assertEqual(h.lora_out, [])
        self.assertEqual(h.wifi_out, [b"hi"])

    def test_ping_gets_pong_not_wifi_forward(self):
        from framing import TYPE_PING, TYPE_PONG
        h = BridgeHarness()
        frame = encode_packet(5, 0x00, 0x01, TYPE_PING, b"ping")
        h.bridge.lora_received(frame)
        self.assertEqual(h.wifi_out, [])
        self.assertEqual(len(h.lora_out), 1)
        self.assertEqual(decode_packet(h.lora_out[0])["type"], TYPE_PONG)

    def test_wrong_destination_ignored(self):
        h = BridgeHarness(node_id=0x01)
        frame = encode_packet(5, 0x00, 0x02, TYPE_DATA, b"not for us")
        h.bridge.lora_received(frame)
        self.assertEqual(h.wifi_out, [])
        self.assertEqual(h.lora_out, [])

    def test_broadcast_accepted(self):
        h = BridgeHarness(node_id=0x01)
        frame = encode_packet(5, 0x00, 0xFF, TYPE_DATA, b"for all")
        h.bridge.lora_received(frame)
        self.assertEqual(h.wifi_out, [b"for all"])


class TestAckRetry(unittest.TestCase):
    def _send_one(self, h):
        h.bridge.wifi_received(b"hello")
        h.bridge.tick()
        self.assertEqual(len(h.lora_out), 1)
        return decode_packet(h.lora_out[0])["seq"]

    def test_ack_clears_inflight(self):
        h = BridgeHarness()
        seq = self._send_one(h)
        from framing import encode_ack
        h.bridge.lora_received(encode_ack(77, 0x00, 0x01, seq))
        self.assertEqual(h.bridge.counters["acked"], 1)
        self.assertIsNone(h.bridge._inflight)
        h.pump(seconds=10)
        self.assertEqual(len(h.lora_out), 1)  # no retry after ACK

    def test_no_ack_retries_then_fails(self):
        h = BridgeHarness(max_attempts=3, backoffs=(1.0, 2.0, 4.0))
        seq = self._send_one(h)
        h.pump(seconds=10)
        # attempt 1 at t=0, retry at t=1, retry at t=3, fail at t=7
        self.assertEqual(len(h.lora_out), 3)
        self.assertEqual(h.bridge.counters["retried"], 2)
        self.assertEqual(h.bridge.counters["failed"], 1)
        self.assertEqual(h.failed, [(seq, "no ack after 3 attempts")])

    def test_late_ack_after_first_retry_stops_retries(self):
        from framing import encode_ack
        h = BridgeHarness(max_attempts=3, backoffs=(1.0, 2.0, 4.0))
        seq = self._send_one(h)
        h.pump(seconds=1.5)  # one retry fires at t=1
        self.assertEqual(len(h.lora_out), 2)
        h.bridge.lora_received(encode_ack(77, 0x00, 0x01, seq))
        h.pump(seconds=10)
        self.assertEqual(len(h.lora_out), 2)  # no further retries
        self.assertEqual(h.bridge.counters["acked"], 1)

    def test_ack_for_unknown_seq_ignored(self):
        from framing import encode_ack
        h = BridgeHarness()
        seq = self._send_one(h)
        h.bridge.lora_received(encode_ack(77, 0x00, 0x01, seq + 99))
        self.assertIsNotNone(h.bridge._inflight)
        self.assertEqual(h.bridge.counters["acked"], 0)

    def test_no_ack_requested_never_retries(self):
        h = BridgeHarness()
        h.bridge.wifi_received(b"fire-and-forget", ack_requested=False)
        h.bridge.tick()
        self.assertEqual(len(h.lora_out), 1)
        h.pump(seconds=10)
        self.assertEqual(len(h.lora_out), 1)
        self.assertEqual(h.bridge.counters["failed"], 0)


class TestDedup(unittest.TestCase):
    def test_duplicate_frame_forwarded_once(self):
        h = BridgeHarness()
        frame = encode_packet(5, 0x00, 0x01, TYPE_DATA, b"once",
                              flags=0x02)
        h.bridge.lora_received(frame)
        h.bridge.lora_received(frame)  # same frame again (retransmit)
        self.assertEqual(h.wifi_out, [b"once"])
        self.assertEqual(h.bridge.counters["lora_rx_dup"], 1)

    def test_duplicate_is_reacked(self):
        h = BridgeHarness()
        frame = encode_packet(5, 0x00, 0x01, TYPE_DATA, b"once",
                              flags=0x02)
        h.bridge.lora_received(frame)
        h.bridge.lora_received(frame)
        acks = [decode_packet(f) for f in h.lora_out]
        self.assertTrue(all(a["is_ack"] for a in acks))
        self.assertEqual(len(acks), 2)

    def test_same_seq_different_src_is_not_a_dup(self):
        h = BridgeHarness()
        h.bridge.lora_received(
            encode_packet(5, 0x00, 0x01, TYPE_DATA, b"from house"))
        h.bridge.lora_received(
            encode_packet(5, 0x02, 0x01, TYPE_DATA, b"from other"))
        self.assertEqual(h.wifi_out, [b"from house", b"from other"])


class TestFailureModes(unittest.TestCase):
    def test_corrupt_frame_counted_not_forwarded(self):
        h = BridgeHarness()
        frame = bytearray(encode_packet(5, 0x00, 0x01, TYPE_DATA, b"hi"))
        frame[10] ^= 0xFF  # corrupt payload -> CRC failure
        h.bridge.lora_received(bytes(frame))
        self.assertEqual(h.wifi_out, [])
        self.assertEqual(h.bridge.counters["lora_rx_bad"], 1)

    def test_garbage_bytes_counted(self):
        h = BridgeHarness()
        h.bridge.lora_received(b"\x00\x01\x02\x03not a frame at all")
        self.assertEqual(h.bridge.counters["lora_rx_bad"], 1)

    def test_oversize_wifi_payload_dropped(self):
        h = BridgeHarness()
        seq = h.bridge.wifi_received(b"x" * 201)
        self.assertIsNone(seq)
        self.assertEqual(h.bridge.counters["dropped_oversize"], 1)
        h.bridge.tick()
        self.assertEqual(h.lora_out, [])

    def test_queue_full_drops_oldest(self):
        h = BridgeHarness(queue_max=2, max_attempts=3)
        # Fill: 1 inflight + 1 queued = full. A third drops the queued.
        h.bridge.wifi_received(b"first")
        h.bridge.tick()  # first -> inflight
        h.bridge.wifi_received(b"second")  # queued
        h.bridge.wifi_received(b"third")   # queue full -> drops "second"
        self.assertEqual(h.bridge.counters["dropped_queue_full"], 1)
        self.assertEqual([i["payload"] for i in h.bridge._outbox],
                         [b"third"])

    def test_status_snapshot(self):
        h = BridgeHarness()
        h.bridge.wifi_received(b"hi")
        st = h.bridge.status()
        self.assertEqual(st["node"], 0x01)
        self.assertEqual(st["queued"], 1)
        self.assertFalse(st["encrypted"])


class TestEncryptedBridge(unittest.TestCase):
    def test_encrypted_round_trip_between_two_bridges(self):
        house = BridgeHarness(node_id=0x00, peer_id=0x01, key=KEY)
        shed = BridgeHarness(node_id=0x01, peer_id=0x00, key=KEY)
        # Shed -> house over "air": shed's radio frames go to house.
        shed.bridge.wifi_received(b'{"t": 21.5}')
        shed.bridge.tick()
        self.assertEqual(len(shed.lora_out), 1)
        frame = shed.lora_out[0]
        pkt = decode_packet(frame)
        self.assertTrue(pkt["encrypted"])
        # The ciphertext must not contain the plaintext.
        self.assertNotIn(b"21.5", frame)
        house.bridge.lora_received(frame)
        self.assertEqual(house.wifi_out, [b'{"t": 21.5}'])

    def test_tampered_encrypted_frame_rejected(self):
        import struct
        from framing import crc16_ccitt
        house = BridgeHarness(node_id=0x00, peer_id=0x01, key=KEY)
        shed = BridgeHarness(node_id=0x01, peer_id=0x00, key=KEY)
        shed.bridge.wifi_received(b"secret")
        shed.bridge.tick()
        frame = bytearray(shed.lora_out[0])
        frame[15] ^= 0x01  # flip a bit inside the encrypted payload
        # Repair the frame CRC so the tamper reaches the HMAC layer
        # (otherwise framing CRC catches it first — that is tested
        # separately in TestFailureModes).
        frame[-2:] = struct.pack(
            ">H", crc16_ccitt(bytes(frame[:-2])))
        house.bridge.lora_received(bytes(frame))
        self.assertEqual(house.wifi_out, [])
        self.assertEqual(house.bridge.counters["lora_rx_auth_fail"], 1)

    def test_encrypted_frame_without_key_rejected(self):
        house = BridgeHarness(node_id=0x00, peer_id=0x01, key=None)
        shed = BridgeHarness(node_id=0x01, peer_id=0x00, key=KEY)
        shed.bridge.wifi_received(b"secret")
        shed.bridge.tick()
        house.bridge.lora_received(shed.lora_out[0])
        self.assertEqual(house.wifi_out, [])
        self.assertEqual(house.bridge.counters["lora_rx_auth_fail"], 1)


if __name__ == "__main__":
    unittest.main()
