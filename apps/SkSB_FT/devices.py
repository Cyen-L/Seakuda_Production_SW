"""Instrument backends and the MCP2221 I2C bridge.

Ported from BTS (infrastructure/serial_adapter.py, visa_adapter.py,
device_adapter.py and app/services/mcp_service.py), trimmed to the device
families the FT station drives: serial and VISA instruments (DMM/PSU/ELD/UPS)
and the MCP2221 I2C bridge for the BMS (0x08) and fuel gauge (0x55).

The MCP service no longer runs its own reconnect thread: the station's
five-second health check drives connect/probe, so there is one clock, not two.
"""
from __future__ import annotations

import struct
import threading
import time

import serial

try:
    import pyvisa
except Exception:  # pragma: no cover - a rig without VISA still drives serial devices
    pyvisa = None

try:
    import EasyMCP2221
except Exception:  # pragma: no cover - a rig without an MCP2221 still runs
    EasyMCP2221 = None


# ----------------------------------------------------------------------
# UPS binary packet
# ----------------------------------------------------------------------

UPS_PACKET_FORMAT = "<31h"
UPS_PACKET_SIZE = struct.calcsize(UPS_PACKET_FORMAT)
UPS_PACKET_FIELDS = (
    "Vac_rms_raw", "Vpack_raw", "MB_BMS_fetsON", "sw_fault", "temp_BBchg_raw",
    "Ibat_raw", "fet_status", "sw_fault_code", "Pac_avg_raw", "Vpack_BB_raw",
    "bms_ok", "UPS_ST_raw", "Vhv_serial_raw", "Ibat_BB_raw", "Vlv_raw",
    "temp_TF_raw", "max_cell_temp", "max_cell_temp_BB", "max_int_temp",
    "max_int_temp_BB", "max_cell_volt_raw", "max_cell_volt_BB_raw",
    "min_cell_volt_raw", "min_cell_volt_BB_raw", "soc", "safety_fault",
    "bb_chg_status", "mb_nack_cntr", "i2ca_cntr", "p_usbc", "SW_ver_raw",
)

UPS_PROCESSED_FIELDS = (
    "ups_state", "ups_ac_v", "ups_ac_p", "ups_mb_soc", "ups_mb_v", "ups_mb_i",
    "ups_bb_v", "ups_bb_i", "ups_vlv", "ups_vhv", "ups_temp_tf", "ups_mb_tcell",
    "ups_mb_tint", "ups_mb_vcellmax", "ups_mb_vcellmin", "ups_bb_tcell",
    "ups_bb_tint", "ups_bb_vcellmax", "ups_bb_vcellmin",
)

UPS_READ_FIELDS = UPS_PACKET_FIELDS + UPS_PROCESSED_FIELDS


def parse_ups_packet(data: bytes) -> dict:
    """Decode a 62-byte UPS packet and expose raw and engineering-unit values."""
    packet = dict(zip(UPS_PACKET_FIELDS, struct.unpack(UPS_PACKET_FORMAT, data)))
    packet.update({
        "ups_state": round(packet["UPS_ST_raw"] * 0.1, 1),
        "ups_ac_v": round(packet["Vac_rms_raw"] * 0.1, 1),
        "ups_ac_p": round(packet["Pac_avg_raw"] * 0.1, 1),
        "ups_mb_soc": packet["soc"],
        "ups_mb_v": round(packet["Vpack_raw"] * 0.1, 1),
        "ups_mb_i": round(packet["Ibat_raw"] * 0.1, 1),
        "ups_bb_v": round(packet["Vpack_BB_raw"] * 0.1, 1),
        "ups_bb_i": round(packet["Ibat_BB_raw"] * 0.1, 1),
        "ups_vlv": round(packet["Vlv_raw"] * 0.1, 1),
        "ups_vhv": round(packet["Vhv_serial_raw"] * 0.00080566 * 400, 1),
        "ups_temp_tf": round(packet["temp_TF_raw"] * 0.1, 1),
        "ups_mb_tcell": round(packet["max_cell_temp"], 1),
        "ups_mb_tint": round(packet["max_int_temp"], 1),
        "ups_mb_vcellmax": round(packet["max_cell_volt_raw"] * 0.1, 1),
        "ups_mb_vcellmin": round(packet["min_cell_volt_raw"] * 0.1, 1),
        "ups_bb_tcell": round(packet["max_cell_temp_BB"], 1),
        "ups_bb_tint": round(packet["max_int_temp_BB"], 1),
        "ups_bb_vcellmax": round(packet["max_cell_volt_BB_raw"] * 0.1, 1),
        "ups_bb_vcellmin": round(packet["min_cell_volt_BB_raw"] * 0.1, 1),
    })
    return packet


# ----------------------------------------------------------------------
# Backends
# ----------------------------------------------------------------------

