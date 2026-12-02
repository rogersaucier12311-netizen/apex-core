"""Shed LoRa/WiFi bridge — hardware-independent bridge logic.

This module holds every decision the bridge makes, with no radio, WiFi,
or MicroPython dependency, so the host-side simulation tests can drive
it exactly as ``main.py`` does on the device.

Direction of travel (corpus: the ESP32 node is "a wireless edge gateway
converting sub-GHz packets to local JSON", Perplexity runbook Oct 16
2026; LoRa backchannel is Option E in the Shed Network Resilience
Bible, DRV-B005 — the fallback behind the NAT-router / cantenna /
SOCKS paths):

* Shed -> house: a LoRa frame arrives, is decrypted/verified, decoded
  to JSON and handed to ``on_wifi_send`` (UDP to the house host).
* House -> shed: JSON arrives from the house host, is encoded as a
  LoRa frame and queued for transmit; an ACK is awaited and the frame
  is retried on timeout.

OUR OWN DESIGN DECISIONS (not in the corpus — the corpus specifies no
queue, retry, or dedup behaviour; M16/M17 specify only RSSI gates and
test names):
* Outbound queue is bounded (default 16). When full, the OLDEST
  queued packet is dropped and ``dropped_queue_full`` counts it — a
  bridge must keep moving, not wedge on a stale packet.
* ACK + retry: up to 3 attempts, backoff 1s / 2s / 4s. After the last
  attempt the packet is reported failed (``on_failed``) and dropped.
* Dedup: the last 32 (src, seq) pairs are remembered; a repeated frame
  is ACKed again (the sender may have missed the first ACK) but is not
  forwarded twice.
* Sequence numbers are per-node, uint16, wrapping at 65535.
* Time is injected (``now`` callable returning seconds) so tests can
  drive retries deterministically without sleeping.
"""

from framing import (
    FLAG_ACK_REQ, FLAG_ENCRYPTED, FLAG_IS_ACK, TYPE_ACK, TYPE_DATA,
    TYPE_PING, TYPE_PONG, decode_packet, encode_ack, encode_packet,
)
from crypto import CryptoError, decrypt_payload, encrypt_payload

DEFAULT_QUEUE_MAX = 16
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFFS = (1.0, 2.0, 4.0)  # seconds before attempts 2, 3, 4...
DEFAULT_DEDUP_WINDOW = 32


