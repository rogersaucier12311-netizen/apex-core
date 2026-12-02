#!/usr/bin/env python3
"""Tests for firmware/framing.py — packet framing.

Stdlib only. Run from shed-bridge/::

    python3 -m unittest discover -s tests -v

Every exact value below is hand-computed from framing.py, so a format
change fails loudly here.
"""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "firmware"))

from framing import (  # noqa: E402
    FLAG_ACK_REQ, FLAG_BROADCAST, FLAG_ENCRYPTED, FLAG_IS_ACK,
    MAX_FRAME, MAX_PAYLOAD, TYPE_ACK, TYPE_DATA, TYPE_PING,
    FrameError, crc16_ccitt, decode_packet, encode_ack, encode_packet,
)


class TestCrc(unittest.TestCase):
    def test_known_vector(self):
        # CRC-16/CCITT-FALSE of ASCII "123456789" is 0x29B1.
        self.assertEqual(crc16_ccitt(b"123456789"), 0x29B1)

    def test_empty(self):
        self.assertEqual(crc16_ccitt(b""), 0xFFFF)

    def test_single_bit_change_changes_crc(self):
        self.assertNotEqual(crc16_ccitt(b"abc"), crc16_ccitt(b"abd"))


class TestEncodeDecode(unittest.TestCase):
    def test_round_trip(self):
        frame = encode_packet(42, 0x01, 0x00, TYPE_DATA, b'{"t": 21.5}')
        pkt = decode_packet(frame)
        self.assertEqual(pkt["seq"], 42)
        self.assertEqual(pkt["src"], 0x01)
        self.assertEqual(pkt["dst"], 0x00)
        self.assertEqual(pkt["type"], TYPE_DATA)
        self.assertEqual(pkt["payload"], b'{"t": 21.5}')
        self.assertFalse(pkt["encrypted"])
        self.assertFalse(pkt["ack_requested"])
        self.assertFalse(pkt["is_ack"])
        self.assertFalse(pkt["broadcast"])

    def test_flags_round_trip(self):
        frame = encode_packet(7, 0x00, 0x01, TYPE_DATA, b"x",
                              flags=FLAG_ACK_REQ | FLAG_ENCRYPTED)
        pkt = decode_packet(frame)
        self.assertTrue(pkt["ack_requested"])
        self.assertTrue(pkt["encrypted"])

    def test_broadcast_flag_set_automatically(self):
        frame = encode_packet(1, 0x01, 0xFF, TYPE_PING, b"")
        pkt = decode_packet(frame)
        self.assertTrue(pkt["broadcast"])
        self.assertEqual(pkt["dst"], 0xFF)

    def test_empty_payload(self):
        pkt = decode_packet(encode_packet(1, 0, 1, TYPE_PING, b""))
        self.assertEqual(pkt["payload"], b"")

    def test_max_payload(self):
        payload = bytes(range(256))[:MAX_PAYLOAD]
        frame = encode_packet(1, 0, 1, TYPE_DATA, payload)
        self.assertEqual(len(frame), MAX_FRAME)
        self.assertEqual(decode_packet(frame)["payload"], payload)

    def test_seq_wraps_at_65535(self):
        pkt = decode_packet(encode_packet(0x10000, 0, 1, TYPE_DATA, b""))
        self.assertEqual(pkt["seq"], 0)

    def test_oversize_payload_rejected(self):
        with self.assertRaises(FrameError):
            encode_packet(1, 0, 1, TYPE_DATA, b"x" * (MAX_PAYLOAD + 1))

    def test_non_bytes_payload_rejected(self):
        with self.assertRaises(FrameError):
            encode_packet(1, 0, 1, TYPE_DATA, "not bytes")


class TestDecodeFailures(unittest.TestCase):
    def test_short_frame(self):
        with self.assertRaises(FrameError):
            decode_packet(b"\xa5\x01")

    def test_bad_magic(self):
        frame = bytearray(encode_packet(1, 0, 1, TYPE_DATA, b"hi"))
        frame[0] = 0xA6
        with self.assertRaises(FrameError):
            decode_packet(bytes(frame))

    def test_bad_version(self):
        frame = bytearray(encode_packet(1, 0, 1, TYPE_DATA, b"hi"))
        frame[1] = 0x02
        with self.assertRaises(FrameError):
            decode_packet(bytes(frame))

    def test_truncated_payload(self):
        frame = encode_packet(1, 0, 1, TYPE_DATA, b"hello")
        with self.assertRaises(FrameError):
            decode_packet(frame[:-2])

    def test_trailing_garbage(self):
        frame = encode_packet(1, 0, 1, TYPE_DATA, b"hello")
        with self.assertRaises(FrameError):
            decode_packet(frame + b"junk")

    def test_single_bit_flip_in_payload_fails_crc(self):
        frame = bytearray(encode_packet(1, 0, 1, TYPE_DATA, b"hello"))
        frame[10] ^= 0x01
        with self.assertRaises(FrameError):
            decode_packet(bytes(frame))

    def test_single_bit_flip_in_crc_fails(self):
        frame = bytearray(encode_packet(1, 0, 1, TYPE_DATA, b"hello"))
        frame[-1] ^= 0x01
        with self.assertRaises(FrameError):
            decode_packet(bytes(frame))


class TestAck(unittest.TestCase):
    def test_ack_round_trip(self):
        frame = encode_ack(9, 0x01, 0x00, acked_seq=42)
        pkt = decode_packet(frame)
        self.assertEqual(pkt["type"], TYPE_ACK)
        self.assertTrue(pkt["is_ack"])
        self.assertEqual(int.from_bytes(pkt["payload"], "big"), 42)


if __name__ == "__main__":
    unittest.main()
