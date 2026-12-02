#!/usr/bin/env python3
"""End-to-end simulation: two BridgeLogic nodes (house + shed) joined
by a virtual LoRa channel with configurable loss, duplication, and
delay. No hardware involved — this is the closest the host can get to
a real two-node run.

Stdlib only. Run from shed-bridge/::

    python3 -m unittest discover -s tests -v
"""

import random
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "firmware"))

from bridge_logic import BridgeLogic  # noqa: E402
from framing import decode_packet  # noqa: E402

KEY = bytes(range(16))


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t


class VirtualAir:
    """In-memory stand-in for the LoRa channel.

    ``loss`` is the probability a frame is dropped; ``duplicate`` the
    probability it is delivered twice; ``delay`` the delivery latency
    in seconds. Deterministic given ``seed``.
    """

    def __init__(self, loss=0.0, duplicate=0.0, delay=0.05, seed=1,
                 drop_every=0, duplicate_every=0):
        self.loss = loss
        self.duplicate = duplicate
        self.delay = delay
        self.rng = random.Random(seed)
        self.drop_every = drop_every  # deterministic: drop every Nth
        self.duplicate_every = duplicate_every  # deliver every Nth twice
        self._queue = []  # (deliver_at, target_node, frame)
        self.sent = 0
        self.dropped = 0
        self.duplicated = 0

    def transmit(self, target, frame, now):
        self.sent += 1
        if self.drop_every and self.sent % self.drop_every == 0:
            self.dropped += 1
            return
        if self.rng.random() < self.loss:
            self.dropped += 1
            return
        self._queue.append((now + self.delay, target, frame))
        if (self.duplicate_every and self.sent % self.duplicate_every == 0) \
                or self.rng.random() < self.duplicate:
            self.duplicated += 1
            self._queue.append((now + self.delay + 0.02, target, frame))

    def deliver(self, now):
        due = [q for q in self._queue if q[0] <= now]
        self._queue = [q for q in self._queue if q[0] > now]
        return due


class TwoNodeSim:
    """House node <-> shed node over a VirtualAir."""

    def __init__(self, key=None, loss=0.0, duplicate=0.0, seed=1,
                 drop_every=0, duplicate_every=0, queue_max=16,
                 max_attempts=3):
        self.clock = FakeClock()
        self.air = VirtualAir(loss=loss, duplicate=duplicate, seed=seed,
                              drop_every=drop_every,
                              duplicate_every=duplicate_every)
        self.house_wifi = []  # JSON delivered to the house host
        self.shed_wifi = []   # JSON delivered to the shed side
        self.house = BridgeLogic(0x00, 0x01, lora_key=key,
                                 now=self.clock.now,
                                 queue_max=queue_max,
                                 max_attempts=max_attempts)
        self.shed = BridgeLogic(0x01, 0x00, lora_key=key,
                                now=self.clock.now,
                                queue_max=queue_max,
                                max_attempts=max_attempts)
        self.house.on_wifi_send = self.house_wifi.append
        self.shed.on_wifi_send = self.shed_wifi.append
        self.house.on_lora_send = lambda f: self.air.transmit(
            self.shed, f, self.clock.now())
        self.shed.on_lora_send = lambda f: self.air.transmit(
            self.house, f, self.clock.now())

    def step(self, dt=0.05):
        self.clock.t += dt
        self.house.tick()
        self.shed.tick()
        for _when, target, frame in self.air.deliver(self.clock.now()):
            target.lora_received(frame)

    def run(self, seconds, dt=0.05):
        steps = int(seconds / dt)
        for _ in range(steps):
            self.step(dt)


class TestTwoNodeDelivery(unittest.TestCase):
    def test_clean_channel_both_directions(self):
        sim = TwoNodeSim()
        sim.shed.wifi_received(b'{"sensor": "temp", "v": 21.5}')
        sim.house.wifi_received(b'{"cmd": "ping"}')
        sim.run(2)
        self.assertEqual(sim.house_wifi, [b'{"sensor": "temp", "v": 21.5}'])
        self.assertEqual(sim.shed_wifi, [b'{"cmd": "ping"}'])
        self.assertEqual(sim.house.counters["failed"], 0)
        self.assertEqual(sim.shed.counters["failed"], 0)

    def test_lossy_channel_still_delivers_via_retry(self):
        # Deterministic loss: every 3rd frame on the air is dropped.
        # Retries (1s/2s/4s backoff) must get all 5 packets through
        # inside 30 simulated seconds; without retry, 1 in 3 would
        # be lost. Deterministic on purpose — a random-loss version
        # of this test would be flaky by construction.
        sim = TwoNodeSim(drop_every=3)
        for i in range(5):
            sim.shed.wifi_received(('{"reading": %d}' % i).encode())
        sim.run(30)
        self.assertEqual(len(sim.house_wifi), 5)
        self.assertEqual(sim.shed.counters["failed"], 0)
        self.assertGreater(sim.shed.counters["retried"], 0)
        self.assertGreater(sim.air.dropped, 0)

    def test_heavy_loss_reports_failures_honestly(self):
        # 90% loss: some packets will exhaust retries. The bridge
        # must REPORT them failed, not pretend they arrived.
        sim = TwoNodeSim(loss=0.9, seed=3)
        for i in range(5):
            sim.shed.wifi_received(('{"reading": %d}' % i).encode())
        sim.run(30)
        self.assertGreater(sim.shed.counters["failed"], 0)
        # Whatever arrived must be exactly-once (dedup), in order.
        self.assertEqual(len(sim.house_wifi),
                         len(set(sim.house_wifi)))

    def test_duplicated_frames_forwarded_once(self):
        # Deterministic duplication: every 3rd frame on the air is
        # delivered twice. Transmissions alternate data, ACK, data,
        # ACK..., so every 3rd catches data frames as well as ACKs.
        # All 5 readings must still arrive exactly once at the
        # house host.
        sim = TwoNodeSim(duplicate_every=3)
        for i in range(5):
            sim.shed.wifi_received(('{"reading": %d}' % i).encode())
        sim.run(10)
        self.assertEqual(len(sim.house_wifi), 5)
        self.assertEqual(len(set(sim.house_wifi)), 5)
        # Duplicates arrive at the HOUSE node, so that is where the
        # dedup counter lives (the shed only sees duplicate ACKs).
        self.assertGreater(sim.house.counters["lora_rx_dup"], 0)
        self.assertGreater(sim.air.duplicated, 0)

    def test_encrypted_end_to_end_over_lossy_channel(self):
        sim = TwoNodeSim(key=KEY, loss=0.2, seed=5)
        sim.shed.wifi_received(b'{"secret": "telemetry"}')
        sim.run(15)
        self.assertEqual(sim.house_wifi, [b'{"secret": "telemetry"}'])
        self.assertEqual(sim.house.counters["lora_rx_auth_fail"], 0)

    def test_many_small_packets_in_sequence(self):
        # 20 packets exceeds the default queue (16), so this sim runs
        # with a deeper queue; queue-full drop-oldest is covered by
        # test_bridge_logic.TestFailureModes instead.
        sim = TwoNodeSim(queue_max=32)
        for i in range(20):
            sim.shed.wifi_received(('{"n": %d}' % i).encode())
        sim.run(10)
        self.assertEqual(len(sim.house_wifi), 20)
        # Order preserved: the bridge is a FIFO queue, one inflight.
        self.assertEqual(
            sim.house_wifi,
            [('{"n": %d}' % i).encode() for i in range(20)])


if __name__ == "__main__":
    unittest.main()
