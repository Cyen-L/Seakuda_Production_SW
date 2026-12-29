"""Instrument backends and the MCP2221 I2C bridge.

Ported from BTS (infrastructure/serial_adapter.py, visa_adapter.py,
device_adapter.py and app/services/mcp_service.py), trimmed to the device
families the FT station drives: serial and VISA instruments (DMM/PSU/ELD/UPS)
and the MCP2221 I2C bridge for the BMS (0x08) and fuel gauge (0x55).

The MCP service no longer runs its own reconnect thread: the station's
health check drives connect/probe, so there is one clock, not two.
"""
from __future__ import annotations

import struct
import threading
import time

import serial

from relay_board import RelayBoard

try:
    import pyvisa
except Exception:  # pragma: no cover - a rig without VISA still drives serial devices
    pyvisa = None

class _NoSuchError(Exception):
    """Stands in for EasyMCP2221's NotAckError when the package is absent."""


try:
    import EasyMCP2221
    from EasyMCP2221 import NotAckError as MCP_NOT_ACK
except Exception:  # pragma: no cover - a rig without an MCP2221 still runs
    EasyMCP2221 = None
    MCP_NOT_ACK = _NoSuchError


# ----------------------------------------------------------------------
# UPS binary packet
# ----------------------------------------------------------------------

# One message is 112 bytes: 56 little-endian int16 words, the last of which is the
# firmware version. The layout below is the one the SW 01_62.x firmware streams (the
# order and the /100 scaling come from the test script the firmware team ships with it).
# The version word is also what proves a read started on a frame boundary: a window
# taken mid-message puts some other measurement there.
UPS_PACKET_FORMAT = "<56h"
UPS_PACKET_SIZE = struct.calcsize(UPS_PACKET_FORMAT)
UPS_PACKET_FIELDS = (
    "ac_v_raw", "mb_v_raw", "mb_fet_on", "bb_chg_stat", "bb_tchg_raw",
    "mb_i_raw", "mb_cell_vmin_raw", "sw_fault_code", "ac_p_raw", "bb_v_raw",
    "bms_ok", "state_raw", "vhv_raw", "bb_i_raw", "vlv_raw",
    "mb_cell_vmax_raw", "mb_safety_stat", "mb_tint_raw", "bb_cell_vmax_raw",
    "bb_cell_vmin_raw", "bb_cell_tmax_raw", "temp_bat_raw", "fg_ok",
    "mb_cell_tmax_raw", "soc", "mb_safety_fault", "bb_tint_raw",
    "temp_cn_raw", "temp_tf_raw", "p_usb_raw", "soh", "cycle_count",
    "time_raw",
) + tuple(f"mb_sn_{n}" for n in range(1, 12)) \
  + tuple(f"ups_sn_{n}" for n in range(1, 12)) \
  + ("sw_version",)

# The firmware versions this station knows how to read. A frame that reports anything
# else is refused by name rather than decoded as if it were this layout - a 31-word
# frame read as 56 words still produces 56 plausible-looking numbers.
UPS_SW_VERSION_MIN = 160
UPS_SW_VERSION_MAX = 170

UPS_PROCESSED_FIELDS = (
    "ups_state", "ups_ac_v", "ups_ac_p", "ups_mb_soc", "ups_mb_v", "ups_mb_i",
    "ups_bb_v", "ups_bb_i", "ups_vlv", "ups_vhv", "ups_temp_tf", "ups_temp_bat",
    "ups_temp_cn", "ups_mb_tcell", "ups_mb_tint", "ups_mb_vcellmax",
    "ups_mb_vcellmin", "ups_bb_tcell", "ups_bb_tint", "ups_bb_vcellmax",
    "ups_bb_vcellmin", "ups_bb_tchg", "ups_mb_soh", "ups_mb_cycle_cnt",
    "ups_mb_fet_on", "ups_bb_chg_status", "ups_p_usb", "ups_fg_ok",
    "ups_bms_ok", "ups_fault_code", "ups_safety_fault", "ups_safety_stat",
    "ups_mb_sn", "ups_ups_sn", "ups_sw_version",
)

UPS_READ_FIELDS = UPS_PACKET_FIELDS + UPS_PROCESSED_FIELDS

# The Command column is typed by hand, in whatever case the author used, so a field
# name is looked up by its lowercase form and the canonical spelling is what the
# packet carries.
UPS_FIELD_LOOKUP = {name.lower(): name for name in UPS_READ_FIELDS}

# Two frames: whatever offset the read starts at, a whole one is inside the window.
UPS_FRAME_WINDOW = UPS_PACKET_SIZE * 2

# A stream that never yields a frame is not a UPS (or it is not streaming). An
# attempt waits at most one read timeout; a window full of bytes without a frame
# restarts the attempt, so ten of them is a few seconds at worst.
UPS_FRAME_ATTEMPTS = 10

# Clearing the port cannot take back bytes the adapter had already latched before
# the clear, and that frame - produced before the step asked - is what read back
# one state late on the bench. A frame is 112 bytes, about 120 ms on the wire at
# 9600 baud, so after this much of a settle the one in flight has landed in the
# driver and the second clear throws it away.
UPS_SETTLE_SEC = 0.25

# Then the UPS is given this long to send the first frame of this read, so the
# answer was produced after the step started even when a frame takes a second.
UPS_FRESH_WAIT_SEC = 0.5


def _ups_ascii(words) -> str:
    """An 11-word serial number field as text, without the padding."""
    return struct.pack(f"<{len(words)}h", *words).decode("ascii", errors="replace") \
        .rstrip("\x00\ufffd\xff").strip()