class SerialBackend:
    """Raw serial transport; one line in, one line out."""

    def __init__(self, port, baud=9600, timeout=0.2, encoding='utf-8'):
        self.port = port
        self.baud = baud
        self.timeout = timeout
        self.encoding = encoding
        self._conn = None

    def open(self):
        self._conn = serial.Serial(port=self.port, baudrate=self.baud, timeout=self.timeout)

    def close(self):
        if self._conn and self._conn.is_open:
            self._conn.close()

    @property
    def is_open(self):
        return bool(self._conn and self._conn.is_open)

    def write(self, data: str):
        self._conn.write((data + '\n').encode(self.encoding, errors='replace'))

    def read(self, n=256) -> str:
        return self._conn.readline(n).decode(self.encoding, errors='replace').strip()

    def read_ups_value(self, field_name: str, should_abort=None):
        """Read one value out of the UPS's continuous binary packet stream."""
        if field_name not in UPS_READ_FIELDS:
            raise ValueError(
                f"Unknown UPS data field '{field_name}'. "
                f"Expected one of: {', '.join(UPS_READ_FIELDS)}")

        while True:
            if should_abort and should_abort():
                return None

            self._conn.reset_input_buffer()
            data = self._conn.read(UPS_PACKET_SIZE)
            if len(data) < UPS_PACKET_SIZE:
                continue

            try:
                packet = parse_ups_packet(data)
            except struct.error:
                continue

            return packet[field_name]


class VisaBackend:
    """VISA transport for instruments behind a GPIB/USB-TMC resource."""

    def __init__(self, resource_name):
        self.resource = resource_name
        self._conn = None
        self._rm = None

    def open(self):
        if pyvisa is None:
            raise RuntimeError("pyvisa is not installed; VISA instruments are unavailable")
        self._rm = pyvisa.ResourceManager()
        self._conn = self._rm.open_resource(self.resource)
        self._conn.timeout = 5000  # 5-second timeout to prevent indefinite hangs

    def close(self):
        if self._conn:
            self._conn.close()
        self._conn = None

    @property
    def is_open(self):
        return self._conn is not None

    def write(self, data: str):
        self._conn.write(data)

    def read(self, _=None) -> str:
        return self._conn.read().strip()


class DeviceAdapter:
    """A connected instrument: write/read/query over whichever backend its port needs."""

    def __init__(self, device_slot, manufacturer, model, serial_number, baud=9600,
                 timeout=1.0, log_fn=None):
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
        self.lock = threading.RLock()

    # -- lifecycle ------------------------------------------------------

    def open(self, port: str):
        with self.lock:
            if self._backend and self._backend.is_open:
                self.close()

            if port.upper().startswith("COM"):
                backend = SerialBackend(port, baud=self.baud, timeout=self.timeout)
            elif any(port.upper().startswith(prefix)
                     for prefix in ("USB", "GPIB", "TCPIP", "ASRL", "PXI", "VXI")):
                backend = VisaBackend(port)
            else:
                raise ValueError(f"Unsupported port: {port}")

            backend.open()
            self._backend = backend
            self.port = port
            self._log(f"[{self.device_slot}] Connected on {port}")
        self._query_device_info()

    def close(self):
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
        with self.lock:
            if not self._backend:
                raise RuntimeError(f"[{self.device_slot}] Device is not connected")
            self._backend.write(data)

    def read(self, n=256) -> str:
        with self.lock:
            if self._backend:
                return self._backend.read(n)
        return ""

    def query(self, data: str, delay=0.1) -> str:
        self.write(data)
        time.sleep(delay)
        return self.read()

    def read_ups_value(self, field_name: str, should_abort=None):
        with self.lock:
            if not self._backend:
                raise RuntimeError(f"[{self.device_slot}] Device is not connected")

            read_fn = getattr(self._backend, "read_ups_value", None)
            if not callable(read_fn):
                raise RuntimeError(f"[{self.device_slot}] READ_UPS requires a serial connection")

            return read_fn(field_name, should_abort=should_abort)

    @property
    def is_connected(self) -> bool:
        return bool(self._backend and self._backend.is_open)

    def probe(self):
        """
        Test the connection: ask the instrument who it is.

        Returns (connected, detail). An instrument that identified itself when it
        was connected must keep answering; one that never identifies itself is
        only judged by whether the port still takes a write and a read.
        """
        try:
            response = self.query("*IDN?")
        except Exception as exc:
            return False, str(exc)
        if response:
            return True, response
        if self.answers_identification:
            return False, "no reply to *IDN?"
        return True, "port alive (instrument does not identify itself)"


# ----------------------------------------------------------------------
# MCP2221 I2C bridge
# ----------------------------------------------------------------------

class MCPService:
    """Drive the MCP2221 and its I2C targets (BMS 0x08, fuel gauge 0x55)."""

    CONNECT_RETRIES = 3
    CONNECT_COOLDOWN_SEC = 3.0

    def __init__(self, log_fn=None):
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
        with self._lock:
            return self._enabled

    def is_connected(self) -> bool:
        with self._lock:
            return self._enabled and self.mcp is not None

    def get_status(self) -> str:
        with self._lock:
            return self._status

    def _set_status(self, status: str):
        with self._lock:
            if self._status == status:
                return
            self._status = status

    # -- lifecycle ------------------------------------------------------

    def enable(self, i2c_speed: int = 100000):
        with self._lock:
            self._enabled = True
            self._i2c_speed = int(i2c_speed)
        self._set_status("Scanning")

    def disable(self):
        with self._lock:
            self._enabled = False
            self._reset_connection()
        self._set_status("Disconnected")

    def connect(self, force: bool = False) -> bool:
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
                self.mcp.I2C_Slave(unit, reg_bytes=1)
            return True
        except Exception:
            return False

    def _ensure_connected(self) -> bool:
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

    def shutdown(self):
        self.disable()
