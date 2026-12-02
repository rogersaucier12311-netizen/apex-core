# Shed LoRa/WiFi bridge

MicroPython firmware + host tooling for a two-node LoRa bridge that
gets connectivity into Roger's metal shed, where house WiFi does not
reach. One node sits in the shed, one at the house; they talk LoRa
(915 MHz) to each other, and each forwards to WiFi/JSON on its own
side.

**Status: STAGED, NOT RUNNING.** Firmware written, host-side
simulation tests pass (81/81), firmware compiles. Nothing here has
been run on real hardware yet — the shed system verdict in the corpus
is still NOT RUNNING (see §1), and the radio layer is the part that
needs hardware to verify (§8).

```
shed node (Heltec V3) --LoRa 915 MHz--> house node (Heltec V3)
        |                                        |
   SHED_NET AP (fallback)              UDP JSON -> Lenovo / Moto G
        |                                  (host/bridge_host.py)
   shed laptop/phone              <-- UDP JSON -- commands back
```

The LoRa path is the **backchannel**, not the primary link. Corpus
priority order (DRV-B005): flash the NAT router first, door-gap test,
cantenna/transplant, SOCKS serial, **LoRa backup**. At SF7 the link is
~5.5 kbps — it carries small JSON/telemetry and commands, not bulk
traffic.

## 1. What the corpus specifies

Every claim below is traceable to a file in
`~/workspace/agios-drive-inventory/`. "Specified" means the corpus
says it; it does **not** mean it was ever built or run.

### 1.1 The shed problem and the hardware

- The metal shed blocks house WiFi; the shed network is a
  **SPECIFIED / NOT RUNNING** system
  (`AGGREGATED_MASTER_FILE_V1.md` §2(l); `L2_SUBJECT_REPORTS.md`
  §2(l)). Verdict: "Four artifacts + firmware set + sketches, none
  running."
