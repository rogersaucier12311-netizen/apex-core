"""Shed LoRa/WiFi bridge — authenticated encryption for LoRa payloads.

CORPUS GROUNDING: the Shed Network Resilience Bible (DRV-B005,
L1_DRV_B005.md §C) specifies the LoRa backchannel as "AES-128, 16-byte
key". The SNROS sketch that implemented it is recorded in the same file
as DEFECTIVE: it claimed AES-128-CTR but implemented per-block encryption
with no IV/counter chaining (effectively ECB — the ``iv`` array was
defined but never used), and it claimed HMAC-SHA256 message
authentication which the sketch did not implement at all. This module
is written to NOT repeat either defect:

* AES-128-CTR with a real counter: counter block = NONCE (8 bytes) ||
  block counter (8 bytes big-endian, starting at 0). The nonce is fresh
  per packet (device ``urandom`` / host ``os.urandom``).
* HMAC-SHA256 over header || nonce || ciphertext, truncated to the
  first 16 bytes as the tag. The MAC key is derived from the LoRa key
  as SHA-256(key || b"|shed-bridge-mac") — a separate key from the
  encryption key, so one key compromise mode does not cover both.

Encrypted payload layout: NONCE (8) || CIPHERTEXT (N) || TAG (16).

On the ESP32 this uses ``ucryptolib`` (AES-ECB to encrypt counter
blocks — CTR is built manually so the mode is explicit and auditable)
and ``uhashlib``. On the host (CPython, for the simulation tests) it
falls back to a small pure-Python AES-128 implementation and ``hashlib``.
The two paths are verified against each other by the test suite, and
the AES core is verified against the FIPS-197 test vector.

WHY CTR IS BUILT FROM ECB (external finding): ``ucryptolib`` MODE_CTR
(mode 6) is compile-time optional (MICROPY_PY_UCRYPTOLIB_CTR) and
disabled by default; a MicroPython discussion (2023) concluded CTR
was "not supported yet on the ESP32" in stock builds, with CBC as the
workaround. Building CTR manually from ECB avoids depending on a
build flag that may not be set — ECB is always present. (Using ECB
directly on the payload would be the SNROS defect; using ECB only to
encrypt counter blocks is exactly what CTR is.)
PERFORMANCE NOTE (external finding): in MicroPython practice the
ESP32-S3 does not appear to use AES hardware acceleration (a 2022
measurement: 1000 AES ops ~51 s on S3 vs ~7 s on C3), so the
pure-Python AES fallback would be extremely slow on the Heltec S3
board — ``ucryptolib`` ECB is the path that matters on device, and
the pure-Python AES exists only for the host-side tests.

The 16-byte key itself is NEVER stored here: it lives in config.py as
a placeholder the operator must replace (see config.py). The corpus
already has exposed-credential history for this exact network (E-12
triplicated weak shed password, E-13 plaintext home-WiFi + AP passwords
in a DRV-B015 tar) — do not repeat it.
"""

try:
    import ucryptolib as _cryptolib  # MicroPython
    import uhashlib as _hashlib_mod
    _HAS_HW_CRYPTO = True
except ImportError:  # CPython host / simulation
    import hashlib as _hashlib_mod
    _cryptolib = None
    _HAS_HW_CRYPTO = False

try:
    import urandom as _random  # MicroPython
except ImportError:
    import os as _os_random
    _random = None

NONCE_LEN = 8
TAG_LEN = 16
KEY_LEN = 16


# ---------------------------------------------------------------------------
# Pure-Python AES-128 (encryption only — CTR mode needs only encryption).
# Standard FIPS-197 tables. Used on the host and as a fallback if
# ucryptolib is absent. Verified against the FIPS-197 vector in tests.
# ---------------------------------------------------------------------------

