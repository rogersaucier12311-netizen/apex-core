"""Shed LoRa/WiFi bridge — WiFi link (MicroPython).

The bridge joins the house WiFi as a station and exchanges JSON with
the house host (Lenovo / Moto G) over UDP. JSON conversion is the
corpus rule for this node ("ESP32 node = wireless edge gateway
converting sub-GHz packets to local JSON", Perplexity runbook Oct 16
2026).

SECURITY — read before deploying:
* Credentials come ONLY from config.py placeholders, which the
  operator must fill in on the device itself. Nothing in this repo
  contains a real SSID, password, or IP. The corpus already has
  exposed-credential history for this exact network (E-12 triplicated
  weak shed password; E-13 plaintext home-WiFi + AP passwords in a
  DRV-B015 tar) — never paste a real password into a file that leaves
  the device.
* The shed AP (``SHED_NET``) is a FALLBACK for when the house WiFi is
  unreachable, e.g. to reach the bridge from a phone in the shed. It
  is OFF by default (``AP_FALLBACK_ENABLED``) and, when enabled, must
  use a strong passphrase set on the device — never the weak default
  the quarantined scripts used.
* No unauthenticated command relay: this module only forwards JSON
  payloads between the UDP socket and the bridge logic. It does NOT
  open an HTTP command port (contrast the quarantined
  ``esp32_orchestrator.ino``, which exposed an unauthenticated HTTP
  relay on port 8080 — AGGREGATED_MASTER_FILE_V1.md §2(l)).
* APSTA single-channel constraint (EXTERNAL — ESP-IDF docs): the
  ESP32 has one radio, so in AP+STA mode the AP and the station MUST
  share a channel and the station's channel wins (the AP moves via
  Channel Switch Announcement). This module therefore does NOT run
  both at once: it is STA-only, and the fallback AP starts only when
  the station has failed to join. The M16/M17 spec's "concurrent
  WIFI_MODE_APSTA" (DRV-B015) needs this caveat — and note that APSTA
  alone does not forward traffic: NAT requires NAPT to be enabled
  explicitly (``esp_netif_napt_enable()``), which is the corpus's
  "gated NAT" in concrete terms.
"""

try:
    import network
    import socket
    import utime as _time
    import ujson as json
except ImportError:  # host import guard — never used on host
    network = socket = None
    import time as _time
    import json


class WifiLink:
    """WiFi station + UDP JSON channel to the house host."""

    def __init__(self, ssid, password, host_ip, host_port,
                 local_port, ap_ssid=None, ap_password=None,
                 ap_fallback_enabled=False):
        self.ssid = ssid
        self.password = password
        self.host_ip = host_ip
        self.host_port = host_port
        self.local_port = local_port
        self.ap_ssid = ap_ssid
        self.ap_password = ap_password
        self.ap_fallback_enabled = ap_fallback_enabled
        self.sta = None
        self.ap = None
        self.sock = None
        self.connected = False

    def connect(self, timeout_s=20):
        """Join the house WiFi as a station. Returns True on success.
        On failure, optionally brings up the fallback shed AP."""
        self.sta = network.WLAN(network.STA_IF)
        self.sta.active(True)
        self.sta.connect(self.ssid, self.password)
        deadline = _time.ticks_ms() + timeout_s * 1000
        while not self.sta.isconnected():
            if _time.ticks_diff(deadline, _time.ticks_ms()) <= 0:
                break
            _time.sleep_ms(200)
        self.connected = self.sta.isconnected()
        if not self.connected and self.ap_fallback_enabled:
            self._start_fallback_ap()
        if self.connected or self.ap is not None:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.sock.bind(("0.0.0.0", self.local_port))
            self.sock.settimeout(0)
        return self.connected

    def _start_fallback_ap(self):
        # WPA2, strong passphrase required — enforced by config check
        # in main.py (refuses to start the AP on a placeholder/weak key).
        self.ap = network.WLAN(network.AP_IF)
        self.ap.active(True)
        self.ap.config(essid=self.ap_ssid, password=self.ap_password,
                       authmode=network.AUTH_WPA2_PSK)

    def rssi(self):
        if self.sta is not None and self.sta.isconnected():
            return self.sta.status("rssi")
        return None

    def send_json(self, payload_bytes):
        """Send a payload (bytes, already JSON) to the house host."""
        if self.sock is None:
            return False
        try:
            self.sock.sendto(payload_bytes, (self.host_ip, self.host_port))
            return True
        except OSError:
            return False

    def recv_json(self):
        """Non-blocking receive. Returns (payload_bytes, sender) or
        (None, None) when nothing is waiting."""
        if self.sock is None:
            return None, None
        try:
            data, addr = self.sock.recvfrom(512)
        except OSError:
            return None, None
        if not data:
            return None, None
        return data, addr

    def status(self):
        return {
            "connected": self.connected,
            "ip": self.sta.ifconfig()[0] if self.connected else None,
            "rssi_dbm": self.rssi(),
            "ap_fallback": self.ap is not None,
        }