- Board: **Heltec WiFi LoRa 32 V3** — ESP32-S3 dual-core 240 MHz,
  802.11 b/g/n 2.4 GHz, BLE 5.0, **SX1262 868/915 MHz**, 8 MB flash,
  2 MB PSRAM, USB-C via CP2102 (serial only, "CANNOT do native USB
  RNDIS/ECM"), 0.96" OLED 128×64, 5 V ~100 mA
  (`L1_DRV_B005.md` §C, "Shed Network Resilience Bible", source
  fileId `1319iFAG-qEhubkbxsslPGJlBQW5gVp5f`; also `L1_DRV_B015.md`
  §1, M16/M17 BOM: "Heltec WiFi LoRa 32 V3.2 (HTIT-WB32LA V3.2),
  ESP32-S3FN8").
- Other hardware on hand: **ESP32-C3 SuperMini + ESP32 ESB 32s30p
  expansion board** (2026-08-28,
  `PERPLEXITY_EXPORT_2026-11-26_OFFICIAL_EXTRACTION.md` §5). The
  C3 SuperMini has **no onboard LoRa radio** — it needs an external
  SX1276/SX1262 module (wiring in §3.2).
- The ESP32 node is "a wireless edge gateway converting sub-GHz
  packets to local JSON" (Perplexity runbook, 2026-10-16,
  `PERPLEXITY_EXPORT_2026-11-26_OFFICIAL_EXTRACTION.md` §"SECTION 1").
  That is why this bridge speaks JSON over WiFi/UDP.
- Source conversation: DeepSeek **"ESP32 LoRa Dual Radio Bridge"**,
  2026-08-08–09, conversation id
  `82cbffe7-267e-4635-a52c-1c7190b9e24f`, 478 fragments
  (`work/drv-b005/extracted/deep/.../DEEPSEEK_CONVERSATION_INDEX.json`).

### 1.2 The six options (DRV-B005 Bible, Part I)

| Option | What | Status in corpus |
|---|---|---|
| A | martin-ger NAT router, 5–15 Mbps | binary set exists, wrong chip (C-585, §6) |
| B | SLIP tunnel (serial) | specified |
| B.5 | SOCKS5 proxy (serial) | specified |
| C | Z490 WiFi transplant | specified |
| D | cantenna "Shed Blaster" | specified |
| **E** | **LoRa encrypted backchannel: AES-128, 16-byte key, 1–5 km range, ~100 m through metal siding** | **this module** |
| F | red-team WiFi audit kit (own network only) | specified |

Battle station (corpus): house router → RE450 antenna on cantenna →
Heltec flashed with martin-ger NAT router → **SHED_NET WPA2 AP** →
PC/phone; LoRa 915 MHz to house base station; serial SLIP/SOCKS
fallback; power ~100 mA, 5 V USB or 35 ft Cat6 passive PoE with
diode bridge + 7805. (RE450 is fried — parts only.)

### 1.3 M16/M17 — the two-phase spec this bridge plugs into

`L1_DRV_B015.md` (idx 13/31, "the best-written artifact in its
batch", **SPECIFIED only** — no firmware, tests, or run data exist):

- **M16 `RFScanPort`** — CSI/WiFi scanner; tests
  `test_scan_baseline` / `test_scan_rssi_log` / `test_scan_csi_capture`.
- **M17 `RepeaterBridgePort`** — APSTA repeater; tests
  `test_apsta_join` / `test_nat_forward` / `test_repeater_health`.
- **Phase 2 gate: stable upstream RSSI better than −75 dBm** before
  the NAT/repeater stage is enabled. This gate is for the **WiFi**
  path, not the LoRa path — this bridge does not apply it to LoRa
  RSSI (LoRa sensitivity at SF7 is ~−123 dBm; see
  `host/link_budget.py`).
- Scoring is stability-first: `1 / (1 + disconnect_count)`.
- 7-step reflector test protocol; one variable per run; reflector
  sweep order 1.25" → 1.75" → 2.5", refine 1"/1.5"/2"/3"; **never
  wire a reflector to the ESP32**; no true Yagi/cantenna without a
  separately sourced RF-fed board.
- §9 registry checklist entirely unchecked (C-588: "canonical"
  status asserted, not demonstrated).
- The shed-WiFi lane order is: RSSI survey → reflector sweep → APSTA
  validation → gated NAT → fed antenna → CSI mapping
  (`L1_DRV_B005.md` §B, batch 006).

### 1.4 Numbers the corpus fixes

- LoRa data rates: **SF7 5.5 kbps / SF9 1.8 / SF11 0.5 / SF12 0.3**
  (manifest Appendix B, via `L1_DRV_B005.md` §C).
- Material attenuation at 2.4 GHz: metal corrugated steel **25 dB**,
  concrete 15, brick 10, wood 5, glass 3, open air 0 (same source).
  LoRa link budget ~20 dB better than WiFi; LoRa penetration ~30%
  of WiFi attenuation.
- Shed-WiFi reflector test plan: DBX-B009 Q-09 plan + Q-12 brief +
  Q-13 rubric — the only test plan in the subject. **Coordinator
  decision flagged: Q-09 vs Q-12 reflector-distance sets differ —
  pick one before running** (`AGGREGATED_MASTER_FILE_V1.md` §2(l)).
  This bridge does not pick it; the reflector sweep belongs to the
  M16 phase, not to the LoRa backchannel.

### 1.5 Known defects in the corpus code — NOT repeated here

From `L1_DRV_B005.md` §C, SNROS defects found by reading:

1. **FSPL formula wrong by ~60 dB.** `simulation_engine.py` used
   `20·log10(d) + 20·log10(f) + 32.45` with distance in **metres**;
   32.45 is the constant for kilometres. Every RSSI/throughput
   verdict in SNROS inherits the error. `host/link_budget.py` uses
   the correct metre constant (−27.55), and
   `tests/test_link_budget.py` pins the 60 dB difference so the
   defect cannot silently return.
2. **LoRa "AES-128-CTR" that was actually ECB.** The SNROS sketch
   claimed AES-128-CTR but encrypted per-block with no IV/counter
   chaining (the `iv` array was defined but never used). It also
   claimed HMAC-SHA256 authentication which it did not implement.
   `firmware/crypto.py` implements real CTR (fresh 8-byte nonce per
   packet, counter in the block) **and** HMAC-SHA256 over
   header ‖ nonce ‖ ciphertext, truncated to 16 bytes. Tests prove
   tampering is rejected (`tests/test_crypto.py`,
   `tests/test_bridge_logic.py::TestEncryptedBridge`).
3. **Firmware version drift (C-29).** The SNROS flash script fetches
   martin-ger v5.0.1 while the statically audited set is v2.4.14.
   Pin a version at flash time; see §6.
4. **Nitter scraper defunct** (SNROS research agent) — irrelevant to
   this bridge, noted for completeness.

### 1.6 Quarantined neighbours — do not copy their patterns

(`AGGREGATED_MASTER_FILE_V1.md` §2(l); `L1_DRV_B015.md`)

- `esp32_orchestrator.ino` (542 lines): **QUARANTINED** —
  unauthenticated HTTP command relay on port 8080, /24 scan, weak
  shed default, injection-prone OVRIE query; depends on an
  unevidenced Lenovo `:8080/cmd` proxy (C-580). This bridge opens **no
  HTTP port** and executes nothing it receives.
- `yi_repeater_setup.sh`: **QUARANTINED** — `warn` used 3× but never
  defined, TKIP enabled, weak shed default (C-459, C-581: three
  unreconciled Yi-repeater mechanisms).
- `DEPLOY_EVERYTHING.sh`: **QUARANTINED corpus-wide** — /24 SSH
  scan, sshpass, no host-key checking, code-drop/auto-execute.
- APSTA sketch tars, idx 15: **QUARANTINED, credentials filled in**.
- `125a2d4b.tar` (DRV-B005 batch 005): hardcoded plaintext network
  credentials — **QUARANTINED, values not copied**.
- Exposure register: **E-12** triplicated weak shed password;
  **E-13** plaintext home-WiFi + AP passwords in a DRV-B015 tar —
  both still open for rotation. This repo contains **no real SSID,
  password, key, or IP anywhere** — placeholders only (§5).

## 2. What the corpus does NOT specify (our decisions)

The corpus specifies no LoRa frame format, no queue/retry/dedup
behaviour, no pin numbers, and no host protocol. Everything in this
table is **our design**, chosen for a 2-node backchannel and marked
as such in the code:

| Decision | Choice | Why |
|---|---|---|
| Frame format | 9-byte header (magic 0xA5, version, flags, type, seq, src, dst, len) + payload + CRC16-CCITT | Small, fixed, testable; fits the 255-byte SX1262 buffer (max frame 211 B) |
| Forwarding model | Point-to-point store-and-forward, one inflight packet, explicit ACK | 2 nodes only — no mesh/flooding needed; see §7 for the Meshtastic comparison |
| Retry | 3 attempts, backoff 1 s / 2 s / 4 s, then report failed | Bounded; a bridge must keep moving, not wedge |
| Queue | 16 deep; when full, drop the **oldest** queued packet and count it | Stale telemetry is worth less than fresh |
| Dedup | Last 32 (src, seq) pairs; duplicates are re-ACKed but not forwarded twice | Re-ACK covers the case where the first ACK was lost |
| Encryption | AES-128-CTR + HMAC-SHA256 (16-byte tag), MAC key derived from the LoRa key | Fixes SNROS defect 2 (§1.5); see §7 for the ucryptolib note |
| WiFi side | Station mode + UDP JSON to the house host; fallback AP **only** if STA fails | Avoids the APSTA single-channel trap (§7) |
| Frequency | 915.0 MHz, SF7, 125 kHz, 17 dBm TX | Corpus frequency; SF7 is the fastest rate and dwell-safe at any payload (§4) |
| Preamble | 8 symbols | Corpus default; Meshtastic uses 16 — see §6 |
| Language | MicroPython on the device, stdlib Python on the host | Matches the repo's stdlib-only convention; see §7 for the maintained alternative |

## 3. Hardware and wiring

### 3.1 Parts

| Item | Notes |
|---|---|
| 2× Heltec WiFi LoRa 32 V3 (ESP32-S3 + SX1262) | House node + shed node. **Board name needs Roger's confirmation: `HTIT-WB32LA` vs `HTIT-WB32LAF` (C-586).** |
| 2× LoRa antenna (915 MHz) | **Attach before transmitting.** SX1262 without an antenna can damage the PA. |
| 2× USB-C data cable | CP2102 serial; the USB-C port is serial only, no RNDIS (§1.1). |
| House host: Lenovo AIO or Moto G (Termux) | Runs `host/bridge_host.py`. |
| Optional: ESP32-C3 SuperMini + SX1276 module | §3.2, if the Heltec boards are unavailable. |
| Optional: 5 V USB supply / 35 ft Cat6 passive PoE | Corpus battle-station power option. |

### 3.2 Wiring

**Heltec V3 — nothing to wire.** The SX1262 is onboard. Pin numbers
below are **verified against external sources** (all three agree —
see §7): NSS 8, SCK 9, MOSI 10, MISO 11, RST 12, BUSY 13, DIO1 14;
OLED SDA 17, SCL 18, RST 21; Vext GPIO36 (LOW = on); LED GPIO35.
The corpus records no pin numbers, so external sources are the
authority here. `firmware/lora_radio.py` uses these pins.

**ESP32-C3 SuperMini + external SX1276/SX1262 module — our wiring
choice, NOT in the corpus; verify on the bench:**

| Module pin | C3 SuperMini GPIO | Notes |
|---|---|---|
| SCK | GPIO 6 | |
| MOSI | GPIO 7 | |
| MISO | GPIO 5 | |
| NSS | GPIO 4 | |
| RST | GPIO 3 | |
| DIO0/DIO1 | GPIO 2 | |
| BUSY (SX1262 only) | GPIO 10 | |
| 3V3 / GND | 3V3 / GND | **3.3 V only — never 5 V on the radio** |

**Warning (external):** on the ESP32-C3, GPIO 12–14 are SPI-flash /
strapping pins and GPIO 8–9 are strapping pins — do not use them for
the radio. That is why the table above uses GPIO 2–7 and 10. The
C3's single core and 400 KB SRAM also make it the weaker bridge host;
prefer the Heltec S3 boards when available.

## 4. Configuration, flashing, running

### 4.1 Flash MicroPython

```sh
# Find the port (Linux): ls /dev/ttyUSB*
# ESP32-S3 generic build, e.g. ESP32_GENERIC_S3-*.bin from micropython.org
esptool.py --chip esp32s3 --port /dev/ttyUSB0 erase_flash
esptool.py --chip esp32s3 --port /dev/ttyUSB0 write_flash -z 0 \
    ESP32_GENERIC_S3-*.bin
```

(For the C3 SuperMini use `--chip esp32c3` and the ESP32_GENERIC_C3
build. Do **not** flash the martin-ger C3 NAT-router binary onto the
Heltec S3 — that is C-585; see §6.)

### 4.2 Copy the firmware and configure ON THE DEVICE

```sh
mpremote connect /dev/ttyUSB0 cp -r firmware/ :
mpremote connect /dev/ttyUSB0 repl
```

Then, **in the REPL on the device** (never in a file that leaves the
device), edit `config.py`:

- `WIFI_SSID` / `WIFI_PASSWORD` — your house WiFi.
- `HOST_IP` — the Lenovo/Moto G LAN address running
  `host/bridge_host.py`.
- `LORA_KEY` — 16 random bytes, **same on both nodes**, generated on
  the device: `import os; os.urandom(16)`. Never reuse the WiFi
  password. Never use any key from a corpus file (E-12/E-13).
- `NODE_ID` — `0x01` on the shed node, `0x00` on the house node.
- `AP_FALLBACK_ENABLED` — leave `False` unless you need the shed AP.

`main.py` **refuses to start** if the WiFi password is still the
placeholder, if `LORA_KEY` is not exactly 16 bytes, or if the
fallback AP is enabled on the placeholder/weak passphrase. This is
deliberate — see §1.6.

### 4.3 Run the house host

```sh
# On the Lenovo, or in Termux on the Moto G:
python3 host/bridge_host.py --port 49152 --log bridge_log.jsonl
# Send a command to the shed node:
python3 host/bridge_host.py --send '{"kind": "cmd", "cmd": "ping"}'
```

### 4.4 First-contact check (do this before trusting the link)

1. Power both nodes. Each prints `radio up` and `wifi: connected=...`.
2. From the house host, send `{"kind": "cmd", "cmd": "ping"}`.
   The shed node answers with a PONG; the house host logs it.
3. Check `host/link_budget.py` expectations: at 30 m through one
   metal wall, SF7, 17 dBm, the LoRa margin is ~+54 dB — the link
   should close easily. If it does not, the problem is antenna /
   placement / frequency, not margin: re-check the antenna, then
   move the shed node (door-gap test from the corpus priority order).
4. Leave it running and watch `bridge_log.jsonl` for `failed` /
   `dropped_queue_full` counters in the status beacons (every 60 s).

### 4.5 Time on air / dwell

`host/link_budget.py` computes LoRa time on air. A maximum-size
211-byte frame is ~**333 ms at SF7** (under the FCC 400 ms dwell
figure) but ~**1,066 ms at SF9** (over it). Rules:

- SF7 default: any payload up to 200 bytes is dwell-safe.
- SF9/SF11/SF12: keep payloads small (e.g. ≤50 bytes at SF9) or set
  `LORA_BW_KHZ = 500` (the FCC digital-modulation path). See §6 for
  the full regulatory disagreement.

## 5. How the bridge works

- **Shed → house:** LoRa frame arrives → CRC check → HMAC verify →
  decrypt → dedup → ACK back to sender → JSON payload forwarded over
  UDP to the house host.
- **House → shed:** JSON arrives over UDP → encrypted, framed, and
  queued for LoRa transmit → sent → ACK awaited → retried on
  timeout (1 s / 2 s / 4 s) → reported failed after 3 attempts.
- **Status beacon:** every 60 s the bridge sends its counters
  (queued, inflight, acked, retried, failed, dropped, auth failures)
  as JSON to the house host.
- **Failure behaviour is explicit:** corrupt frames are counted
  (`lora_rx_bad`), tampered encrypted frames are counted
  (`lora_rx_auth_fail`), queue-full drops the oldest and counts it,
  exhausted retries are reported via `on_failed`. Nothing fails
  silently.

## 6. Corpus vs external sources — explicit disagreements

Where the corpus and external sources disagree, the disagreement is
recorded here, not silently resolved.

1. **martin-ger NAT router on the S3 (C-585).** The corpus says the
   v2.4.14 **C3** binary set is the wrong chip for the S3 board —
   true of that binary set. But upstream **now ships prebuilt
   ESP32-S3 binaries** (ESP32, C3, C5, C6, S3, WT32-ETH01; ~15 Mbps;
   8 clients, 5 on C3; last changed 2026-11-21). The M16/M17 spec's
   "ESP32-S3 requires building from source / never flash a prebuilt
   binary" is therefore **partly out of date**: do not flash the
   corpus C3 binary onto the S3, but an upstream S3 build (or a
   source build) is the correct path. Also note the upstream
   first-boot AP is **open** (`ESP32_NAT_Router`) — change credentials
   immediately; given E-12/E-13, this matters more here than usual.
   Sources: `L1_DRV_B015.md` C-585/C-594; upstream via
   https://www.tinkernews.com/builds/esp32-as-a-nat-router and
   https://deepwiki.com/martin-ger/esp32_nat_router/7.1-build-configuration
2. **Frequency: 915.0 MHz fixed channel.** The corpus says "LoRa
   915 MHz". External channel plans disagree: 915.0 MHz sits on **no
   LoRaWAN/Meshtastic channel raster** and mid-band in dense FHSS
   traffic; Meshtastic US defaults to 906.875 MHz, LoRaWAN US uses 64
   × 125 kHz channels 902.3–914.9 MHz. Our choice follows the corpus
   (a private point-to-point link does not need gateway interop), but
   do not expect Meshtastic/LoRaWAN gateways to hear this bridge.
   Sources: https://docs.rs/rusty_esp_signal-core/latest/rusty_esp_signal_core/lora/enum.Region.html,
   https://www.thethingsnetwork.org/docs/lorawan/regional-parameters/us915/
3. **FCC dwell time — external sources disagree with each other.**
   The corpus is silent. One reading (Meshtastic wiki) says digital
   modulation systems in 902–928 MHz have **no duty-cycle limit**;
   a stricter 2026 reading of 47 CFR 15.247 says a **125 kHz**
   signal is too narrow for the digital-modulation path (needs
   ≥500 kHz) and must instead frequency-hop (≥50 channels, ≤0.4 s
   per channel per 20 s) — which a fixed single channel does not do.
   Mitigation implemented here: SF7 default (max frame ~333 ms, under
   400 ms), `time_on_air_ms()` / `dwell_ok()` in
   `host/link_budget.py`, and the 500 kHz option. A hopping scheme
   is the full fix and is **not implemented — open question**, not
   silently decided.
   Sources: https://wiki.meshamerica.com/books/getting-started/page/the-915-mhz-ism-band,
   https://jbenedictocenteno.github.io/jbenedictocenteno/notes/regulations/what_does_the_fcc_ask_of_an_iot_device/
4. **TCXO voltage: 1.8 V vs 1.7 V.** Espressif's Heltec example powers
   the TCXO from DIO3 at **1.8 V**; a RadioLib-based MicroPython
   example uses **1.7 V**. This driver uses 1.8 V. Either is likely
   fine; verify on hardware.
   Sources: https://components.espressif.com/components/cleishm/idfxx_radio_sx126x/versions/2.0.0/examples/receive_log?language=en,
   https://www.codestudy.net/blog/lora-micropython/
5. **Preamble: 8 vs 16.** The corpus uses 8 symbols; Meshtastic uses
   16 so sleeping receivers can wake and detect the preamble. Our
   nodes are always-on, so 8 is fine — but if a battery/sleeping
   node is added later, raise it to 16.
   Source: https://meshtastic.org/docs/2.7/overview/mesh-algo/
6. **APSTA as a repeater.** The M16/M17 spec assumes concurrent
   `WIFI_MODE_APSTA`. External (ESP-IDF docs): one radio means the AP
   and the station **must share a channel, and the station's channel
   wins** (the AP moves via Channel Switch Announcement); and APSTA
   alone forwards nothing — NAT needs NAPT enabled explicitly. This
   bridge avoids simultaneous APSTA entirely (STA-only, fallback AP
   only when STA has failed), so the constraint does not bite here.
   Sources: https://docs.espressif.com/projects/esp-idf/en/v4.4.5/esp32/api-reference/network/esp_wifi.html,
   https://learn.lonelybinary.com/esp32/dual-mode-ap-and-station
7. **FSPL constant.** Not a disagreement — a corpus error, fixed
   here (§1.5.1). External link-budget practice agrees with the
   −27.55 metre constant.
8. **AES-CTR availability.** Not a disagreement — an external fact
   that shapes the implementation: `ucryptolib` MODE_CTR is
   compile-time optional and disabled by default, and stock ESP32
   builds have been reported without it. Building CTR manually from
   ECB (always present) avoids depending on the build flag. Also,
   in MicroPython practice the ESP32-S3 does not appear to use AES
   hardware acceleration, so the pure-Python AES fallback would be
   very slow on the Heltec board — `ucryptolib` is the path that
   matters on device.
   Sources: https://github.com/orgs/micropython/discussions/10537,
   https://github.com/orgs/micropython/discussions/9401
9. **Reflector distances Q-09 vs Q-12.** Corpus-internal disagreement,
   flagged by the coordinator (`AGGREGATED_MASTER_FILE_V1.md` §2(l)):
   the two distance sets differ. Not resolved here — the reflector
   sweep belongs to the M16 phase, not this bridge.
10. **Board name HTIT-WB32LA vs HTIT-WB32LAF (C-586).** Corpus-internal,
    needs Roger's confirmation before ordering spares.

## 7. External prior art this design draws on

- **Heltec WiFi LoRa 32 V3 pinout** (verified against all three):
  https://www.espboards.dev/esp32/heltec-wifi-lora-32-v3/,
  https://devices.esphome.io/devices/heltec-wifi-lora-32-v3/,
  https://components.espressif.com/components/cleishm/idfxx_radio_sx126x/versions/2.0.0/examples/receive_log?language=en
  — the last also establishes the DIO2 RF-switch / DIO3 TCXO
  requirements that `firmware/lora_radio.py` implements.
- **Official MicroPython LoRa driver** (`micropython-lib`: `lora-sync`
  / `lora-async` + `lora-sx126x` / `lora-sx127x`, added in
  MicroPython v1.21.0; current stable v1.29.0, Aug 2026; install with
  `mip.install("lora-sync")`):
  https://www.codestudy.net/blog/lora-micropython/,
  https://github.com/micropython/micropython/releases/tag/v1.21.0 —
  **the maintained alternative to this repo's hand-rolled
  `lora_radio.py`.** This bridge's driver exists to stay
  dependency-free; evaluate the official driver on hardware before
  treating the hand-rolled one as final. It handles the same
  SX1262/SX1276 chips, including the TCXO and busy-pin details.
- **Meshtastic mesh algorithm** (managed flooding + learned next-hop
  unicast since v2.6, CSMA/CAD listen-before-talk, optional WantAck,
  preamble 16, MQTT bridging):
  https://meshtastic.org/docs/2.7/overview/mesh-algo/ — the
  established design for multi-node LoRa. This bridge deliberately
  does **not** flood: with exactly two nodes, flooding is pure
  overhead. Differences to note if the network ever grows past two
  nodes: this bridge has **no CAD/listen-before-talk** (fine at two
  nodes, low traffic) and no hop limit. MeshCore's role-based
  repeaters with definite ACKs are the closer cousin of this
  design's per-hop ARQ; see https://rf.restoringeden.dev/protocols.html
  for the three-way comparison (Meshtastic / MeshCore / Reticulum).
- **martin-ger esp32_nat_router** (the corpus Option A, upstream):
  https://www.tinkernews.com/builds/esp32-as-a-nat-router,
  https://deepwiki.com/martin-ger/esp32_nat_router/7.1-build-configuration
- **ESP-IDF WiFi docs (APSTA single-channel rule)**:
  https://docs.espressif.com/projects/esp-idf/en/v4.4.5/esp32/api-reference/network/esp_wifi.html
- **FCC Part 15 / US915**: https://wiki.meshamerica.com/books/getting-started/page/the-915-mhz-ism-band,
  https://www.thethingsnetwork.org/docs/lorawan/regional-parameters/us915/

## 8. What still needs real hardware to verify

- [ ] **Radio driver on the Heltec board**: SPI dialogue with the
      SX1262, DIO2 RF-switch and DIO3 TCXO configuration, actual
      TX/RX. The driver is written from the datasheet + external
      examples; it has never run.
- [ ] **TCXO voltage**: 1.8 V (used) vs 1.7 V (RadioLib example) — §6.4.
- [ ] **Two-node LoRa link through the shed wall**: measured RSSI /
      SNR at the shed, at SF7 and SF9. The link budget says ~+54 dB
      margin at 30 m through metal; measure it.
- [ ] **WiFi STA join from the shed node** (does the shed node even
      see the house AP? If not, the LoRa backchannel is the only path
      and the fallback AP is the only local access).
- [ ] **M16 Phase 1 reflector sweep** (needs the Q-09 vs Q-12
      decision, §6.9) and the **−75 dBm Phase 2 gate** before any NAT
      stage.
- [ ] **martin-ger S3 build** (or source build) for Option A; the
      corpus C3 binary must not be flashed onto the S3 (§6.1).
- [ ] **Board name confirmation** HTIT-WB32LA vs HTIT-WB32LAF (C-586).
- [ ] **FCC dwell question** (§6.3): fixed channel at 125 kHz vs
      hopping / 500 kHz — Roger's call, not decided here.
- [ ] **`ucryptolib` on the actual MicroPython build**: confirm ECB
      is present (expected) and measure AES speed on the S3 (§6.8).

## 9. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `FATAL: WIFI_PASSWORD is still a placeholder` | Edit `config.py` on the device (§4.2). |
| `wifi: connected=False`, no fallback AP | Wrong SSID/password, or the shed node cannot see the house AP at all — that is the problem this bridge exists to solve; check from the house node first, then use the fallback AP (`AP_FALLBACK_ENABLED = True`, strong passphrase). |
| `radio send failed: SX1262 BUSY stuck high` | Wiring / SPI fault, or the radio is not reset. Power-cycle; check the antenna is attached; verify pins against §3.2. |
| No packets arrive, no errors | Frequency/SF mismatch between the two nodes (both must use the same `LORA_FREQ_MHZ` / `LORA_SF` / `LORA_BW_KHZ`); or the two nodes have different `LORA_KEY`s (check `lora_rx_auth_fail` in the status beacon); or no antenna. |
| `failed` counter climbs | Link too weak for ACKs to get back: raise SF (7→9) **and** shrink payloads (§4.5), or improve placement/antenna. |
| `dropped_queue_full` climbs | The LoRa link is slower than the incoming JSON rate. Slow the sender, or raise `QUEUE_MAX` — but the queue is bounded for a reason; do not raise it past 32 without measuring. |
| `lora_rx_auth_fail` climbs | Wrong key on one node, or a neighbour's LoRa traffic on 915 MHz (expected in a shared band — the HMAC correctly rejects it). |
| Status beacons stop | WiFi dropped. The bridge keeps bridging LoRa-side; check the host UDP listener and the `HOST_IP` in `config.py`. |
| `OSError` on `mpremote cp` | Wrong port, or the board is in download mode. Re-plug USB-C, check `ls /dev/ttyUSB*`. |

## 10. Files

```
shed-bridge/
  README.md                  this file
  firmware/
    config.py                placeholders ONLY — fill in on the device
    framing.py               wire format + CRC16 (shared with tests)
    crypto.py                AES-128-CTR + HMAC-SHA256 (ucryptolib / fallback)
    bridge_logic.py          queue / retry / dedup / routing (hardware-free)
    lora_radio.py            SX1262 SPI driver (MicroPython, hardware-only)
    wifi_link.py             WiFi STA + UDP JSON (MicroPython)
    main.py                  bridge loop + safety gates
  host/
    bridge_host.py           house-host UDP endpoint + JSONL log
    link_budget.py           FSPL (correct constant) + LoRa margin + time on air
  tests/
    test_framing.py          19 tests
    test_crypto.py           16 tests
    test_bridge_logic.py     23 tests
    test_link_budget.py      17 tests
    test_simulation.py       6 tests (two-node virtual channel)
    run_tests.py             runner
```

**Test results (host, stdlib only): 81/81 pass**
(`python3 -m unittest discover -s tests -v`, also
`python3 tests/run_tests.py`). The suite covers packet framing,
CRC failures, AES FIPS-197 vector, CTR nonce discipline, HMAC
tamper rejection, forward/reverse paths, ACK/retry/dedup, queue-full
and oversize drops, encrypted two-node delivery over a lossy and
duplicating virtual channel, the FSPL defect pin, LoRa margins, the
−75 dBm WiFi gate, and time-on-air/dwell limits. What the tests
**cannot** verify without hardware: the SPI dialogue with the SX1262,
actual RF range/RSSI, WiFi association from the shed, and
`ucryptolib` availability/speed on the device build (§8).

## 11. Security notes

- No real SSID, password, key, or IP in this repo. Placeholders only.
- The LoRa key is a **shared symmetric key** — anyone holding it can
  read and forge bridge traffic. Generate it fresh, store it only on
  the two nodes, and rotate it if a node is lost or the key is ever
  pasted anywhere else. This is the E-12/E-13 lesson (§1.6).
- The shed fallback AP, if enabled, must use a strong passphrase
  (main.py enforces ≥12 chars and refuses the placeholder).
- No HTTP command port, no SSH, no /24 scans, no auto-execute —
  the quarantined patterns (§1.6) are not repeated here.
- LoRa is a shared band: neighbouring 915 MHz traffic is expected.
  The HMAC rejects foreign packets; the CRC rejects corrupt ones.
  Neither is a substitute for keeping the key secret.