def parse_ups_packet(data: bytes) -> dict:
    """Decode one 112-byte UPS message and expose raw and engineering-unit values.

    Raises ValueError when the version word is not one this station understands,
    which is also how a read that started mid-message is rejected.
    """
    packet = dict(zip(UPS_PACKET_FIELDS, struct.unpack(UPS_PACKET_FORMAT, data)))
    version = packet["sw_version"]
    if not UPS_SW_VERSION_MIN <= version <= UPS_SW_VERSION_MAX:
        raise ValueError(f"not a UPS frame: word 56 says SW version {version}, "
                         f"expected {UPS_SW_VERSION_MIN}..{UPS_SW_VERSION_MAX}")

    packet["ups_state"] = round(packet["state_raw"] * 0.1, 1)
    packet["ups_ac_v"] = round(packet["ac_v_raw"] * 0.1, 1)
    packet["ups_ac_p"] = round(packet["ac_p_raw"] * 0.1, 1)
    packet["ups_mb_soc"] = packet["soc"]
    packet["ups_mb_v"] = round(packet["mb_v_raw"] / 100, 2)
    packet["ups_mb_i"] = round(packet["mb_i_raw"] / 100, 2)
    packet["ups_bb_v"] = round(packet["bb_v_raw"] / 100, 2)
    packet["ups_bb_i"] = round(packet["bb_i_raw"] / 100, 2)
    packet["ups_vlv"] = round(packet["vlv_raw"] / 100, 2)
    packet["ups_vhv"] = round(packet["vhv_raw"] * 0.00080566 * 400, 1)
    packet["ups_temp_tf"] = round(packet["temp_tf_raw"] / 100, 2)
    packet["ups_temp_bat"] = round(packet["temp_bat_raw"] / 100, 2)
    packet["ups_temp_cn"] = round(packet["temp_cn_raw"] / 100, 2)
    packet["ups_mb_tcell"] = round(packet["mb_cell_tmax_raw"] / 100, 2)
    packet["ups_mb_tint"] = round(packet["mb_tint_raw"] / 100, 2)
    packet["ups_mb_vcellmax"] = round(packet["mb_cell_vmax_raw"] / 100, 2)
    packet["ups_mb_vcellmin"] = round(packet["mb_cell_vmin_raw"] / 100, 2)
    packet["ups_bb_tcell"] = round(packet["bb_cell_tmax_raw"] / 100, 2)
    packet["ups_bb_tint"] = round(packet["bb_tint_raw"] / 100, 2)
    packet["ups_bb_vcellmax"] = round(packet["bb_cell_vmax_raw"] / 100, 2)
    packet["ups_bb_vcellmin"] = round(packet["bb_cell_vmin_raw"] / 100, 2)
    packet["ups_bb_tchg"] = round(packet["bb_tchg_raw"] / 100, 2)
    packet["ups_mb_soh"] = packet["soh"]
    packet["ups_mb_cycle_cnt"] = packet["cycle_count"]
    packet["ups_mb_fet_on"] = packet["mb_fet_on"]
    packet["ups_bb_chg_status"] = packet["bb_chg_stat"]
    packet["ups_p_usb"] = packet["p_usb_raw"]
    packet["ups_fg_ok"] = packet["fg_ok"]
    packet["ups_bms_ok"] = packet["bms_ok"]
    packet["ups_fault_code"] = packet["sw_fault_code"]
    packet["ups_safety_fault"] = packet["mb_safety_fault"]
    packet["ups_safety_stat"] = packet["mb_safety_stat"]
    packet["ups_mb_sn"] = _ups_ascii([packet[f"mb_sn_{n}"] for n in range(1, 12)])
    packet["ups_ups_sn"] = _ups_ascii([packet[f"ups_sn_{n}"] for n in range(1, 12)])
    packet["ups_sw_version"] = version
    return packet


def find_ups_packet(data: bytes):
    """The newest whole UPS message in `data`, or None.

    A frame carries no header, so the bytes have to be searched. The search runs
    backwards: when the window holds two frames the one at the front is already a
    frame older, and a step that just switched a load wants the newest reading.
    """
    for offset in range(len(data) - UPS_PACKET_SIZE, -1, -1):
        try:
            return parse_ups_packet(bytes(data[offset:offset + UPS_PACKET_SIZE]))
        except (struct.error, ValueError):
            continue
    return None


def _is_text_stream(data: bytes) -> bool:
    """Whether almost every byte is printable, as a text board like the LCD sends."""
    if not data:
        return False
    printable = sum(1 for byte in data if byte in (9, 10, 13) or 32 <= byte < 127)
    return printable >= len(data) * 9 // 10


def _repeated_ups_version(data: bytes) -> list:
    """Version words a periodic 112-byte stream repeats, when this station knows none.

    A UPS running a layout this station does not know still repeats its version
    word at the same offset of every 112-byte frame. Two frames agreeing on that
    word identify the firmware the port is actually streaming instead of leaving
    only "not in range".
    """
    version_offset = UPS_PACKET_FIELDS.index("sw_version") * 2
    versions = set()
    for offset in range(len(data) - UPS_FRAME_WINDOW + 1):
        first = struct.unpack_from("<h", data, offset + version_offset)[0]
        second = struct.unpack_from(
            "<h", data, offset + UPS_PACKET_SIZE + version_offset)[0]
        if first == second and 0 < first < 10000:
            versions.add(first)
    return sorted(versions)


def _ups_stream_error(sample: bytes, received: int) -> str:
    """Why no UPS frame was found, from what the port actually sent."""
    accepted = f"{UPS_SW_VERSION_MIN}..{UPS_SW_VERSION_MAX}"
    if received == 0:
        return (f"no UPS frame arrived; the port sent nothing at all "
                f"(waiting for a 112-byte frame with version word {accepted})")
    if _is_text_stream(sample):
        preview = bytes(sample[:48]).decode("ascii", errors="replace") \
            .replace("\r", "\\r").replace("\n", "\\n")
        return (f"no UPS frame arrived; the port is streaming text, not a 112-byte "
                f"frame with version word {accepted}: {preview!r}")
    versions = _repeated_ups_version(sample)
    if versions:
        seen = ", ".join(str(version) for version in versions)
        return (f"no UPS frame arrived; the port is streaming 112-byte frames whose "
                f"version word is {seen}, expected {accepted}")
    return (f"no UPS frame arrived after {received} byte(s); the port is streaming "
            f"something whose version word is not {accepted}")


