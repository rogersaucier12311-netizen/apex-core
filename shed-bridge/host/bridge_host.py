#!/usr/bin/env python3
"""Shed bridge — house host endpoint (stdlib Python).

Runs on the house host (Lenovo AIO or Moto G in Termux) and is the
other end of the bridge's WiFi/UDP channel:

    bridge (shed) --LoRa--> bridge (house side) --UDP JSON--> this host
    this host --UDP JSON--> bridge --LoRa--> shed node

Usage:
    python3 bridge_host.py [--port 49152] [--log bridge_log.jsonl]
    python3 bridge_host.py --send '{"kind": "cmd", "cmd": "ping"}'

* Receives JSON from the bridge and appends it to a JSONL log. Log
  fields follow the M16/M17 JSONL schema names where they apply
  (DRV-B015 §3: test_id, timestamp, device_id, rssi_dbm, ...).
* ``--send`` transmits one JSON command to the bridge's UDP port.
  The bridge queues it for LoRa transmit with ACK + retry.
* No credentials are read or stored here. The host never sees the
  LoRa key — encryption is end-to-end between the two bridge nodes.
* Only datagrams from the configured bridge address are accepted and
  logged. The endpoint is UDP on 0.0.0.0, so before this filter any
  host on the LAN could inject records that later read as device
  telemetry (audit finding 1.2, AUDIT_REPORT_2026-12-06.md). Packets
  from other sources are counted and dropped, never logged as data.

This is a plain UDP endpoint, not a command relay: it does not open
any HTTP port and does not execute anything it receives (contrast the
quarantined ``esp32_orchestrator.ino`` HTTP relay on port 8080 and
the ``DEPLOY_EVERYTHING.sh`` /24 SSH scan — AGGREGATED_MASTER_FILE_V1.md
§2(l)).
"""

import argparse
import json
import socket
import sys
import time
from pathlib import Path

DEFAULT_PORT = 49152
DEFAULT_BRIDGE_PORT = 49153


def log_record(log_path, record):
    line = json.dumps(record, sort_keys=True)
    if log_path:
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    print(line, flush=True)


def _source_allowed(addr, bridge_addr, allow_any):
    """Only the bridge may write into this log.

    ``bridge_addr`` is the address --send already targets, so the
    filter needs no new configuration. ``allow_any`` exists for bench
    testing over loopback and is never the default.
    """
    if allow_any:
        return True
    return (addr[0], addr[1]) == (bridge_addr[0], bridge_addr[1])


def serve(listen_port, bridge_addr, log_path, run_seconds=None,
          allow_any_source=False):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", listen_port))
    sock.settimeout(0.5)
    print("bridge_host listening on UDP %d (bridge at %s:%d, log %s%s)"
          % (listen_port, bridge_addr[0], bridge_addr[1],
             log_path or "stdout",
             ", ANY SOURCE" if allow_any_source else ", bridge-only"),
          flush=True)
    start = time.time()
    received = 0
    rejected = 0
    try:
        while True:
            if run_seconds is not None and time.time() - start > run_seconds:
                break
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            if not _source_allowed(addr, bridge_addr, allow_any_source):
                rejected += 1
                if rejected == 1 or rejected % 100 == 0:
                    print("dropped %d datagram(s) not from the bridge; "
                          "last was %s:%d" % (rejected, addr[0], addr[1]),
                          file=sys.stderr, flush=True)
                continue
            received += 1
            try:
                payload = json.loads(data.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                payload = {"kind": "raw", "bytes": len(data),
                           "hex": data[:64].hex()}
            record = {
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                           time.gmtime()),
                "device_id": "bridge-host",
                "from": "%s:%d" % addr,
                "payload": payload,
            }
            log_record(log_path, record)
    except KeyboardInterrupt:
        pass
    finally:
        sock.close()
    return received


def send_one(bridge_addr, payload_text):
    try:
        payload = json.loads(payload_text)
    except ValueError:
        payload = {"kind": "cmd", "text": payload_text}
    data = json.dumps(payload).encode("utf-8")
    if len(data) > 200:
        print("error: payload %d bytes exceeds the 200-byte LoRa "
              "payload limit" % len(data), file=sys.stderr)
        return 1
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.sendto(data, bridge_addr)
    finally:
        sock.close()
    print("sent %d bytes to %s:%d: %s"
          % (len(data), bridge_addr[0], bridge_addr[1], payload))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="House host endpoint for the shed LoRa/WiFi bridge.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                        help="UDP port to listen on (default %(default)s)")
    parser.add_argument("--bridge-ip", default="127.0.0.1",
                        help="bridge LAN address for --send")
    parser.add_argument("--bridge-port", type=int,
                        default=DEFAULT_BRIDGE_PORT,
                        help="bridge UDP port for --send")
    parser.add_argument("--log", default=None,
                        help="JSONL log file (default: stdout only)")
    parser.add_argument("--run-seconds", type=float, default=None,
                        help="stop after N seconds (testing)")
    parser.add_argument("--send", default=None,
                        help="send one JSON command to the bridge and exit")
    parser.add_argument("--allow-any-source", action="store_true",
                        help="accept datagrams from any address (bench "
                             "testing only; the default logs only the "
                             "configured bridge)")
    args = parser.parse_args(argv)
    if args.send is not None:
        return send_one((args.bridge_ip, args.bridge_port), args.send)
    received = serve(args.port, (args.bridge_ip, args.bridge_port),
                     args.log, run_seconds=args.run_seconds,
                     allow_any_source=args.allow_any_source)
    print("received %d packets" % received)
    return 0


if __name__ == "__main__":
    sys.exit(main())
