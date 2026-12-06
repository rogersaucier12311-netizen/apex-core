# Shed LoRa/WiFi bridge — configuration.
#
# PLACEHOLDERS ONLY. This file ships with NO real SSID, password, IP
# address, or LoRa key. Fill the values in ON THE DEVICE (edit this
# file after copying it to the ESP32, or set them in the REPL) and
# NEVER commit a filled-in copy anywhere.
#
# Why this matters here, specifically: the corpus already has
# exposed-credential history for this exact network — E-12 (triplicated
# weak shed password across the Yi script / .ino / DEPLOY script) and
# E-13 (plaintext home-WiFi + AP passwords in a DRV-B015 tar), both
# still open for rotation (AGGREGATED_MASTER_FILE_V1.md §2(l), §5(m)).
# A real password in this file would repeat that incident.
#
# ---------------------------------------------------------------------------
# WiFi — house network the bridge joins as a station.
# ---------------------------------------------------------------------------
WIFI_SSID = "YOUR_HOUSE_WIFI_SSID"          # <-- replace on the device
WIFI_PASSWORD = "YOUR_HOUSE_WIFI_PASSWORD"  # <-- replace on the device

# House host that receives the JSON (Lenovo AIO or Moto G running
# host/bridge_host.py). Replace with the host's real LAN address.
HOST_IP = "192.168.0.XXX"   # <-- replace on the device (placeholder)
HOST_PORT = 49152           # UDP port the host listens on
LOCAL_PORT = 49153          # UDP port the bridge listens on

# ---------------------------------------------------------------------------
# Shed fallback AP — OFF by default. Only enable if you need to reach
# the bridge from a phone/laptop in the shed when house WiFi is down.
# When enabled, AP_PASSWORD MUST be a strong passphrase set on the
# device; main.py refuses to start the AP on the placeholder below.
# ---------------------------------------------------------------------------
AP_FALLBACK_ENABLED = False
AP_SSID = "SHED_NET"                       # name from the corpus battle
                                            # station (DRV-B005)
AP_PASSWORD = "CHANGE_ME_STRONG_PASSPHRASE"  # <-- replace on the device

# ---------------------------------------------------------------------------
# LoRa radio — 915 MHz US ISM, per the corpus (DRV-B005 Option E:
# "LoRa 915 MHz to house base station"). Spreading factor 7 = 5.5 kbps
# (manifest Appendix B: SF7 5.5 / SF9 1.8 / SF11 0.5 / SF12 0.3 kbps).
# Raise SF (9/11/12) only if range through the metal siding fails;
# every step up roughly halves the data rate.
# ---------------------------------------------------------------------------
LORA_FREQ_MHZ = 915.0
LORA_SF = 7
LORA_BW_KHZ = 125
# Time-on-air note (see host/link_budget.py): a max-size 211-byte frame
# at SF7/125 kHz is ~333 ms on air — under the FCC 400 ms dwell
# figure. The same frame at SF9 is ~1,066 ms — over it. So at SF9+
# keep payloads small, or set LORA_BW_KHZ = 500 (the FCC
# digital-modulation path, >= 500 kHz). A hopping scheme is the full
# fix and is not implemented — open question, see README.md.
LORA_TX_POWER_DBM = 17   # Heltec board maximum is 22 dBm; 17 is a
                         # conservative default — raise only if needed

# LoRa link encryption — AES-128, 16-byte key, per the corpus
# (DRV-B005 Option E). Generate a fresh random key on the device, e.g.
# in the REPL:  import os; os.urandom(16)
# and paste the 16 bytes here. NEVER reuse the WiFi password, and
# NEVER use the key from any corpus file (see the E-12/E-13 note above).
# Both bridge nodes (house + shed) must use the SAME key.
#
# None is NO LONGER a "run unencrypted" switch. main.py refuses to boot
# when LORA_KEY is None unless ALLOW_PLAINTEXT below is explicitly True,
# so a node flashed from this file fails loudly instead of coming up
# with a readable radio link.
LORA_KEY = None  # <-- replace with 16 bytes, e.g. b"\x01\x02...%" (16)

# Explicit opt-in to an UNENCRYPTED LoRa link. Only for bench work with
# no radio key available (e.g. wiring tests on the bench). Leave False
# on anything that transmits: at SF7 this link reaches ~1-5 km.
ALLOW_PLAINTEXT = False

# Node ids (framing.py): house = 0x00, shed = 0x01.
NODE_ID = 0x01       # this board is the SHED node; set 0x00 on the house node
PEER_ID = 0x00       # the other end of the LoRa link

# ---------------------------------------------------------------------------
# Bridge behaviour — see firmware/bridge_logic.py for what these mean.
# Defaults are our own design decisions (the corpus specifies none).
# ---------------------------------------------------------------------------
QUEUE_MAX = 16       # outbound LoRa queue depth
MAX_ATTEMPTS = 3     # transmit attempts before a packet is failed
BACKOFFS = (1.0, 2.0, 4.0)  # seconds between attempts

# Status beacon: how often the bridge reports its health as JSON
# over WiFi (seconds). 0 disables.
STATUS_INTERVAL_S = 60
