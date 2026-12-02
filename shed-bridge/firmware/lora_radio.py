"""Shed LoRa/WiFi bridge — SX1262 radio driver (MicroPython).

Hardware-only: imports ``machine`` and talks SPI to the SX1262 on the
Heltec WiFi LoRa 32 V3 (ESP32-S3). It is NOT imported by the host-side
tests; the tests use a ``FakeRadio`` instead (see tests/).

CORPUS GROUNDING: Heltec WiFi LoRa 32 V3 = ESP32-S3 + SX1262, 868/915
MHz, 8 MB flash (DRV-B005 Shed Network Resilience Bible; DRV-B015
M16/M17 spec §1: HTIT-WB32LA V3.2, ESP32-S3FN8). LoRa 915 MHz, SF7
5.5 kbps / SF9 1.8 / SF11 0.5 / SF12 0.3 (manifest Appendix B).
Pin numbers below are the Heltec V3 published pinout — VERIFIED against
three independent external sources (all agree): the Espressif
component-registry SX126x examples, espboards.dev, and devices.esphome.io
(see README.md §"External prior art"). The corpus does not record pin
numbers anywhere, so external sources are the authority here.

Two Heltec-board requirements the external sources also establish,
and which a generic SX1262 driver gets wrong:
* DIO2 is the RF antenna switch (TX/RX) — must be enabled with
  SetDio2AsRfSwitchCtrl, or the board cannot transmit/receive.
* DIO3 powers the TCXO — must be enabled with SetDio3AsTcxoCtrl.
  Espressif's Heltec example uses 1.8 V; a RadioLib-based MicroPython
  example uses 1.7 V. This driver uses 1.8 V (0x02) and records the
  disagreement in the README; either is likely fine, verify on hardware.
* The board's OLED is I2C SDA=17, SCL=18, RST=21; Vext (GPIO36, LOW
  = on) powers the OLED and external sensors. Not used by the bridge.

Alternative, maintained driver: the official micropython-lib ``lora``
package (``lora-sync`` + ``lora-sx126x``, installable with ``mip``,
added in MicroPython v1.21.0) supports the SX1262 on this exact board.
This hand-rolled driver exists so the bridge has zero dependencies and
matches the repo's stdlib-only convention; evaluate the official
driver on hardware before treating this one as final — see README.md.
"""

try:
    from machine import Pin, SPI
    import utime as _time
except ImportError:  # host import guard — never used on host
    Pin = SPI = None
    import time as _time

# SX1262 opcodes
OP_SET_SLEEP = 0x84
OP_SET_STANDBY = 0x80
OP_SET_FS = 0xC1
OP_SET_TX = 0x83
OP_SET_RX = 0x82
OP_SET_RX_DUTY_CYCLE = 0x94
OP_SET_PACKET_TYPE = 0x8A
OP_GET_PACKET_TYPE = 0x11
OP_SET_RF_FREQUENCY = 0x86
OP_SET_TX_PARAMS = 0x8E
OP_SET_MODULATION_PARAMS = 0x8B
OP_SET_PACKET_PARAMS = 0x8C
OP_SET_BUFFER_BASE = 0x8F
OP_WRITE_BUFFER = 0x0E
OP_READ_BUFFER = 0x1E
OP_GET_IRQ_STATUS = 0x12
OP_CLEAR_IRQ_STATUS = 0x02
OP_GET_RSSI_INST = 0x15
OP_GET_PACKET_STATUS = 0x14
OP_GET_RX_BUFFER_STATUS = 0x13
OP_SET_DIO2_AS_RF_SWITCH = 0x9D
OP_SET_DIO3_AS_TCXO = 0x97

PACKET_TYPE_LORA = 0x01
STANDBY_RC = 0x00
IRQ_TX_DONE = 0x0001
IRQ_RX_DONE = 0x0002
IRQ_TIMEOUT = 0x0200
IRQ_CRC_ERROR = 0x0040
IRQ_ALL = 0xFFFF

# Heltec WiFi LoRa 32 V3 pinout (VERIFY on silkscreen — see module doc).
PIN_SCK = 9
PIN_MISO = 11
PIN_MOSI = 10
PIN_NSS = 8
PIN_RST = 12
PIN_BUSY = 13
PIN_DIO1 = 14

XTAL_FREQ = 32000000  # 32 MHz crystal


class RadioError(Exception):
    pass


