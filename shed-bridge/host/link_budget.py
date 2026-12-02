"""Shed bridge — host-side link budget (stdlib Python).

CORPUS GROUNDING + A KNOWN DEFECT, FIXED HERE:
The SNROS ``simulation_engine.py`` (DRV-B005) computed free-space path
loss as ``20*log10(d) + 20*log10(f) + 32.45`` with distance in METRES —
but 32.45 is the constant for distance in KILOMETRES. Applied to
metres it overstates path loss by ~60 dB, and every RSSI/throughput
verdict in SNROS inherits the error (L1_DRV_B005.md §C, defect 1; the
same wrong formula is reproduced in the manifest Appendix B.1). This
module uses the correct constant for metres (-27.55).

Material attenuation and LoRa data rates are the corpus values
(manifest Appendix B): metal corrugated steel 25 dB, concrete 15 dB,
brick 10 dB, wood 5 dB, glass 3 dB, open air 0 dB (at 2.4 GHz — for the
915 MHz LoRa path these are conservative upper bounds, marked as
such); LoRa link budget ~20 dB better than WiFi; LoRa data rates
SF7 5.5 kbps / SF9 1.8 / SF11 0.5 / SF12 0.3 kbps.

The M16/M17 spec gate (DRV-B015) is RSSI better than -75 dBm for the
WiFi repeater path (Phase 2). That gate is for the WiFi path, NOT the
LoRa path — do not apply it to LoRa RSSI. LoRa sensitivity at SF7 is
around -123 dBm; the LoRa budget below reports margin against that.
"""

import math

# Correct FSPL constants: FSPL(dB) = 20log10(d) + 20log10(f) + K
#   d in km, f in MHz  -> K = +32.45
#   d in m,  f in MHz  -> K = -27.55   (32.45 - 60, because 20log10(1000)=60)
FSPL_K_KM = 32.45
FSPL_K_M = -27.55

# Material attenuation at 2.4 GHz, dB (manifest Appendix B). Used as
# conservative upper bounds for 915 MHz unless a 915 MHz figure is
# measured on site.
MATERIAL_ATTENUATION_DB = {
    "open_air": 0,
    "glass": 3,
    "wood": 5,
    "brick": 10,
    "concrete": 15,
    "metal_corrugated_steel": 25,
}

# LoRa data rates, kbps (manifest Appendix B).
LORA_RATES_KBPS = {7: 5.5, 8: 3.1, 9: 1.8, 10: 1.0, 11: 0.5, 12: 0.3}

# Approximate SX1262 sensitivity, dBm, at 125 kHz bandwidth.
LORA_SENSITIVITY_DBM = {7: -123, 8: -126, 9: -129, 10: -132, 11: -134,
                        12: -137}

# M16/M17 Phase 2 gate (DRV-B015): stable upstream WiFi RSSI better
# than -75 dBm before the NAT/repeater stage is enabled.
WIFI_PHASE2_GATE_DBM = -75


def fspl_db(distance_m, freq_mhz):
    """Free-space path loss in dB. Correct constant for metres."""
    if distance_m <= 0:
        raise ValueError("distance must be > 0")
    if freq_mhz <= 0:
        raise ValueError("frequency must be > 0")
    return (20 * math.log10(distance_m) + 20 * math.log10(freq_mhz)
            + FSPL_K_M)


def fspl_db_buggy(distance_m, freq_mhz):
    """The SNROS formula (wrong constant for metres). Kept ONLY so
    tests can demonstrate the ~60 dB error. Never use for decisions."""
    return (20 * math.log10(distance_m) + 20 * math.log10(freq_mhz)
            + FSPL_K_KM)


def link_budget(distance_m, freq_mhz, tx_power_dbm, materials,
                tx_gain_dbi=0.0, rx_gain_dbi=0.0):
    """Return a link-budget dict.

    ``materials`` is a list of material names crossed (e.g.
    ["metal_corrugated_steel", "wood"]). Attenuation sums per crossing.
    """
    loss = fspl_db(distance_m, freq_mhz)
    atten = 0.0
    for mat in materials:
        if mat not in MATERIAL_ATTENUATION_DB:
            raise ValueError("unknown material: %r" % mat)
        atten += MATERIAL_ATTENUATION_DB[mat]
    rx_power = tx_power_dbm + tx_gain_dbi + rx_gain_dbi - loss - atten
    return {
        "distance_m": distance_m,
        "freq_mhz": freq_mhz,
        "fspl_db": round(loss, 2),
        "material_atten_db": atten,
        "rx_power_dbm": round(rx_power, 2),
        "materials": list(materials),
    }