# ----------------------------------------------------------------------
# Backends
# ----------------------------------------------------------------------

class SerialBackend:
    """Raw serial transport; one line in, one line out."""

    def __init__(self, port, baud=9600, timeout=0.2, encoding='utf-8',
                 terminator='\n'):
        """Remember the port settings; nothing is opened until open()."""
        self.port = port
        self.baud = baud
        self.timeout = timeout
        self.encoding = encoding
        # What goes after every text write. Every board on this rig reads a line, so
        # the newline is what ends the command.
        self.terminator = terminator
        self._conn = None

    def open(self):
        """Open the serial port 8-N-1 with the configured baud and read timeout."""
        # 8-N-1 is what every device on this rig speaks, and what pyserial defaults
        # to; it is written out so the setting is visible rather than assumed.
        self._conn = serial.Serial(port=self.port, baudrate=self.baud,
                                   bytesize=serial.EIGHTBITS, parity=serial.PARITY_NONE,
                                   stopbits=serial.STOPBITS_ONE, timeout=self.timeout)

    def close(self):
        """Close the port and forget the handle, whatever the driver says."""
        # The handle is dropped before the close is attempted: a port whose USB device
        # was yanked can throw out of close(), and a backend that kept the handle would
        # report itself open for the rest of the session - a USB-serial instrument left
        # that way only comes back after it is power cycled.
        connection, self._conn = self._conn, None
        if connection is None:
            return
        try:
            if connection.is_open:
                connection.close()
        except Exception:
            pass

    @property
    def is_open(self):
        """True while the serial port is open."""
        return bool(self._conn and self._conn.is_open)

    def check_alive(self):
        """Ask the driver about the port without writing to it; raises when it is gone."""
        if not self._conn or not self._conn.is_open:
            raise RuntimeError("port is closed")
        self._conn.in_waiting

    def write(self, data: str):
        """Send one text line, ending with the terminator the board expects."""
        self._conn.write((data + self.terminator).encode(self.encoding, errors='replace'))

    def write_bytes(self, data: bytes):
        """Send bytes exactly as given: no terminator, no encoding.

        A binary frame - a 0x00 is data, not something to strip - has to go out
        untouched, which is why this is a separate call from write().
        """
        self._conn.write(bytes(data))

    def read(self, n=256) -> str:
        """Read one line (up to `n` bytes) and return it without the terminator."""
        return self._conn.readline(n).decode(self.encoding, errors='replace').strip()

    def read_available(self) -> str:
        """Whatever the port has buffered right now, ending wherever it ends.

        read() waits for a line feed; a board that prints its own progress may not
        send one, so this returns the bytes that are there and nothing else.
        """
        waiting = self._conn.in_waiting
        if not waiting:
            return ""
        return self._conn.read(waiting).decode(self.encoding, errors='replace')

    def reset_input_buffer(self):
        """Throw away what is already buffered, so an old answer is never read as new."""
        self._conn.reset_input_buffer()

    def read_ups_value(self, field_name: str, should_abort=None):
        """Read one value out of the UPS's continuous binary packet stream."""
        # The field name is typed into the step table by hand, so its case is not
        # trusted: UPS_MB_SOC, ups_mb_soc and Ups_MB_Soc all name the same field.
        wanted = UPS_FIELD_LOOKUP.get((field_name or "").strip().lower())
        if wanted is None:
            raise ValueError(
                f"Unknown UPS data field '{field_name}'. "
                f"Expected one of: {', '.join(UPS_READ_FIELDS)}")

        if should_abort and should_abort():
            return None

        # The UPS streams on its own clock, so the port can be delivering a frame
        # that was produced before this step asked - a load switch read back one
        # frame late on the bench. Clearing the port drops what is already queued;
        # the settle lets the frame the adapter had latched finish arriving, and
        # the second clear drops that one too instead of reading it as the answer.
        self._conn.reset_input_buffer()
        time.sleep(UPS_SETTLE_SEC)
        self._conn.reset_input_buffer()
        # What arrives from here on was produced for this read, so the step cannot
        # answer with the state from before it ran.
        time.sleep(UPS_FRESH_WAIT_SEC)

        data = bytearray()
        received = 0
        # Three frame lengths cover two whole frames at any alignment, which is what
        # the error needs to tell a frame this station refuses from silence or text.
        sample = bytearray()
        sample_limit = UPS_FRAME_WINDOW + UPS_PACKET_SIZE
        for _attempt in range(UPS_FRAME_ATTEMPTS):
            if should_abort and should_abort():
                return None

            # A frame that straddles two reads is kept rather than purged, so a
            # slow stream is completed instead of being restarted each attempt.
            chunk = self._conn.read(max(1, min(UPS_PACKET_SIZE,
                                               UPS_FRAME_WINDOW - len(data))))
            received += len(chunk)
            if len(sample) < sample_limit:
                sample.extend(chunk[:sample_limit - len(sample)])
            data += chunk
            packet = find_ups_packet(bytes(data))
            if packet is not None:
                return packet[wanted]

            # Two whole frames and still no version word this station knows: not a
            # UPS (or the stream is corrupt). Start the next attempt from clean.
            if len(data) >= UPS_FRAME_WINDOW:
                data.clear()

        raise RuntimeError(_ups_stream_error(bytes(sample), received))


