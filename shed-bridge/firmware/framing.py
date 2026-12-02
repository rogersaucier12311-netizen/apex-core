"""Shed LoRa/WiFi bridge — packet framing.

MicroPython-compatible (no imports beyond ``struct``). The same file is
imported by the host-side simulation tests, so it must stay pure Python
with no ``machine``/hardware dependency.

Wire format (THIS FORMAT IS OUR OWN DESIGN — the corpus specifies no LoRa
frame format; SNROS's ``SHED_LORA_MESSENGER.ino`` sketch is described in
L1_DRV_B005.md but its source was not in the workspace to copy):

    Offset  Size  Field
    0       1     MAGIC      0xA5
    1       1     VERSION    0x01
    2       1     FLAGS      bit0 encrypted, bit1 ack-requested,
                             bit2 is-ack, bit3 broadcast
    3       1     TYPE       0x01 data, 0x02 ack, 0x03 ping, 0x04 pong,
                             0x05 config
    4       2     SEQ        uint16 big-endian, per-source sequence
    6       1     SRC        node id (0x00 house, 0x01 shed, ...)
    7       1     DST        node id, 0xFF = broadcast
    8       1     PAYLOAD_LEN  0..200
    9..      N     PAYLOAD    (see crypto.py when FLAGS bit0 is set)
    9+N     2     CRC16-CCITT (0xFFFF init, poly 0x1021) over all
                    preceding bytes

Maximum on-air frame is 211 bytes, inside the SX1262 255-byte buffer.
"""

import struct

MAGIC = 0xA5
VERSION = 0x01

FLAG_ENCRYPTED = 0x01
FLAG_ACK_REQ = 0x02
FLAG_IS_ACK = 0x04
FLAG_BROADCAST = 0x08

TYPE_DATA = 0x01
TYPE_ACK = 0x02
TYPE_PING = 0x03
TYPE_PONG = 0x04
TYPE_CONFIG = 0x05

NODE_HOUSE = 0x00
NODE_SHED = 0x01
DST_BROADCAST = 0xFF

HEADER_LEN = 9
MAX_PAYLOAD = 200
MAX_FRAME = HEADER_LEN + MAX_PAYLOAD + 2

# Well-known payloads (UTF-8 JSON, matching the corpus rule that the ESP32
# node converts sub-GHz packets to local JSON — Perplexity runbook, Oct 16
# 2026: "ESP32 node = wireless edge gateway converting sub-GHz packets
# to local JSON"). The JSON keys below are our own choice.
PAYLOAD_KIND_DATA = "data"      # sensor/telemetry reading
PAYLOAD_KIND_CMD = "cmd"        # command from house to shed
PAYLOAD_KIND_STATUS = "status"  # bridge health/status report


class FrameError(ValueError):
    """Raised when a received byte string is not a valid frame."""


def crc16_ccitt(data):
    """CRC-16/CCITT-FALSE: init 0xFFFF, poly 0x1021, no reflection."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def encode_packet(seq, src, dst, ptype, payload, flags=0):
    """Build one wire frame. ``payload`` is bytes, at most MAX_PAYLOAD."""
    if not isinstance(payload, (bytes, bytearray)):
        raise FrameError("payload must be bytes")
    if len(payload) > MAX_PAYLOAD:
        raise FrameError("payload %d bytes exceeds max %d"
                         % (len(payload), MAX_PAYLOAD))
    if dst == DST_BROADCAST:
        flags |= FLAG_BROADCAST
    header = struct.pack(">BBBBHBBB", MAGIC, VERSION, flags, ptype,
                         seq & 0xFFFF, src & 0xFF, dst & 0xFF,
                         len(payload))
    body = header + bytes(payload)
    return body + struct.pack(">H", crc16_ccitt(body))


def decode_packet(frame):
    """Parse one wire frame. Returns a dict; raises FrameError on any
    defect (short frame, bad magic/version, length mismatch, bad CRC)."""
    if len(frame) < HEADER_LEN + 2:
        raise FrameError("frame too short: %d bytes" % len(frame))
    magic, version, flags, ptype, seq, src, dst, plen = struct.unpack(
        ">BBBBHBBB", frame[:HEADER_LEN])
    if magic != MAGIC:
        raise FrameError("bad magic 0x%02X" % magic)
    if version != VERSION:
        raise FrameError("unsupported version 0x%02X" % version)
    if len(frame) != HEADER_LEN + plen + 2:
        raise FrameError("length mismatch: header says %d payload bytes, "
                         "frame is %d bytes" % (plen, len(frame)))
    payload = frame[HEADER_LEN:HEADER_LEN + plen]
    crc_stored = struct.unpack(">H", frame[HEADER_LEN + plen:])[0]
    crc_actual = crc16_ccitt(frame[:HEADER_LEN + plen])
    if crc_stored != crc_actual:
        raise FrameError("CRC mismatch: stored 0x%04X, computed 0x%04X"
                         % (crc_stored, crc_actual))
    return {
        "flags": flags,
        "type": ptype,
        "seq": seq,
        "src": src,
        "dst": dst,
        "payload": bytes(payload),
        "encrypted": bool(flags & FLAG_ENCRYPTED),
        "ack_requested": bool(flags & FLAG_ACK_REQ),
        "is_ack": bool(flags & FLAG_IS_ACK),
        "broadcast": bool(flags & FLAG_BROADCAST),
    }


def encode_ack(seq, src, dst, acked_seq):
    """An ACK frame: TYPE_ACK with the acknowledged sequence as payload."""
    payload = struct.pack(">H", acked_seq & 0xFFFF)
    return encode_packet(seq, src, dst, TYPE_ACK, payload, flags=FLAG_IS_ACK)