_SBOX = (
    0x63, 0x7c, 0x77, 0x7b, 0xf2, 0x6b, 0x6f, 0xc5, 0x30, 0x01, 0x67, 0x2b,
    0xfe, 0xd7, 0xab, 0x76, 0xca, 0x82, 0xc9, 0x7d, 0xfa, 0x59, 0x47, 0xf0,
    0xad, 0xd4, 0xa2, 0xaf, 0x9c, 0xa4, 0x72, 0xc0, 0xb7, 0xfd, 0x93, 0x26,
    0x36, 0x3f, 0xf7, 0xcc, 0x34, 0xa5, 0xe5, 0xf1, 0x71, 0xd8, 0x31, 0x15,
    0x04, 0xc7, 0x23, 0xc3, 0x18, 0x96, 0x05, 0x9a, 0x07, 0x12, 0x80, 0xe2,
    0xeb, 0x27, 0xb2, 0x75, 0x09, 0x83, 0x2c, 0x1a, 0x1b, 0x6e, 0x5a, 0xa0,
    0x52, 0x3b, 0xd6, 0xb3, 0x29, 0xe3, 0x2f, 0x84, 0x53, 0xd1, 0x00, 0xed,
    0x20, 0xfc, 0xb1, 0x5b, 0x6a, 0xcb, 0xbe, 0x39, 0x4a, 0x4c, 0x58, 0xcf,
    0xd0, 0xef, 0xaa, 0xfb, 0x43, 0x4d, 0x33, 0x85, 0x45, 0xf9, 0x02, 0x7f,
    0x50, 0x3c, 0x9f, 0xa8, 0x51, 0xa3, 0x40, 0x8f, 0x92, 0x9d, 0x38, 0xf5,
    0xbc, 0xb6, 0xda, 0x21, 0x10, 0xff, 0xf3, 0xd2, 0xcd, 0x0c, 0x13, 0xec,
    0x5f, 0x97, 0x44, 0x17, 0xc4, 0xa7, 0x7e, 0x3d, 0x64, 0x5d, 0x19, 0x73,
    0x60, 0x81, 0x4f, 0xdc, 0x22, 0x2a, 0x90, 0x88, 0x46, 0xee, 0xb8, 0x14,
    0xde, 0x5e, 0x0b, 0xdb, 0xe0, 0x32, 0x3a, 0x0a, 0x49, 0x06, 0x24, 0x5c,
    0xc2, 0xd3, 0xac, 0x62, 0x91, 0x95, 0xe4, 0x79, 0xe7, 0xc8, 0x37, 0x6d,
    0x8d, 0xd5, 0x4e, 0xa9, 0x6c, 0x56, 0xf4, 0xea, 0x65, 0x7a, 0xae, 0x08,
    0xba, 0x78, 0x25, 0x2e, 0x1c, 0xa6, 0xb4, 0xc6, 0xe8, 0xdd, 0x74, 0x1f,
    0x4b, 0xbd, 0x8b, 0x8a, 0x70, 0x3e, 0xb5, 0x66, 0x48, 0x03, 0xf6, 0x0e,
    0x61, 0x35, 0x57, 0xb9, 0x86, 0xc1, 0x1d, 0x9e, 0xe1, 0xf8, 0x98, 0x11,
    0x69, 0xd9, 0x8e, 0x94, 0x9b, 0x1e, 0x87, 0xe9, 0xce, 0x55, 0x28, 0xdf,
    0x8c, 0xa1, 0x89, 0x0d, 0xbf, 0xe6, 0x42, 0x68, 0x41, 0x99, 0x2d, 0x0f,
    0xb0, 0x54, 0xbb, 0x16,
)

_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36)


def _xtime(a):
    return ((a << 1) ^ 0x1b) & 0xFF if a & 0x80 else (a << 1) & 0xFF