class BridgeLogic:
    """One bridge node. ``node_id`` is this node's id; ``peer_id`` is
    the other end of the LoRa link. Callbacks:

    * ``on_wifi_send(payload_bytes)`` — a verified LoRa payload is
      ready for the house host (JSON bytes).
    * ``on_lora_send(frame_bytes)`` — a frame must go out on the radio.
    * ``on_failed(seq, reason)`` — a queued packet exhausted retries.
    * ``on_event(name, detail)`` — counters / diagnostics (optional).
    """

    def __init__(self, node_id, peer_id, lora_key=None, now=None,
                 queue_max=DEFAULT_QUEUE_MAX,
                 max_attempts=DEFAULT_MAX_ATTEMPTS,
                 backoffs=DEFAULT_BACKOFFS,
                 dedup_window=DEFAULT_DEDUP_WINDOW):
        self.node_id = node_id
        self.peer_id = peer_id
        self.lora_key = bytes(lora_key) if lora_key else None
        self._now = now if now is not None else _default_now
        self.queue_max = queue_max
        self.max_attempts = max_attempts
        self.backoffs = backoffs
        self.dedup_window = dedup_window

        self._seq = 0
        self._outbox = []          # queued dicts awaiting transmit/ACK
        self._inflight = None      # dict currently awaiting ACK
        self._seen = []            # recent (src, seq) pairs, oldest first
        self.counters = {
            "lora_rx": 0, "lora_rx_bad": 0, "lora_rx_dup": 0,
            "lora_rx_auth_fail": 0, "wifi_rx": 0, "wifi_tx": 0,
            "lora_tx": 0, "acked": 0, "retried": 0, "failed": 0,
            "dropped_queue_full": 0, "dropped_oversize": 0,
        }
        self.on_wifi_send = None
        self.on_lora_send = None
        self.on_failed = None
        self.on_event = None

    # -- helpers ---------------------------------------------------------
    def _emit(self, name, detail=None):
        if self.on_event is not None:
            self.on_event(name, detail)

    def _next_seq(self):
        self._seq = (self._seq + 1) & 0xFFFF
        return self._seq

    def _remember(self, src, seq):
        key = (src, seq)
        if key in self._seen:
            return True
        self._seen.append(key)
        if len(self._seen) > self.dedup_window:
            self._seen.pop(0)
        return False

    # -- house -> shed: JSON in from WiFi, LoRa frame out ---------------
    def wifi_received(self, payload, ack_requested=True):
        """Called when a JSON payload arrives from the house host over
        WiFi/UDP. Queues it for LoRa transmit. Returns the assigned
        sequence number, or None if the payload was dropped."""
        if not isinstance(payload, (bytes, bytearray)):
            payload = str(payload).encode("utf-8")
        if len(payload) > 200:
            # Encrypted payloads grow by NONCE(8)+TAG(16); refuse early
            # rather than building a frame the radio cannot send.
            self.counters["dropped_oversize"] += 1
            self._emit("dropped_oversize", len(payload))
            return None
        self.counters["wifi_rx"] += 1
        flags = FLAG_ACK_REQ if ack_requested else 0
        # Assign the sequence FIRST, then encrypt with the REAL header:
        # the HMAC in crypto.py is bound to the 9-byte header (seq, src,
        # dst, payload length), so a placeholder header would be a
        # defect of the same kind as the SNROS ECB bug. The encrypted
        # length is known up front (plaintext + NONCE 8 + TAG 16).
        seq = self._next_seq()
        wire_payload = bytes(payload)
        if self.lora_key is not None:
            enc_len = len(wire_payload) + 8 + 16
            if enc_len > 200:
                self.counters["dropped_oversize"] += 1
                self._emit("dropped_oversize", enc_len)
                return None
            header = _header_for(seq, self.node_id, self.peer_id,
                                 flags | FLAG_ENCRYPTED, TYPE_DATA, enc_len)
            wire_payload = encrypt_payload(self.lora_key, header,
                                           wire_payload)
            flags |= FLAG_ENCRYPTED
        item = {"seq": seq, "payload": wire_payload, "flags": flags,
                "attempts": 0, "next_try": self._now(), "dst": self.peer_id}
        if len(self._outbox) + (1 if self._inflight else 0) >= self.queue_max:
            dropped = self._outbox.pop(0) if self._outbox else None
            if dropped is None and self._inflight is not None:
                # Queue is full of the single inflight packet: drop the
                # new one instead of killing a packet already on air.
                self.counters["dropped_queue_full"] += 1
                self._emit("dropped_queue_full", seq)
                return None
            self.counters["dropped_queue_full"] += 1
            self._emit("dropped_queue_full", dropped["seq"])
        self._outbox.append(item)
        return seq

    # -- shed -> house: LoRa frame in, JSON out over WiFi ---------------
    def lora_received(self, frame):
        """Called when a raw frame arrives from the radio. Verifies,
        decrypts, dedups, ACKs, and forwards the payload to WiFi."""
        self.counters["lora_rx"] += 1
        try:
            pkt = decode_packet(frame)
        except Exception as exc:  # FrameError — corrupt/garbage on air
            self.counters["lora_rx_bad"] += 1
            self._emit("lora_rx_bad", str(exc))
            return
        if pkt["dst"] not in (self.node_id, 0xFF):
            return  # not for us; ignore silently
        if pkt["is_ack"] or pkt["type"] == TYPE_ACK:
            self._handle_ack(pkt)
            return
        if self._remember(pkt["src"], pkt["seq"]):
            self.counters["lora_rx_dup"] += 1
            # Re-ACK: the sender probably missed our first ACK.
            if pkt["ack_requested"]:
                self._send_ack(pkt)
            return
        payload = pkt["payload"]
        if pkt["encrypted"]:
            if self.lora_key is None:
                self.counters["lora_rx_auth_fail"] += 1
                self._emit("lora_rx_auth_fail", "no key configured")
                return
            try:
                payload = decrypt_payload(
                    self.lora_key, frame[:9], payload)
            except CryptoError as exc:
                self.counters["lora_rx_auth_fail"] += 1
                self._emit("lora_rx_auth_fail", str(exc))
                return
        if pkt["ack_requested"]:
            self._send_ack(pkt)
        if pkt["type"] == TYPE_PING:
            self._send_pong(pkt)
            return
        if self.on_wifi_send is not None:
            self.on_wifi_send(bytes(payload))
            self.counters["wifi_tx"] += 1

    def _send_ack(self, pkt):
        ack = encode_ack(self._next_seq(), self.node_id, pkt["src"],
                         pkt["seq"])
        self.counters["lora_tx"] += 1
        if self.on_lora_send is not None:
            self.on_lora_send(ack)

    def _send_pong(self, pkt):
        pong = encode_packet(self._next_seq(), self.node_id, pkt["src"],
                             TYPE_PONG, pkt["payload"])
        self.counters["lora_tx"] += 1
        if self.on_lora_send is not None:
            self.on_lora_send(pong)

    def _handle_ack(self, pkt):
        if len(pkt["payload"]) != 2:
            return
        acked = (pkt["payload"][0] << 8) | pkt["payload"][1]
        if self._inflight is not None and \
                self._inflight["seq"] == acked:
            self.counters["acked"] += 1
            self._emit("acked", acked)
            self._inflight = None

    # -- transmit pump: called on a timer from main.py -------------------
    def tick(self):
        """Send the next queued packet, or retry the inflight one when
        its backoff has expired. Call frequently (e.g. every 100 ms)."""
        now = self._now()
        if self._inflight is not None:
            item = self._inflight
            if now >= item["next_try"]:
                if item["attempts"] >= self.max_attempts:
                    self.counters["failed"] += 1
                    self._emit("failed", item["seq"])
                    if self.on_failed is not None:
                        self.on_failed(item["seq"], "no ack after %d "
                                       "attempts" % self.max_attempts)
                    self._inflight = None
                else:
                    self._transmit(item)
            return
        if self._outbox:
            item = self._outbox.pop(0)
            if item["flags"] & FLAG_ACK_REQ:
                self._inflight = item
            self._transmit(item)

    def _transmit(self, item):
        item["attempts"] += 1
        if item["attempts"] > 1:
            self.counters["retried"] += 1
        frame = encode_packet(item["seq"], self.node_id, item["dst"],
                             TYPE_DATA, item["payload"], flags=item["flags"])
        self.counters["lora_tx"] += 1
        if self.on_lora_send is not None:
            self.on_lora_send(frame)
        if item["flags"] & FLAG_ACK_REQ:
            backoff = self.backoffs[min(item["attempts"] - 1,
                                        len(self.backoffs) - 1)]
            item["next_try"] = self._now() + backoff

    # -- introspection ----------------------------------------------------
    def status(self):
        """JSON-friendly health snapshot (what main.py reports over WiFi
        and what the host logs)."""
        return {
            "node": self.node_id,
            "peer": self.peer_id,
            "queued": len(self._outbox),
            "inflight": self._inflight["seq"]
            if self._inflight else None,
            "encrypted": self.lora_key is not None,
            "counters": dict(self.counters),
        }


def _header_for(seq, src, dst, flags, ptype, plen):
    import struct as _struct
    return _struct.pack(">BBBBHBBB", 0xA5, 0x01, flags, ptype,
                        seq & 0xFFFF, src & 0xFF, dst & 0xFF, plen)


def _default_now():
    try:
        import time
        return time.time()
    except ImportError:
        import utime as time
        return time.time()