class VisaBackend:
    """VISA transport for instruments behind a GPIB/USB-TMC resource."""

    # How long one read may wait. A measurement the instrument runs itself takes
    # seconds: :MEASure:RESistance? on an open circuit autoranges and integrates for
    # a while, and 5 s is what the tester allowed it. A shorter one fails the step on
    # the instrument's first honest answer.
    TIMEOUT_MS = 5000

    # What the health check pays when an instrument has gone silent, so a missing DMM
    # does not hold up every cycle by the measurement allowance above.
    PROBE_TIMEOUT_MS = 1000

    def __init__(self, resource_name, resource_manager=None):
        """Remember the VISA resource; the session is opened by open()."""
        self.resource = resource_name
        self._conn = None
        # One ResourceManager for the whole application: building a new one per
        # instrument re-scans every VISA layer on Windows and costs about a second.
        self._rm = resource_manager
        self._timeout_ms = self.TIMEOUT_MS

    def open(self):
        """Open the VISA resource with the measurement timeout."""
        if pyvisa is None:
            raise RuntimeError("pyvisa is not installed; VISA instruments are unavailable")
        if self._rm is None:
            self._rm = pyvisa.ResourceManager()
        self._conn = self._rm.open_resource(self.resource)
        self._conn.timeout = self._timeout_ms

    def set_timeout(self, timeout_ms):
        """Change how long a read may wait, for the calls that need a different one."""
        self._timeout_ms = int(timeout_ms)
        if self._conn is not None:
            self._conn.timeout = self._timeout_ms

    def close(self):
        """Close the VISA session and forget it, whatever the driver says."""
        # Same rule as the serial backend: the session is forgotten first, so a close
        # that throws cannot leave this backend claiming to be open.
        connection, self._conn = self._conn, None
        if connection is None:
            return
        try:
            connection.close()
        except Exception:
            pass

    @property
    def is_open(self):
        """True while the VISA session is open."""
        return self._conn is not None

    def write(self, data: str):
        """Send one text command (the instrument's own terminator ends it)."""
        self._conn.write(data)

    def write_bytes(self, data: bytes):
        """Send bytes exactly as given, for a binary frame."""
        self._conn.write_raw(bytes(data))

    def read(self, _=None) -> str:
        """Read the instrument's answer, waiting up to the session timeout."""
        return self._conn.read().strip()

    def reset_input_buffer(self):
        """Discard whatever the instrument has already sent and nobody read."""
        if self._conn is not None:
            self._conn.clear()


class DeviceAdapter:
    """A connected instrument: write/read/query over whichever backend its port needs."""

    def __init__(self, device_slot, manufacturer, model, serial_number, baud=9600,
                 timeout=1.0, log_fn=None, identify=True, terminator='\n'):
        """Hold the instrument's identification; no port is open until open()."""
        self.device_slot = device_slot
        self.manufacturer = manufacturer
        self.model = model
        self.serial_number = serial_number
        self.baud = baud
        self.timeout = timeout
        self._log = log_fn or (lambda _msg: None)
        self._backend = None
        self.port = None
        self.answers_identification = False
        # False for a device that is not an instrument and must not be sent *IDN? -
        # an unknown line down its port is a command it may try to obey.
        self.identify = identify
        # What goes after every text write; empty for a board that takes a bare value.
        self.terminator = terminator
        self.lock = threading.RLock()

    # -- lifecycle ------------------------------------------------------

    def open(self, port: str, resource_manager=None):
        """Open `port` on the backend its name implies, then ask the instrument who it is."""
        with self.lock:
            if self._backend and self._backend.is_open:
                self.close()

            if port.upper().startswith("COM"):
                backend = SerialBackend(port, baud=self.baud, timeout=self.timeout,
                                        terminator=self.terminator)
            elif any(port.upper().startswith(prefix)
                     for prefix in ("USB", "GPIB", "TCPIP", "ASRL", "PXI", "VXI")):
                backend = VisaBackend(port, resource_manager=resource_manager)
            else:
                raise ValueError(f"Unsupported port: {port}")

            backend.open()
            self._backend = backend
            self.port = port
            self._log(f"[{self.device_slot}] Connected on {port}")
        if self.identify:
            self._query_device_info()

    def close(self):
        """Close the backend and forget the port."""
        with self.lock:
            if self._backend:
                try:
                    self._backend.close()
                except Exception:
                    pass
            self._backend = None
            self.port = None
            self._log(f"[{self.device_slot}] Disconnected")

    def _query_device_info(self):
        """Ask the instrument who it is; the reply also proves it answers *IDN?."""
        try:
            resp = self.query("*IDN?")
        except Exception:
            return
        if not resp:
            return
        self.answers_identification = True
        parts = resp.split(",")
        self.manufacturer = parts[0] if len(parts) > 0 else ""
        self.model = parts[1] if len(parts) > 1 else ""
        self.serial_number = parts[2] if len(parts) > 2 else ""

    # -- I/O ------------------------------------------------------------

    def write(self, data: str):
        """Send one text command to the instrument."""
        with self.lock:
            if not self._backend:
                raise RuntimeError(f"[{self.device_slot}] Device is not connected")
            self._backend.write(data)

    def write_bytes(self, data: bytes):
        """Send a binary frame: no terminator, no encoding, every byte as given."""
        with self.lock:
            if not self._backend:
                raise RuntimeError(f"[{self.device_slot}] Device is not connected")
            write_bytes = getattr(self._backend, "write_bytes", None)
            if not callable(write_bytes):
                raise RuntimeError(
                    f"[{self.device_slot}] this connection cannot send raw bytes")
            write_bytes(bytes(data))

    def read(self, n=256) -> str:
        """Read one answer line; an empty string when the device is not connected."""
        with self.lock:
            if self._backend:
                return self._backend.read(n)
        return ""

    def read_available(self) -> str:
        """Collect what the device has buffered, without waiting for a line feed."""
        with self.lock:
            if not self._backend:
                raise RuntimeError(f"[{self.device_slot}] Device is not connected")
            read_available = getattr(self._backend, "read_available", None)
            if not callable(read_available):
                raise RuntimeError(
                    f"[{self.device_slot}] this connection cannot be read as a stream")
            return read_available()

    def reset_input_buffer(self):
        """Drop what the device has already sent, before a new read starts."""
        with self.lock:
            if not self._backend:
                raise RuntimeError(f"[{self.device_slot}] Device is not connected")
            reset = getattr(self._backend, "reset_input_buffer", None)
            if not callable(reset):
                raise RuntimeError(
                    f"[{self.device_slot}] this connection cannot discard its buffer")
            reset()

    def query(self, data: str, delay=0.1) -> str:
        """Write a command and read its answer, with the buffer cleared first.

        `delay` is how long the instrument is given to produce its first byte.
        """
        # One query is one exchange, so the lock is held across the write and the read.
        # Two callers that only lock each half can put two *IDN? down one session and
        # split the single reply between them - the one that finds the input empty then
        # waits out the whole VISA timeout and reports VI_ERROR_TMO.
        with self.lock:
            # An answer nobody read - the health check's *IDN? arriving after its read
            # had given up, for one - would otherwise be returned as the reply to this
            # question, and every read after it would stay one exchange behind.
            reset = getattr(self._backend, "reset_input_buffer", None)
            if callable(reset):
                try:
                    reset()
                except Exception:
                    # A session that cannot discard its buffer still answers the
                    # question below; failing here would cost a good measurement.
                    pass
            self.write(data)
            time.sleep(delay)
            return self.read()

    def read_ups_value(self, field_name: str, should_abort=None):
        """Read one field out of the UPS packet stream (serial backend only)."""
        with self.lock:
            if not self._backend:
                raise RuntimeError(f"[{self.device_slot}] Device is not connected")

            read_fn = getattr(self._backend, "read_ups_value", None)
            if not callable(read_fn):
                raise RuntimeError(f"[{self.device_slot}] READ_UPS requires a serial connection")

            return read_fn(field_name, should_abort=should_abort)

    @property
    def is_connected(self) -> bool:
        """True while the backend's port or session is open."""
        return bool(self._backend and self._backend.is_open)

    def probe(self):
        """
        Test the connection: ask the instrument who it is.

        Returns (connected, detail). An instrument that identified itself when it
        was connected must keep answering; one that never identifies itself is
        only judged by whether the port still takes a write and a read. A device
        that is not an instrument (identify=False) is only judged by its port.
        """
        if not self.identify:
            return self.probe_port()
        # A silent instrument would otherwise cost the whole measurement allowance on
        # every health-check cycle, so the question is asked with the short timeout.
        fast_probe = getattr(self._backend, 'set_timeout', None)
        if callable(fast_probe):
            fast_probe(VisaBackend.PROBE_TIMEOUT_MS)
        try:
            response = self.query("*IDN?")
        except Exception as exc:
            return False, str(exc)
        finally:
            if callable(fast_probe):
                fast_probe(VisaBackend.TIMEOUT_MS)
        if response:
            return True, response
        if self.answers_identification:
            return False, "no reply to *IDN?"
        return True, "port alive (instrument does not identify itself)"

    def probe_port(self):
        """
        Is the port still there? For a device that must not be written to.

        Nothing is sent: the driver is asked about the port, and a cable that has
        been pulled out answers that question with an error.
        """
        try:
            if not self._backend or not self._backend.is_open:
                return False, "not connected"
            self._backend.check_alive()
        except Exception as exc:
            return False, str(exc)
        return True, f"port alive ({self.port})"