class SX1262:
    """Minimal SX1262 LoRa driver: init, send, receive, RSSI."""

    def __init__(self, spi=None, nss=PIN_NSS, rst=PIN_RST, busy=PIN_BUSY,
                 dio1=PIN_DIO1, freq_mhz=915.0, sf=7, bw=125,
                 coding_rate=1, tx_power_dbm=17, preamble_len=8,
                 crc_on=True):
        self.freq_mhz = freq_mhz
        self.sf = sf
        self.bw = bw
        self.coding_rate = coding_rate
        self.tx_power_dbm = tx_power_dbm
        self.preamble_len = preamble_len
        self.crc_on = crc_on
        self._nss = Pin(nss, Pin.OUT, value=1)
        self._rst = Pin(rst, Pin.OUT, value=1)
        self._busy = Pin(busy, Pin.IN)
        self._dio1 = Pin(dio1, Pin.IN)
        self._spi = spi or SPI(1, baudrate=2000000, polarity=0, phase=0,
                               sck=Pin(PIN_SCK), mosi=Pin(PIN_MOSI),
                               miso=Pin(PIN_MISO))
        self._rx_buf = bytearray()

    # -- low level --------------------------------------------------------
    def _wait_busy(self, timeout_ms=100):
        deadline = _time.ticks_ms() + timeout_ms
        while self._busy.value():
            if _time.ticks_diff(deadline, _time.ticks_ms()) <= 0:
                raise RadioError("SX1262 BUSY stuck high")
            _time.sleep_ms(1)

    def _cmd(self, opcode, args=b"", read_len=0):
        self._wait_busy()
        self._nss.value(0)
        self._spi.write(bytes([opcode]) + bytes(args))
        result = b""
        if read_len:
            result = self._spi.read(read_len)
        self._nss.value(1)
        return result

    def _write(self, opcode, args):
        self._cmd(opcode, args)

    def _read(self, opcode, args, n):
        # Status byte precedes the payload on reads.
        return self._cmd(opcode, args, read_len=n + 1)[1:]

    # -- setup ------------------------------------------------------------
    def reset(self):
        self._rst.value(0)
        _time.sleep_ms(10)
        self._rst.value(1)
        _time.sleep_ms(10)
        self._wait_busy(timeout_ms=500)

    def init(self):
        self.reset()
        self._write(OP_SET_STANDBY, bytes([STANDBY_RC]))
        self._write(OP_SET_PACKET_TYPE, bytes([PACKET_TYPE_LORA]))
        # Heltec board: DIO2 drives the TX/RX antenna switch and DIO3
        # powers the TCXO. Without these two commands the radio will
        # not transmit/receive on this board (see module docstring).
        # TCXO voltage 1.8 V (code 0x02); timeout 100 ms in units of
        # 15.625 us -> 6400 ticks.
        self._write(OP_SET_DIO2_AS_RF_SWITCH, bytes([0x01]))
        self._write(OP_SET_DIO3_AS_TCXO,
                    bytes([0x02, 0x00, 0x19, 0x00]))
        rf = int(self.freq_mhz * 1000000 / XTAL_FREQ * (1 << 25))
        self._write(OP_SET_RF_FREQUENCY, rf.to_bytes(4, "big"))
        # Modulation: SF, BW (0=7.8k, 4=125k, 5=250k, 6=500k), CR (1=4/5)
        bw_code = {125: 4, 250: 5, 500: 6}[self.bw]
        self._write(OP_SET_MODULATION_PARAMS,
                    bytes([self.sf, bw_code, self.coding_rate]))
        # Packet: preamble, header explicit, payload len 255 (variable),
        # CRC on/off, IQ standard
        self._write(OP_SET_PACKET_PARAMS,
                    bytes([self.preamble_len >> 8, self.preamble_len & 0xFF,
                           0x00, 0xFF, 0x01 if self.crc_on else 0x00, 0x00]))
        self._write(OP_SET_BUFFER_BASE, bytes([0x00, 0x00]))
        self._write(OP_SET_TX_PARAMS,
                    bytes([self.tx_power_dbm & 0xFF, 0x07]))  # ramp 200 us
        self._write(OP_CLEAR_IRQ_STATUS, bytes([0xFF, 0xFF]))

    # -- TX / RX ----------------------------------------------------------
    def send(self, data, timeout_ms=5000):
        """Transmit ``data`` (max 255 bytes). Blocks until TX done."""
        if len(data) > 255:
            raise RadioError("packet %d bytes exceeds SX1262 buffer"
                             % len(data))
        self._write(OP_WRITE_BUFFER, bytes([0x00]) + bytes(data))
        self._write(OP_SET_PACKET_PARAMS,
                    bytes([self.preamble_len >> 8, self.preamble_len & 0xFF,
                           0x00, len(data), 0x01 if self.crc_on else 0x00,
                           0x00]))
        self._write(OP_SET_TX, bytes([0x00, 0x00, 0x00]))  # no timeout
        deadline = _time.ticks_ms() + timeout_ms
        while True:
            irq = int.from_bytes(
                self._read(OP_GET_IRQ_STATUS, b"", 2), "big")
            if irq & IRQ_TX_DONE:
                break
            if _time.ticks_diff(deadline, _time.ticks_ms()) <= 0:
                raise RadioError("TX timeout")
            _time.sleep_ms(5)
        self._write(OP_CLEAR_IRQ_STATUS, bytes([0xFF, 0xFF]))

    def start_rx(self):
        """Put the radio in continuous receive mode."""
        self._write(OP_SET_RX, bytes([0xFF, 0xFF, 0xFF]))

    def poll_rx(self):
        """Return one received packet (bytes) if available, else None.
        Call after start_rx(); non-blocking."""
        irq = int.from_bytes(
            self._read(OP_GET_IRQ_STATUS, b"", 2), "big")
        if not (irq & (IRQ_RX_DONE | IRQ_TIMEOUT | IRQ_CRC_ERROR)):
            return None
        self._write(OP_CLEAR_IRQ_STATUS, bytes([0xFF, 0xFF]))
        if irq & IRQ_CRC_ERROR:
            return None  # corrupted on air; framing CRC would catch it too
        status = self._read(OP_GET_RX_BUFFER_STATUS, b"", 2)
        length, offset = status[0], status[1]
        if length == 0:
            return None
        data = self._read(OP_READ_BUFFER, bytes([offset]), length)
        self.start_rx()  # re-arm continuous receive
        return bytes(data)

    def rssi(self):
        """Instantaneous RSSI in dBm (signed)."""
        raw = self._read(OP_GET_RSSI_INST, b"", 1)[0]
        return -raw // 2 if raw else -120

    def packet_status(self):
        """(rssi_dbm, snr_db, signal_rssi_dbm) of last received packet."""
        st = self._read(OP_GET_PACKET_STATUS, b"", 3)
        return (-st[0] // 2, st[1] if st[1] < 128 else st[1] - 256,
                -st[2] // 2)
