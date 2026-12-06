"""Shed LoRa/WiFi bridge — main loop (MicroPython, ESP32).

Runs on the Heltec WiFi LoRa 32 V3 (ESP32-S3 + SX1262). Copy the
firmware/ directory to the board with ``mpremote`` or ``rshell``, edit
config.py ON THE DEVICE, then reset.

Flow:
    LoRa RX  -> bridge.lora_received() -> WiFi UDP JSON -> house host
    WiFi UDP -> bridge.wifi_received() -> LoRa TX (+ ACK / retry)
    every STATUS_INTERVAL_S -> status JSON -> house host

Safety gates (deliberate, from the corpus record):
* Refuses to start if WIFI_PASSWORD / LORA_KEY are still placeholders
  when encryption or the fallback AP is enabled — the corpus already
  has exposed-credential history on this network (E-12/E-13).
* Refuses to start the fallback AP on the placeholder passphrase.
* Refuses to transmit UNENCRYPTED unless ALLOW_PLAINTEXT is explicitly
  set in config.py. LORA_KEY = None used to mean "run in the clear,
  silently"; a node flashed from the shipped config printed
  ``encrypted=False`` and passed every test. The radio is the whole
  point of the board, so a missing key is now a startup failure, not a
  quiet downgrade (audit finding 1.1, AUDIT_REPORT_2026-12-06.md).
* The LoRa path is the BACKCHANNEL (corpus priority order: flash the
  NAT router first, door-gap test, cantenna, SOCKS serial, LoRa
  backup — DRV-B005). It carries small JSON/telemetry, not bulk
  traffic: at SF7 the link is ~5.5 kbps.
"""

try:
    import utime as time
    import ujson as json
except ImportError:  # host import guard — main.py is not run on host
    import time
    import json

import config
from bridge_logic import BridgeLogic
from lora_radio import SX1262
from wifi_link import WifiLink

PLACEHOLDER_PASSWORDS = (
    "YOUR_HOUSE_WIFI_PASSWORD",
    "CHANGE_ME_STRONG_PASSPHRASE",
)


def _fail(msg):
    print("FATAL: " + msg)
    print("Fix config.py on the device and reset. "
          "See README.md 'Configuration'.")
    raise SystemExit(msg)


def plaintext_allowed():
    """True only when config.py explicitly opts into an unencrypted link.

    Defaults to False when the flag is absent, so an older config file
    (which has no ALLOW_PLAINTEXT) fails closed.
    """
    return getattr(config, "ALLOW_PLAINTEXT", False) is True


def main():
    if config.WIFI_PASSWORD in PLACEHOLDER_PASSWORDS:
        _fail("WIFI_PASSWORD is still a placeholder")
    if config.LORA_KEY is not None and len(config.LORA_KEY) != 16:
        _fail("LORA_KEY must be exactly 16 bytes (AES-128) or None")
    if config.LORA_KEY is None and not plaintext_allowed():
        # The README advertises an AES-128 backchannel. A None key used
        # to select a plaintext link with no warning and no failing
        # test; it now stops the boot instead.
        _fail("LORA_KEY is None: refusing to run an UNENCRYPTED LoRa "
              "link. Set LORA_KEY to 16 random bytes on the device "
              "(import os; os.urandom(16)), or set ALLOW_PLAINTEXT = "
              "True in config.py if you are bench-testing without a "
              "radio key. The link is ~1-5 km of plaintext JSON.")
    if config.AP_FALLBACK_ENABLED and (
            config.AP_PASSWORD in PLACEHOLDER_PASSWORDS
            or len(config.AP_PASSWORD) < 12):
        _fail("fallback AP needs a strong passphrase (>= 12 chars), "
              "not the placeholder")

    print("shed-bridge starting: node 0x%02X peer 0x%02X, "
          "LoRa %.1f MHz SF%d, encrypted=%s"
          % (config.NODE_ID, config.PEER_ID, config.LORA_FREQ_MHZ,
             config.LORA_SF, config.LORA_KEY is not None))

    radio = SX1262(freq_mhz=config.LORA_FREQ_MHZ, sf=config.LORA_SF,
                   bw=config.LORA_BW_KHZ,
                   tx_power_dbm=config.LORA_TX_POWER_DBM)
    radio.init()
    radio.start_rx()
    print("radio up: SX1262 %.1f MHz SF%d" %
          (config.LORA_FREQ_MHZ, config.LORA_SF))

    wifi = WifiLink(config.WIFI_SSID, config.WIFI_PASSWORD,
                    config.HOST_IP, config.HOST_PORT, config.LOCAL_PORT,
                    ap_ssid=config.AP_SSID, ap_password=config.AP_PASSWORD,
                    ap_fallback_enabled=config.AP_FALLBACK_ENABLED)
    wifi_ok = wifi.connect()
    print("wifi: connected=%s %s" % (wifi_ok, wifi.status()))

    bridge = BridgeLogic(config.NODE_ID, config.PEER_ID,
                         lora_key=config.LORA_KEY,
                         queue_max=config.QUEUE_MAX,
                         max_attempts=config.MAX_ATTEMPTS,
                         backoffs=config.BACKOFFS)

    def on_wifi_send(payload):
        # Verified LoRa payload -> JSON to the house host.
        if not wifi.send_json(payload):
            print("wifi send failed (host unreachable?)")

    def on_lora_send(frame):
        try:
            radio.send(frame)
        except Exception as exc:  # RadioError — log, keep looping
            print("radio send failed: %s" % exc)
            radio.start_rx()

    def on_failed(seq, reason):
        print("packet seq=%d FAILED: %s" % (seq, reason))

    def on_event(name, detail):
        print("event %s: %s" % (name, detail))

    bridge.on_wifi_send = on_wifi_send
    bridge.on_lora_send = on_lora_send
    bridge.on_failed = on_failed
    bridge.on_event = on_event

    last_status = 0
    while True:
        frame = radio.poll_rx()
        if frame is not None:
            bridge.lora_received(frame)
        data, _addr = wifi.recv_json()
        if data is not None:
            bridge.wifi_received(data)
        bridge.tick()
        now = time.time()
        if config.STATUS_INTERVAL_S and \
                now - last_status >= config.STATUS_INTERVAL_S:
            last_status = now
            status = bridge.status()
            status["wifi"] = wifi.status()
            status["kind"] = "status"
            wifi.send_json(json.dumps(status).encode("utf-8"))
        time.sleep_ms(50)


if __name__ == "__main__":
    main()