# ----------------------------------------------------------------------
# USB HID relay board
# ----------------------------------------------------------------------

def _usb_relay_library():
    """Import pyhid_usb_relay on first use so a missing package is not fatal."""
    try:
        import pyhid_usb_relay
    except ImportError as exc:
        raise RuntimeError(
            "pyhid_usb_relay is not installed; install requirements.txt to drive "
            "the USB relay boards") from exc
    return pyhid_usb_relay


def list_usb_relay_devices():
    """The serial numbers of the USB relay boards currently attached."""
    try:
        import pyhid_usb_relay
    except ImportError:
        return []
    try:
        boards = pyhid_usb_relay.find(find_all=True)
    except Exception:
        # The library raises when no matching board is attached; the station then
        # simply finds no relay box.
        return []
    return sorted(board.serial for board in boards)


def normalize_usb_relay_serial(port) -> str:
    """The board serial carried by a USB relay 'port' value."""
    serial = str(port or "").strip()
    if not serial:
        raise ValueError("USB relay board requires a serial number")
    return serial


class USBRelay8Adapter:
    """An 8-channel USB HID relay board (dcttech USBRelay8), addressed by serial.

    The board is opened per step (lazy_per_step) and closed right after, because
    holding two handles open on one board interferes with itself. That is also why
    is_connected only says "the board was found": between steps there is nothing
    open, and probe() opens it for the health check instead.
    """

    lazy_per_step = True

    # The board reports its real relay bitmask, so TOGGLE verifies the read-back.
    verify_readback = True

    def __init__(self, device_slot: str, log_fn=None, channels: int = 8, port=None):
        """Bind to a board serial; the HID handle is opened per step."""
        self.device_slot = device_slot
        self._log = log_fn or (lambda _message: None)
        self._channels = int(channels)
        self._relay = None
        self.port = port

    # -- lifecycle ------------------------------------------------------

    def open(self, port=None):
        """Open the board with the programmed serial (`port` when given)."""
        if port:
            self.port = port
        serial = normalize_usb_relay_serial(self.port)
        library = _usb_relay_library()
        try:
            self._relay = library.find(serial=serial)
        except library.DeviceNotFoundError as exc:
            raise RuntimeError(
                f"[{self.device_slot}] USB relay board '{serial}' not found (the board "
                "must be a dcttech USBRelay with that serial programmed)") from exc
        self._log(f"[{self.device_slot}] USB relay connected (serial={serial})")

    def close(self):
        """Release the HID handle; dispose_resources is what actually frees the board."""
        if self._relay is not None:
            try:
                import usb.util
                usb.util.dispose_resources(self._relay.device)
            except Exception:
                pass
        self._relay = None
        # Keep self.port: it is the serial the next open() needs.

    @property
    def is_connected(self) -> bool:
        """True while a HID handle is held (the board is only open mid-step)."""
        return self._relay is not None

    def probe(self):
        """Open the board, read one relay and close it again - the health check."""
        was_open = self._relay is not None
        try:
            if not was_open:
                self.open()
            self.read_channel(1)
        except Exception as exc:
            self.close()
            return False, str(exc)
        if not was_open:
            self.close()
        return True, f"USB relay board {self.port} ({self._channels} channels)"

    # -- relays ---------------------------------------------------------

    def _check_channel(self, channel: int) -> int:
        """The channel number as an int, refusing anything outside the board's range."""
        channel = int(channel)
        if not 1 <= channel <= self._channels:
            raise ValueError(
                f"[{self.device_slot}] Relay channel must be 1..{self._channels}, "
                f"got {channel}")
        return channel

    def set_channel(self, channel: int, on: bool):
        """Switch one channel on or off (1-based channel number)."""
        if self._relay is None:
            raise RuntimeError(f"[{self.device_slot}] USB relay is not connected")
        channel = self._check_channel(channel)
        self._relay.set_state(channel, bool(on))
        self._log(f"[{self.device_slot}] Relay {channel} {'on' if on else 'off'}")

    def read_channel(self, channel: int) -> bool:
        """Read one channel's state back from the board's real bitmask."""
        if self._relay is None:
            raise RuntimeError(f"[{self.device_slot}] USB relay is not connected")
        channel = self._check_channel(channel)
        state = bool(self._relay.get_state(channel))
        self._log(f"[{self.device_slot}] Relay {channel} state={state}")
        return state

    def set_all(self, on: bool):
        """Switch every channel with one all-channels frame."""
        if self._relay is None:
            raise RuntimeError(f"[{self.device_slot}] USB relay is not connected")
        # The board takes a single all-channels frame, so this switches every relay
        # in one transaction instead of one frame per channel.
        self._relay.set_state("all", bool(on))
        self._log(f"[{self.device_slot}] All relays {'on' if on else 'off'}")


