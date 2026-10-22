"""Device discovery, connection and health checks for the FT station.

Trimmed from BTS's DeviceManager: only the device families the FT programs use
are recognised - serial/VISA instruments (DMM/PSU/ELD/UPS) and the MCP2221 I2C
bridge. The relay boxes, BPS/CAN supplies, RMC and DSP flashing are not part of
this station, so they are not here.

This module is Qt-free: it does blocking I/O and is driven from a worker thread
by station.py.
"""
from __future__ import annotations

import re
import time

import serial
import serial.tools.list_ports

import expressions
from devices import DeviceAdapter, MCPService

try:
    import pyvisa
except Exception:  # pragma: no cover
    pyvisa = None

# Instrument types the station can connect, and the prefix their auto-numbered
# name carries (DMM1, PSU1, ...). The step table's Device column names them.
DEVICE_TYPES = ("DMM", "UPS", "PSU", "ELD")

# (manufacturer, model, device type) recognised on a port that identifies itself.
AUTO_CONNECT_RULES = (
    ("Rigol Technologies", "DM3058E", "DMM"),
    ("ITECH", "IT6154", "PSU"),
    ("ITECH Ltd.", "IT8702", "ELD"),
    ("GWInstek", "APS7100", "PSU"),
    ("GWInstek", "GPM8213", "ELD"),
    ("ITECH Electronics", "IT6952A", "PSU"),
)

# Baud rates tried while identifying a serial port.
PROBE_BAUDS = (9600, 115200, 57600, 38400, 19200, 4800)

DEFAULT_PARAMS = {
    "DMM": {"baudrate": 9600, "timeout": 1.0},
    "UPS": {"baudrate": 9600, "timeout": 1.0},
    "PSU": {"baudrate": 9600, "timeout": 1.0},
    "ELD": {"baudrate": 9600, "timeout": 1.0},
    "MCP": {"i2c_speed": 100000},
}

# How long an identification probe waits for a reply before trying the next baud.
IDENTIFY_TIMEOUT_SEC = 0.5


def token_type(token: str):
    """The device type a step table's Device column names ('DMM1' -> 'DMM')."""
    normalized = re.sub(r'[^a-z0-9]', '', (token or '').lower())
    if normalized.startswith('mcp'):
        return "MCP"
    for key, device_type in (("dmm", "DMM"), ("ups", "UPS"), ("psu", "PSU"),
                             ("eld", "ELD"), ("pwa", "PWA")):
        if key in normalized:
            return device_type
    return None


def is_mcp_token(token: str) -> bool:
    return (token or '').strip().upper().startswith("MCP")


