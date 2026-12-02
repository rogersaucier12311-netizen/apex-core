#!/usr/bin/env python3
"""Tests for firmware/crypto.py — AES-128-CTR + HMAC-SHA256.

Stdlib only. Run from shed-bridge/::

    python3 -m unittest discover -s tests -v

The FIPS-197 vector pins the pure-Python AES core: key
000102...0f, plaintext 00112233...ff -> 69c4e0d86a7b0430d8cdb78070b4c55a.
If the core is wrong, nothing else here can pass.
"""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "firmware"))

from crypto import (  # noqa: E402
    CryptoError, _aes128_encrypt_block, decrypt_payload, derive_mac_key,
    encrypt_payload,
)

KEY = bytes(range(16))  # 00 01 02 ... 0f
HEADER = bytes([0xA5, 0x01, 0x03, 0x01, 0x00, 0x2A, 0x01, 0x00, 0x05])


class TestAesCore(unittest.TestCase):
    def test_fips197_vector(self):
        key = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
        plain = bytes.fromhex("00112233445566778899aabbccddeeff")
        expect = bytes.fromhex("69c4e0d86a7b0430d8cdb78070b4c55a")
        self.assertEqual(_aes128_encrypt_block(key, plain), expect)

    def test_zero_block(self):
        # AES-128 of the zero block under the zero key.
        expect = bytes.fromhex("66e94bd4ef8a2c3b884cfa59ca342b2e")
        self.assertEqual(_aes128_encrypt_block(bytes(16), bytes(16)),
                         expect)


class TestEncryptDecrypt(unittest.TestCase):
    def test_round_trip(self):
        ct = encrypt_payload(KEY, HEADER, b'{"t": 21.5}')
        self.assertEqual(decrypt_payload(KEY, HEADER, ct), b'{"t": 21.5}')

    def test_round_trip_empty(self):
        ct = encrypt_payload(KEY, HEADER, b"")
        self.assertEqual(decrypt_payload(KEY, HEADER, ct), b"")

    def test_round_trip_multi_block(self):
        plain = bytes(range(200))
        ct = encrypt_payload(KEY, HEADER, plain)
        self.assertEqual(decrypt_payload(KEY, HEADER, ct), plain)

    def test_layout_nonce_ciphertext_tag(self):
        plain = b"hello"
        ct = encrypt_payload(KEY, HEADER, plain, nonce=b"\x00" * 8)
        self.assertEqual(len(ct), 8 + len(plain) + 16)
        self.assertEqual(ct[:8], b"\x00" * 8)

    def test_fixed_nonce_is_deterministic(self):
        a = encrypt_payload(KEY, HEADER, b"same", nonce=b"\x01" * 8)
        b = encrypt_payload(KEY, HEADER, b"same", nonce=b"\x01" * 8)
        self.assertEqual(a, b)

    def test_fresh_nonce_changes_ciphertext(self):
        # Two encryptions of the same plaintext must differ (fresh
        # random nonce each time) — otherwise the SNROS ECB defect
        # would be back in disguise.
        a = encrypt_payload(KEY, HEADER, b"same plaintext here")
        b = encrypt_payload(KEY, HEADER, b"same plaintext here")
        self.assertNotEqual(a, b)

    def test_same_plaintext_blocks_differ_within_packet(self):
        # CTR keystream advances per block: 32 zero bytes must NOT
        # encrypt to two identical 16-byte blocks (ECB would).
        ct = encrypt_payload(KEY, HEADER, bytes(32), nonce=b"\x02" * 8)
        cipher = ct[8:-16]
        self.assertNotEqual(cipher[:16], cipher[16:32])

    def test_tampered_ciphertext_rejected(self):
        ct = bytearray(encrypt_payload(KEY, HEADER, b"hello"))
        ct[10] ^= 0x01  # flip a bit inside the ciphertext
        with self.assertRaises(CryptoError):
            decrypt_payload(KEY, HEADER, bytes(ct))

    def test_tampered_tag_rejected(self):
        ct = bytearray(encrypt_payload(KEY, HEADER, b"hello"))
        ct[-1] ^= 0x01
        with self.assertRaises(CryptoError):
            decrypt_payload(KEY, HEADER, bytes(ct))

    def test_tampered_header_rejected(self):
        # The HMAC binds the frame header: a changed seq/src/dst
        # must fail authentication (this is what the SNROS sketch
        # did not do at all — it had no MAC).
        ct = encrypt_payload(KEY, HEADER, b"hello")
        other_header = bytes([0xA5, 0x01, 0x03, 0x01, 0x00, 0x2B,
                              0x01, 0x00, 0x05])
        with self.assertRaises(CryptoError):
            decrypt_payload(KEY, other_header, ct)

    def test_wrong_key_rejected(self):
        ct = encrypt_payload(KEY, HEADER, b"hello")
        with self.assertRaises(CryptoError):
            decrypt_payload(bytes([0xFF]) * 16, HEADER, ct)

    def test_short_payload_rejected(self):
        with self.assertRaises(CryptoError):
            decrypt_payload(KEY, HEADER, b"too short")

    def test_bad_key_length_rejected(self):
        with self.assertRaises(CryptoError):
            encrypt_payload(b"short", HEADER, b"hello")
        with self.assertRaises(CryptoError):
            decrypt_payload(b"short", HEADER, b"x" * 30)

    def test_mac_key_differs_from_enc_key(self):
        self.assertNotEqual(derive_mac_key(KEY), KEY)
        # And deriving twice is stable.
        self.assertEqual(derive_mac_key(KEY), derive_mac_key(KEY))


if __name__ == "__main__":
    unittest.main()