def relay_port_is_modbus(port) -> bool:
    """True when a relay board's 'port' is a serial port rather than a HID serial.

    The USB HID boards are addressed by the serial programmed into them (SkdR1) and
    have no port at all; the Modbus boards are ordinary serial ports (COM5, or an
    ASRL resource when VISA is what opened them).
    """
    text = (port or "").strip().upper()
    return text.startswith("COM") or text.startswith("ASRL")


class ModbusRelayAdapter:
    """A relay board on a serial port, spoken to with Modbus RTU (CH343 USB-serial).

    Ported from BTS's RelayAdapter. The board is kept open between steps, and its
    read-back is not trusted for pass/fail: TOGGLE records the state it asked for,
    because the Modbus read-back semantics have not been proven on the bench.
    """

    verify_readback = False

    def __init__(self, device_slot: str, log_fn=None, channels: int = 8,
                 slave: int = 1, baudrate: int = 9600, read_timeout: float = 0.2):
        """Remember the Modbus settings; the serial port is opened by open()."""
        self.device_slot = device_slot
        self._log = log_fn or (lambda _message: None)
        self._channels = int(channels)
        self._slave = int(slave)
        self._baudrate = int(baudrate)
        self._read_timeout = float(read_timeout)
        self._board = None
        self.port = None

    # -- lifecycle ------------------------------------------------------

    def open(self, port=None):
        """Open the serial port and prove the board answers at its slave address."""
        if port:
            self.port = port
        board = RelayBoard(self.port, slaveaddress=self._slave,
                           channels=self._channels, baudrate=self._baudrate,
                           read_timeout=self._read_timeout)
        try:
            # A board that does not answer is not connected; this also proves the
            # slave address is right before anything is switched.
            board.read_relay(1)
        except Exception:
            board.close()
            raise
        self._board = board
        self._log(f"[{self.device_slot}] Modbus relay connected on {self.port}")

    def close(self):
        """Close the relay board's serial port and forget the board handle."""
        if self._board is not None:
            self._board.close()
            self._board = None
        # Keep self.port: it is what the next open() needs.

    @property
    def is_connected(self) -> bool:
        """True while the board's serial port is held open."""
        return self._board is not None

    def probe(self):
        """Read one channel - a Modbus read, never a command the board could obey."""
        if self._board is None:
            return False, "not connected"
        try:
            self._board.read_relay(1)
        except Exception as exc:
            return False, str(exc)
        return True, f"Modbus relay board {self.port} ({self._channels} channels)"

    # -- relays ---------------------------------------------------------

    def set_channel(self, channel: int, on: bool):
        """Switch one channel on or off (1-based channel number)."""
        if self._board is None:
            raise RuntimeError(f"[{self.device_slot}] relay board is not connected")
        self._board.set_relay(channel, bool(on))
        self._log(f"[{self.device_slot}] Relay {channel} {'on' if on else 'off'}")

    def read_channel(self, channel: int) -> bool:
        """Read back one channel's state from the board's coil register."""
        if self._board is None:
            raise RuntimeError(f"[{self.device_slot}] relay board is not connected")
        state = self._board.read_relay(channel)
        self._log(f"[{self.device_slot}] Relay {channel} state={state}")
        return state

    def set_all(self, on: bool):
        """Switch every channel at once with the board's all-on / all-off command."""
        if self._board is None:
            raise RuntimeError(f"[{self.device_slot}] relay board is not connected")
        if on:
            self._board.open_all()
        else:
            self._board.close_all()
        self._log(f"[{self.device_slot}] All relays {'on' if on else 'off'}")


# ----------------------------------------------------------------------
# MCP2221 I2C bridge
# ----------------------------------------------------------------------