class DeviceManager:
    """Owns the live connections and answers "is this device up?"."""

    def __init__(self, log_fn=None, bindings=None):
        self.log = log_fn or (lambda _message, _level="INFO": None)
        self.bindings = list(bindings or [])
        self.adapters = {}
        self.types = {}
        self.available_ports = {}
        self.mcp = MCPService(log_fn=self.log)
        self._visa_rm = None

    # -- discovery ------------------------------------------------------

    def refresh_ports(self) -> dict:
        """Enumerate serial and VISA ports, skipping the ones already connected."""
        if pyvisa is not None:
            if self._visa_rm is None:
                try:
                    self._visa_rm = pyvisa.ResourceManager()
                except Exception as exc:
                    self.log(f"[Devices] VISA unavailable: {exc}", "WARNING")
                    self._visa_rm = False
            visa_ports = list(self._visa_rm.list_resources()) if self._visa_rm else []
        else:
            visa_ports = []

        connected_ports = {adapter.port for adapter in self.adapters.values() if adapter.port}
        ports = {}

        for port_info in serial.tools.list_ports.comports():
            if port_info.device in connected_ports:
                continue
            ports[port_info.device] = self._identify_serial_port(port_info)

        for resource in visa_ports:
            if resource in connected_ports:
                continue
            ports[resource] = self._identify_visa_port(resource)

        self.available_ports = ports
        return ports

    def _identify_serial_port(self, port_info) -> dict:
        """Read the USB descriptor, then ask the instrument who it is."""
        info = {
            'port': port_info.device,
            'manufacturer': 'Unknown',
            'model': 'Unknown',
            'serial_number': 'Unknown',
        }
        description = (getattr(port_info, 'description', '') or '').strip()
        if description:
            info['description'] = description
            name = description.split('(')[0].strip()
            if name:
                info['model'] = name
                info['manufacturer'] = name.split(' ')[0] if ' ' in name else name
        serial_number = (getattr(port_info, 'serial_number', '') or '').strip()
        if serial_number:
            info['serial_number'] = serial_number
        vid = getattr(port_info, 'vid', None)
        pid = getattr(port_info, 'pid', None)
        if vid is not None and pid is not None:
            info['vid'] = vid
            info['pid'] = pid

        for baud in PROBE_BAUDS:
            reply = self._probe_serial_port(port_info.device, baud)
            if not reply or ',' not in reply:
                continue
            parts = reply.split(',')
            info['manufacturer'] = parts[0] if len(parts) > 0 else ''
            info['model'] = parts[1] if len(parts) > 1 else ''
            info['serial_number'] = parts[2] if len(parts) > 2 else ''
            info['baud'] = baud
            break
        return info

    @staticmethod
    def _probe_serial_port(port_name: str, baud: int) -> str:
        """Send *IDN? at one baud rate and return whatever comes back."""
        try:
            with serial.Serial(port=port_name, baudrate=baud, timeout=IDENTIFY_TIMEOUT_SEC,
                               write_timeout=IDENTIFY_TIMEOUT_SEC) as port:
                port.reset_input_buffer()
                port.reset_output_buffer()
                port.write(b'*IDN?\n')
                response = bytearray()
                deadline = time.monotonic() + IDENTIFY_TIMEOUT_SEC
                last_data_at = None
                while time.monotonic() < deadline:
                    waiting = port.in_waiting
                    if waiting:
                        response.extend(port.read(waiting))
                        last_data_at = time.monotonic()
                        if b'\n' in response:
                            break
                    elif response and last_data_at and time.monotonic() - last_data_at >= 0.05:
                        break
                    time.sleep(0.01)
                return response.decode('ascii', errors='replace').strip()
        except Exception:
            return ""

    def _identify_visa_port(self, resource: str) -> dict:
        info = {'port': resource, 'manufacturer': 'Unknown', 'model': 'Unknown',
                'serial_number': 'Unknown'}
        if not self._visa_rm:
            return info
        try:
            instrument = self._visa_rm.open_resource(resource, timeout=1000)
            try:
                parts = instrument.query('*IDN?').split(',')
                info['manufacturer'] = parts[0] if len(parts) > 0 else ''
                info['model'] = parts[1] if len(parts) > 1 else ''
                info['serial_number'] = parts[2] if len(parts) > 2 else ''
            finally:
                instrument.close()
        except Exception:
            pass
        return info

    # -- connecting -----------------------------------------------------

    def connect_device(self, name: str, device_type: str, port: str, params: dict = None) -> bool:
        """Open one instrument under the name the step table uses."""
        params = params or dict(DEFAULT_PARAMS.get(device_type, {}))
        if not port:
            self.log(f"[Devices] {name}: no port to connect", "ERROR")
            return False

        info = self.available_ports.pop(port, None) or {'port': port}
        adapter = DeviceAdapter(
            name,
            manufacturer=info.get('manufacturer', 'Unknown'),
            model=info.get('model', 'Unknown'),
            serial_number=info.get('serial_number', 'Unknown'),
            baud=params.get('baudrate', 9600),
            timeout=params.get('timeout', 1.0),
            log_fn=lambda message: self.log(f"[Devices] {message}"),
        )
        try:
            adapter.open(port)
        except Exception as exc:
            self.log(f"[Devices] {name} failed to open {port}: {exc}", "WARNING")
            adapter.close()
            return False

        self.adapters[name] = adapter
        self.types[name] = device_type
        self.log(f"[Devices] {name} connected on {port} "
                 f"({adapter.manufacturer} {adapter.model})", "INFO")
        return True

    def disconnect_device(self, name: str):
        if is_mcp_token(name):
            self.mcp.disable()
            self.log("[Devices] MCP disconnected", "INFO")
            return
        adapter = self.adapters.pop(name, None)
        self.types.pop(name, None)
        if adapter is not None:
            adapter.close()
            if adapter.port:
                self.available_ports[adapter.port] = {'port': adapter.port}
        self.log(f"[Devices] {name} disconnected", "INFO")

    # -- lookup ---------------------------------------------------------

    def resolve_step_device_name(self, token: str):
        """Resolve a step table device token to a live connection name."""
        if not token:
            return None
        if is_mcp_token(token):
            return "MCP" if self.mcp.is_enabled() else None
        if token in self.adapters:
            return token
        wanted = token_type(token)
        if wanted:
            for name, device_type in self.types.items():
                if device_type == wanted:
                    return name
        return None

    def get_adapter(self, token: str):
        if is_mcp_token(token):
            return self.mcp
        name = self.resolve_step_device_name(token)
        return self.adapters.get(name) if name else None

    def connected_names(self) -> list:
        return sorted(self.adapters) + (["MCP"] if self.mcp.is_enabled() else [])

    def is_connected(self, token: str) -> bool:
        if is_mcp_token(token):
            return self.mcp.is_connected()
        name = self.resolve_step_device_name(token)
        return bool(name and self.adapters.get(name) and self.adapters[name].is_connected)

    # -- the five-second health check ------------------------------------

    def check(self, tokens):
        """
        Bring up whatever the program needs and report on every device token.

        Returns {token: (connected, detail)}. Called from the monitor thread:
        the missing devices are discovered first, then every connected device is
        asked whether it is still there, and one that is not is dropped so the
        next pass can pick it up again.
        """
        self._discover_missing(tokens)

        results = {}
        for token in tokens:
            if is_mcp_token(token):
                results[token] = self._check_mcp_token(token)
            else:
                results[token] = self._check_instrument_token(token)
        return results

    def _discover_missing(self, tokens):
        """Connect the devices the program names that are not connected yet."""
        missing = self._missing_instruments(tokens)
        mcp_wanted = any(is_mcp_token(token) for token in tokens)
        if not missing and (not mcp_wanted or self.mcp.is_connected()):
            return

        if mcp_wanted and not self.mcp.is_connected():
            self.mcp.enable()
            self.mcp.connect(force=False)

        if not missing:
            return

        missing_names = {token for token, _ in missing}

        # An explicit binding wins over discovery: it names the port outright.
        for binding in self.bindings:
            if binding['name'] in self.adapters or binding['name'] not in missing_names:
                continue
            self.connect_device(binding['name'], binding['type'], binding['port'])

        missing = self._missing_instruments(tokens)
        if not missing:
            return

        self.refresh_ports()
        for token, device_type in missing:
            if token in self.adapters:
                continue
            port = self._find_port_for_type(device_type)
            if port:
                self.connect_device(token, device_type, port)

    def _missing_instruments(self, tokens):
        """[(token, type)] for the instrument tokens with no live connection."""
        missing = []
        for token in tokens:
            if is_mcp_token(token):
                continue
            device_type = token_type(token)
            if device_type not in DEVICE_TYPES:
                continue
            if not self.is_connected(token):
                missing.append((token, device_type))
        return missing

    def _find_port_for_type(self, device_type: str):
        """A free port whose instrument identifies as the wanted type."""
        for port, info in sorted(self.available_ports.items()):
            if self._type_for_port(info) == device_type:
                return port
        return None

    @staticmethod
    def _type_for_port(info: dict):
        detected = (re.sub(r'[^a-z0-9]', '', str(info.get('manufacturer', '')).lower()),
                    re.sub(r'[^a-z0-9]', '', str(info.get('model', '')).lower()))
        for manufacturer, model, device_type in AUTO_CONNECT_RULES:
            wanted = (re.sub(r'[^a-z0-9]', '', manufacturer.lower()),
                      re.sub(r'[^a-z0-9]', '', model.lower()))
            if detected == wanted:
                return device_type
        return None

    def _check_mcp_token(self, token):
        if not self.mcp.is_enabled():
            self.mcp.enable()
        if not self.mcp.is_connected() and not self.mcp.connect(force=False):
            return False, "MCP2221 not found"

        address = expressions.parse_mcp_device_address(token)
        if address is None:
            return True, "MCP2221 connected"
        if self.mcp.check_connection(address):
            return True, f"chip 0x{address:02X} answers"
        return False, f"no answer from chip 0x{address:02X}"

    def _check_instrument_token(self, token):
        name = self.resolve_step_device_name(token)
        adapter = self.adapters.get(name) if name else None
        if adapter is None:
            return False, "not connected"
        connected, detail = adapter.probe()
        if not connected:
            self.log(f"[Devices] {name} health check failed: {detail}", "WARNING")
            self.disconnect_device(name)
            return False, detail
        return True, detail

    def shutdown(self):
        for name in list(self.adapters):
            self.disconnect_device(name)
        self.mcp.shutdown()
        if self._visa_rm:
            try:
                self._visa_rm.close()
            except Exception:
                pass
            self._visa_rm = None