def lora_margin(distance_m, tx_power_dbm, sf, materials):
    """LoRa link margin in dB against SX1262 sensitivity at ``sf``.
    Positive = link should close (before fading / interference)."""
    budget = link_budget(distance_m, 915.0, tx_power_dbm, materials)
    sensitivity = LORA_SENSITIVITY_DBM[sf]
    return {
        **budget,
        "sf": sf,
        "rate_kbps": LORA_RATES_KBPS[sf],
        "sensitivity_dbm": sensitivity,
        "margin_db": round(budget["rx_power_dbm"] - sensitivity, 2),
    }


def wifi_phase2_gate(rssi_dbm):
    """M16/M17 Phase 2 gate: True when the stable upstream WiFi RSSI
    is better than -75 dBm (DRV-B015). WiFi path only."""
    return rssi_dbm is not None and rssi_dbm > WIFI_PHASE2_GATE_DBM


# ---------------------------------------------------------------------------
# Time on air + the FCC 400 ms dwell question (EXTERNAL — the corpus
# says nothing about dwell time or time on air).
#
# FCC 47 CFR 15.247 gives a 902-928 MHz transmitter two paths to 1 W:
# (a) digital modulation with >= 500 kHz bandwidth, or (b) frequency
# hopping with >= 50 channels and <= 0.4 s occupancy per channel in
# any 20 s. A 125 kHz LoRa signal is too narrow for path (a), so under
# the strict reading it needs path (b) — hopping. LoRaWAN US does
# exactly this (64 x 125 kHz channels). External sources disagree on
# how strict this is for a fixed-channel point-to-point link: the
# Meshtastic wiki states digital-modulation systems have no
# duty-cycle limit, while a stricter 2026 analysis argues a narrowband
# fixed-channel signal fits neither path cleanly. This bridge uses the
# corpus frequency (915.0 MHz, fixed channel, 125 kHz) and mitigates
# by keeping packets short: a maximum-size frame at SF7 is ~333 ms on
# air, under the 400 ms dwell figure, but the SAME frame at SF9 is
# ~1,066 ms — over it. So: SF7 default is dwell-safe at any payload;
# at SF9+ keep payloads small (see dwell_ok()) or switch to 500 kHz
# bandwidth (the digital-modulation path). A hopping scheme is the
# full fix and is NOT implemented — recorded as an open question in
# the README, not silently decided.
# Also note: 915.0 MHz sits on no LoRaWAN/Meshtastic channel raster
# (Meshtastic US default is 906.875 MHz) and mid-band in dense FHSS
# traffic — fine for a private point-to-point link, but do not expect
# interop with Meshtastic/LoRaWAN gateways on this frequency.
# ---------------------------------------------------------------------------

DWELL_LIMIT_MS = 400.0


def time_on_air_ms(payload_len, sf, bw_khz=125, coding_rate=1,
                   preamble_len=8, crc_on=True):
    """LoRa time on air in milliseconds (Semtech formula).

    ``payload_len`` is the PHY payload in bytes (our frame: header 9
    + payload + CRC 2). Low-data-rate optimisation (DE) applies at
    SF11/SF12 with 125 kHz (symbol time > 16 ms).
    """
    bw_hz = bw_khz * 1000
    t_sym_ms = (2 ** sf) / bw_hz * 1000.0
    de = 1 if (sf >= 11 and bw_khz == 125) else 0
    h = 0  # explicit header
    crc = 1 if crc_on else 0
    numerator = (8 * payload_len - 4 * sf + 28 + 16 * crc - 20 * h)
    denominator = 4 * (sf - 2 * de)
    n_payload = 8 + max(
        -(-numerator // denominator) * (coding_rate + 4), 0)
    t_preamble = (preamble_len + 4.25) * t_sym_ms
    return round(t_preamble + n_payload * t_sym_ms, 1)


def dwell_ok(payload_len, sf, bw_khz=125, dwell_ms=DWELL_LIMIT_MS):
    """True when one packet's time on air fits the 400 ms dwell figure."""
    return time_on_air_ms(payload_len, sf, bw_khz) <= dwell_ms