class MCPService:
    """Drive the MCP2221 and its I2C targets (BMS 0x08, fuel gauge 0x55)."""

    CONNECT_RETRIES = 3
    CONNECT_COOLDOWN_SEC = 3.0

    def __init__(self, log_fn=None):
        """Start disabled; enable() is what makes the bridge wanted."""
        self.log = log_fn or (lambda _message, _level="INFO": None)
        self.mcp = None
        self.mcp_slaves = {}
        self._lock = threading.RLock()
        self._enabled = False
        self._status = "Disconnected"
        self._i2c_speed = 100000
        self._next_connect_attempt_at = 0.0

    # -- state ----------------------------------------------------------

    def is_enabled(self) -> bool:
        """True when the current program uses the bridge at all."""
        with self._lock:
            return self._enabled

    def is_connected(self) -> bool:
        """True when the bridge is wanted and its device handle is open."""
        with self._lock:
            return self._enabled and self.mcp is not None

    def get_status(self) -> str:
        """The human-readable status text ('Disconnected', 'Scanning', ...)."""
        with self._lock:
            return self._status

    def _set_status(self, status: str):
        """Record the status text when it changed (lock held by the caller's path)."""
        with self._lock:
            if self._status == status:
                return
            self._status = status

    # -- lifecycle ------------------------------------------------------

    def enable(self, i2c_speed: int = 100000):
        """Mark the bridge as needed and remember the I2C clock to open it with."""
        with self._lock:
            self._enabled = True
            self._i2c_speed = int(i2c_speed)
        self._set_status("Scanning")

    def disable(self):
        """Forget the bridge: close its slaves and its handle, and stay off until enabled."""
        with self._lock:
            self._enabled = False
            self._reset_connection()
        self._set_status("Disconnected")

    def connect(self, force: bool = False) -> bool:
        """Open the MCP2221, retrying a few times; a failure backs off for a cool-down.

        `force` skips the cool-down, for the paths that want to try right now (a
        health check, a new run). A failed open sets _next_connect_attempt_at so the
        periodic check does not hammer a board that is not plugged in.
        """
        with self._lock:
            if not self._enabled:
                return False
            if self.mcp is not None:
                return True

            now = time.monotonic()
            if not force and now < self._next_connect_attempt_at:
                return False

            if EasyMCP2221 is None:
                self.log("[MCPService] EasyMCP2221 is not installed", "ERROR")
                self._next_connect_attempt_at = now + self.CONNECT_COOLDOWN_SEC
                return False

            self.mcp = None
            self.mcp_slaves.clear()
            last_error = None
            for attempt in range(1, self.CONNECT_RETRIES + 1):
                try:
                    self.mcp = EasyMCP2221.Device()
                    self.mcp.I2C_speed(self._i2c_speed)
                    self._next_connect_attempt_at = 0.0
                    self.log("[MCPService] Connected: chip=MCP2221", "INFO")
                    return True
                except Exception as exc:
                    last_error = exc
                    self.mcp = None
                    if attempt < self.CONNECT_RETRIES:
                        time.sleep(0.2 * attempt)

            self._next_connect_attempt_at = time.monotonic() + self.CONNECT_COOLDOWN_SEC
            self.log(f"[MCPService] Connect failed: error={last_error}", "WARNING")
            return False

    def verify(self) -> bool:
        """True when the MCP2221 handle still answers."""
        with self._lock:
            if not self._enabled or self.mcp is None:
                return False
            try:
                self.mcp.I2C_speed(self._i2c_speed)
                return True
            except Exception as exc:
                self.log(f"[MCPService] Handle lost: error={exc}", "WARNING")
                self._reset_connection()
                return False

    def check_connection(self, unit: int) -> bool:
        """True when the I2C target at `unit` answers."""
        if not self._ensure_connected():
            return False
        try:
            with self._lock:
                if not self._enabled or self.mcp is None:
                    return False
                # force=True so a chip that does not answer comes back as False;
                # a bridge that has gone away still raises (OSError / TimeoutError).
                slave = self.mcp.I2C_Slave(unit, force=True, reg_bytes=1)
                return bool(slave.is_present())
        except MCP_NOT_ACK:
            return False
        except Exception as exc:
            # Windows re-enumerates the MCP2221 (a replug, or a hub reset when the
            # board is powered) and the old handle then answers nothing: the chip
            # reads as missing and the panel stays red until the app restarts.
            # Drop the handle so the next pass opens the device again; this pass
            # reports the target missing either way.
            self.log(f"[MCPService] Bridge lost: error={exc}", "WARNING")
            self._reset_connection()
            return False

    def _ensure_connected(self) -> bool:
        """Connect on demand (respecting the cool-down) for a register operation."""
        if not self.is_enabled():
            return False
        return self.is_connected() or self.connect(force=False)

    def _reset_connection(self):
        """Drop the handles after a runtime I/O failure, keeping the service enabled."""
        self.close_all_slaves()
        if self.mcp:
            close_fn = getattr(self.mcp, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
            self.mcp = None

    # -- register access ------------------------------------------------

    def _get_or_create_slave(self, unit: int, reg_bytes: int = 1, reg_byteorder: str = "little"):
        """The cached I2C_Slave handle for (address, register width, byte order), opening it once."""
        reg_bytes = int(reg_bytes)
        if reg_bytes <= 0:
            raise ValueError("reg_bytes must be greater than zero")
        reg_byteorder = str(reg_byteorder).lower()
        if reg_byteorder not in ("little", "big"):
            raise ValueError(f"Unsupported register byte order: {reg_byteorder}")

        key = (int(unit), reg_bytes, reg_byteorder)
        slave = self.mcp_slaves.get(key)
        if slave is not None:
            return slave

        # force=True skips the constructor's presence check so a run can start
        # with only the MCP2221 present; a missing target is reported instead.
        slave = self.mcp.I2C_Slave(unit, force=True, reg_bytes=reg_bytes,
                                  reg_byteorder=reg_byteorder)
        self.mcp_slaves[key] = slave
        try:
            present = slave.is_present()
        except Exception:
            present = False
        if not present:
            self.log(f"[MCPService] No device found at address 0x{unit:02X}", "WARNING")
        return slave

    def prepare_slaves_from_steps(self, addresses) -> bool:
        """Create the slave handles for a run up front, so a bad address fails early."""
        if not self._ensure_connected():
            self.log("[MCPService] Slave preload skipped: not connected", "ERROR")
            return False

        try:
            with self._lock:
                for address in sorted(set(int(a) for a in addresses)):
                    self._get_or_create_slave(address)
        except Exception as exc:
            self.log(f"[MCPService] Slave preload failed: error={exc}", "ERROR")
            self._reset_connection()
            return False
        return True

    def close_all_slaves(self):
        """Close and forget every cached I2C target handle."""
        with self._lock:
            for key, slave in list(self.mcp_slaves.items()):
                try:
                    close_fn = getattr(slave, "close", None)
                    if callable(close_fn):
                        close_fn()
                except Exception:
                    pass
                finally:
                    self.mcp_slaves.pop(key, None)

    def read_register(self, unit, register, length, reg_bytes=1, byte_order='little'):
        """Read an unsigned raw value using the requested register address format."""
        if not self._ensure_connected():
            return None
        try:
            with self._lock:
                if not self._enabled or self.mcp is None:
                    return None
                slave = self._get_or_create_slave(unit, reg_bytes)
                data = slave.read_register(register, length)
            return int.from_bytes(data, byteorder=byte_order, signed=False)
        except Exception as exc:
            self.log(f"[MCPService] Read failed: unit={unit}, register={register}, "
                     f"length={length}, error={exc}", "ERROR")
            self._reset_connection()
            return None

    def write_register(self, unit, register, data, reg_bytes=1, byte_order='little') -> bool:
        """Write one byte using the requested register address format."""
        if not self._ensure_connected():
            self.log("[MCPService] Write rejected: not connected", "ERROR")
            return False
        try:
            if not isinstance(data, int) or not 0 <= data <= 0xFF:
                raise ValueError(f"MCP write data must be a byte (0-255), got {data!r}")
            with self._lock:
                if not self._enabled or self.mcp is None:
                    return False
                slave = self._get_or_create_slave(unit, reg_bytes)
                slave.write_register(register, data)
            return True
        except Exception as exc:
            self.log(f"[MCPService] Write failed: unit={unit}, register={register}, "
                     f"error={exc}", "ERROR")
            self._reset_connection()
            return False

    def read_bytes(self, unit, register, length, reg_bytes=1):
        """Read raw bytes; None when the chip does not acknowledge.

        A chip that is writing its flash NACKs its own registers for a while, so a
        refused read is reported to the caller (which polls) instead of tearing the
        MCP2221 handle down and reconnecting.
        """
        if not self._ensure_connected():
            return None
        try:
            with self._lock:
                if not self._enabled or self.mcp is None:
                    return None
                slave = self._get_or_create_slave(unit, reg_bytes)
                return bytes(slave.read_register(register, length))
        except MCP_NOT_ACK:
            return None
        except Exception as exc:
            self.log(f"[MCPService] Read failed: unit={unit}, register={register}, "
                     f"length={length}, error={exc}", "ERROR")
            self._reset_connection()
            return None

    def write_bytes(self, unit, register, data) -> bool:
        """Write register + data in one transaction; False when the chip refuses it."""
        if not self._ensure_connected():
            self.log("[MCPService] Write rejected: not connected", "ERROR")
            return False
        payload = bytes(data)
        if not payload:
            raise ValueError("MCP write needs at least one data byte")
        try:
            with self._lock:
                if not self._enabled or self.mcp is None:
                    return False
                slave = self._get_or_create_slave(unit)
                slave.write_register(register, payload)
            return True
        except MCP_NOT_ACK:
            return False
        except Exception as exc:
            self.log(f"[MCPService] Write failed: unit={unit}, register={register}, "
                     f"error={exc}", "ERROR")
            self._reset_connection()
            return False

    def write_subcommand(self, unit, subcommand) -> bool:
        """Write a 16-bit subcommand to 0x3E (low byte) and 0x3F (high byte).

        Both bytes go out in one I2C transaction, so the target reads them as one
        subcommand rather than as two register writes.
        """
        if not self._ensure_connected():
            self.log("[MCPService] Subcommand write rejected: not connected", "ERROR")
            return False
        if not isinstance(subcommand, int) or not 0 <= subcommand <= 0xFFFF:
            raise ValueError(f"MCP subcommand must be 0-0xFFFF, got {subcommand!r}")
        low = subcommand & 0xFF
        high = (subcommand >> 8) & 0xFF
        try:
            with self._lock:
                if not self._enabled or self.mcp is None:
                    return False
                slave = self._get_or_create_slave(unit)
                slave.write_register(0x3E, bytes([low, high]))
            return True
        except Exception as exc:
            self.log(f"[MCPService] Subcommand write failed: unit={unit}, "
                     f"subcommand=0x{subcommand:04X}, error={exc}", "ERROR")
            self._reset_connection()
            return False

    def write_register_with_fallback(self, unit, register, data,
                                     fallback_unit=0x0B) -> bool:
        """Write a byte, retrying once at fallback_unit when the chip refuses.

        The BQ34110 answers at 0x0B while it is in ROM mode, so a write that is
        not acknowledged at its normal address is tried there before it counts as
        a failure.
        """
        if not self._ensure_connected():
            self.log("[MCPService] Write rejected: not connected", "ERROR")
            return False
        if not isinstance(data, int) or not 0 <= data <= 0xFF:
            raise ValueError(f"MCP write data must be a byte (0-255), got {data!r}")
        for address in (unit, fallback_unit):
            try:
                with self._lock:
                    if not self._enabled or self.mcp is None:
                        return False
                    slave = self._get_or_create_slave(address)
                    slave.write_register(register, data)
                return True
            except MCP_NOT_ACK:
                continue
        return False

    def read_register_with_fallback(self, unit, register, length, fallback_unit=0x0B):
        """Read bytes, retrying once at fallback_unit when the chip refuses."""
        if not self._ensure_connected():
            return None
        for address in (unit, fallback_unit):
            try:
                with self._lock:
                    if not self._enabled or self.mcp is None:
                        return None
                    slave = self._get_or_create_slave(address)
                    data = slave.read_register(register, length)
                return int.from_bytes(data, byteorder='little', signed=False)
            except MCP_NOT_ACK:
                continue
        return None

    def shutdown(self):
        """Station shutdown hook: release the bridge and leave it disabled."""
        self.disable()