def _expand_key(key):
    """AES-128 key expansion: 16-byte key -> 11 round keys of 16 bytes."""
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        temp = list(w[i - 1])
        if i % 4 == 0:
            temp = [_SBOX[temp[1]] ^ _RCON[i // 4 - 1],
                    _SBOX[temp[2]], _SBOX[temp[3]], _SBOX[temp[0]]]
        w.append([w[i - 4][j] ^ temp[j] for j in range(4)])
    return [bytes(sum(w[4 * r:4 * r + 4], [])) for r in range(11)]


def _aes128_encrypt_block(key, block):
    """Encrypt one 16-byte block with AES-128 (pure Python)."""
    round_keys = _expand_key(key)
    s = [b ^ round_keys[0][i] for i, b in enumerate(block)]
    for rnd in range(1, 10):
        s = [_SBOX[b] for b in s]
        # ShiftRows (state is column-major: s[col*4+row])
        s = [s[0], s[5], s[10], s[15],
             s[4], s[9], s[14], s[3],
             s[8], s[13], s[2], s[7],
             s[12], s[1], s[6], s[11]]
        # MixColumns
        out = [0] * 16
        for c in range(4):
            a = s[4 * c:4 * c + 4]
            out[4 * c + 0] = _xtime(a[0]) ^ (_xtime(a[1]) ^ a[1]) ^ a[2] ^ a[3]
            out[4 * c + 1] = a[0] ^ _xtime(a[1]) ^ (_xtime(a[2]) ^ a[2]) ^ a[3]
            out[4 * c + 2] = a[0] ^ a[1] ^ _xtime(a[2]) ^ (_xtime(a[3]) ^ a[3])
            out[4 * c + 3] = (_xtime(a[0]) ^ a[0]) ^ a[1] ^ a[2] ^ _xtime(a[3])
        s = [o ^ round_keys[rnd][i] for i, o in enumerate(out)]
    s = [_SBOX[b] for b in s]
    s = [s[0], s[5], s[10], s[15],
         s[4], s[9], s[14], s[3],
         s[8], s[13], s[2], s[7],
         s[12], s[1], s[6], s[11]]
    return bytes(b ^ round_keys[10][i] for i, b in enumerate(s))


def _sha256(data):
    return _hashlib_mod.sha256(data).digest()


def _hmac_sha256(key, data):
    """HMAC-SHA256 implemented directly on the available sha256, so the
    same code runs under uhashlib (MicroPython) and hashlib (CPython)."""
    block = 64
    if len(key) > block:
        key = _sha256(key)
    key = key + b"\x00" * (block - len(key))
    o_pad = bytes(b ^ 0x5c for b in key)
    i_pad = bytes(b ^ 0x36 for b in key)
    return _sha256(o_pad + _sha256(i_pad + data))


def _random_bytes(n):
    if _random is not None:
        return bytes(_random.getrandbits(8) for _ in range(n))
    return _os_random.urandom(n)


class CryptoError(ValueError):
    """Raised when decryption or authentication fails."""


def derive_mac_key(lora_key):
    """Separate MAC key derived from the LoRa key (never reuse the
    encryption key as the MAC key)."""
    if len(lora_key) != KEY_LEN:
        raise CryptoError("LoRa key must be exactly 16 bytes")
    return _sha256(bytes(lora_key) + b"|shed-bridge-mac")


def _keystream_block(key, nonce, counter):
    counter_block = bytes(nonce) + counter.to_bytes(8, "big")
    if _cryptolib is not None:
        cipher = _cryptolib.aes(key, 1)  # 1 = MODE_ECB
        return cipher.encrypt(counter_block)
    return _aes128_encrypt_block(key, counter_block)


def encrypt_payload(lora_key, header, plaintext, nonce=None):
    """Encrypt + authenticate a payload.

    ``header`` is the 9-byte frame header (bound into the tag so a
    tampered seq/src/dst fails authentication). Returns
    NONCE || CIPHERTEXT || TAG(16). ``nonce`` may be supplied by tests;
    on the device it is always fresh random.
    """
    if len(lora_key) != KEY_LEN:
        raise CryptoError("LoRa key must be exactly 16 bytes")
    if nonce is None:
        nonce = _random_bytes(NONCE_LEN)
    if len(nonce) != NONCE_LEN:
        raise CryptoError("nonce must be %d bytes" % NONCE_LEN)
    key = bytes(lora_key)
    cipher = bytearray()
    for i in range(0, len(plaintext), 16):
        block = plaintext[i:i + 16]
        ks = _keystream_block(key, nonce, i // 16)
        cipher += bytes(b ^ ks[j] for j, b in enumerate(block))
    tag = _hmac_sha256(derive_mac_key(key),
                       bytes(header) + bytes(nonce) + bytes(cipher))[:TAG_LEN]
    return bytes(nonce) + bytes(cipher) + tag


def decrypt_payload(lora_key, header, enc_payload):
    """Verify the tag, then decrypt. Raises CryptoError on any failure
    (short payload, bad tag). Returns the plaintext bytes."""
    if len(lora_key) != KEY_LEN:
        raise CryptoError("LoRa key must be exactly 16 bytes")
    if len(enc_payload) < NONCE_LEN + TAG_LEN:
        raise CryptoError("encrypted payload too short")
    nonce = enc_payload[:NONCE_LEN]
    tag = enc_payload[-TAG_LEN:]
    cipher = enc_payload[NONCE_LEN:-TAG_LEN]
    key = bytes(lora_key)
    expect = _hmac_sha256(derive_mac_key(key),
                          bytes(header) + bytes(nonce) + bytes(cipher))[:TAG_LEN]
    if tag != expect:
        raise CryptoError("HMAC tag mismatch — packet rejected")
    plain = bytearray()
    for i in range(0, len(cipher), 16):
        block = cipher[i:i + 16]
        ks = _keystream_block(key, nonce, i // 16)
        plain += bytes(b ^ ks[j] for j, b in enumerate(block))
    return bytes(plain)
