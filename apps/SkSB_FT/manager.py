"""Device discovery, connection and health checks for the FT station.

Trimmed from BTS's DeviceManager: only the device families the FT programs use
are recognised - serial/VISA instruments (DMM/PSU/ELD/PWA/UPS), the MCP2221 I2C
bridge and the BPS supplies on the CAN bus. The relay boxes, RMC and DSP flashing
are not part of this station, so they are not here.

This module is Qt-free: it does blocking I/O and is driven from a worker thread
by station.py.
"""
from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor

import serial
import serial.tools.list_ports

import bps
import expressions
import usb_ids
from devices import (DeviceAdapter, MCPService, ModbusRelayAdapter, USBRelay8Adapter,
                     VisaBackend, list_usb_relay_devices, relay_port_is_modbus)

try:
    import pyvisa
except Exception:  # pragma: no cover
    pyvisa = None

# Instrument types the station can connect, and the prefix their auto-numbered
# name carries (DMM1, PSU1, ...). The step table's Device column names them.
# GSC is a general serial controller: it takes commands and answers none, so it is
# known from its port (USB ids) or its name, never by asking it who it is. LCD_DATA
# is the LCD module's own data channel: the same shape of silent board, on a port
# of its own. PWA is a power analyser (AC volts, watts, frequency in one reading);
# RMC is the relay controller board, which takes 'ON6'/'OFF_ALL'/'TEMP' as text;
# BPS is a bidirectional supply that answers raw command codes on a CAN channel and
# has no port at all.
DEVICE_TYPES = ("DMM", "UPS", "PSU", "ELD", "PWA", "LCD", "LCD_DATA", "RLB", "RMC",
                "GSC", "BPS")

# (manufacturer, model, device type) recognised on a port that identifies itself.
# The USB relay boards are a special case: they have no port and do not answer
# *IDN?, so refresh_ports() lists each board's programmed serial as its "port".
# The GPM-8213 is a power meter: it is what a program calls PWA1/PWA2 and answers
# the :NUMeric:NORMal:VALue? reads a power analyser is asked for. The IT87xx loads
# are the ELD: they take FUNC POW / POW <W> / INP ON. The two bench instruments are
# not interchangeable, so each family is named for what its command set does.
AUTO_CONNECT_RULES = (
    ("Rigol Technologies", "DM3058E", "DMM"),
    ("ITECH", "IT6154", "PSU"),
    # The IT8615 reports "ITECH Electronics" as its manufacturer (the IT8701 says
    # "ITECH Ltd."), so the two loads on the 901050 rig are matched by different names.
    ("ITECH Electronics", "IT8615", "ELD"),
    ("ITECH Ltd.", "IT8701", "ELD"),
    ("ITECH Ltd.", "IT8702", "ELD"),
    ("GWInstek", "APS7100", "PSU"),
    ("GWInstek", "GPM8213", "PWA"),
    ("ITECH Electronics", "IT6952A", "PSU"),
    ("USB", "USBRelay8", "RLB"),
    ("ITECH Ltd.", "IT8512G+", "ELD"),
    ("Arduino", "Arduino Nano Every", "RMC"),
)

# A port whose vendor id alone names the device, checked before the descriptor rules
# above. The relay controller is an Arduino Nano Every, and Windows calls its port
# "USB Serial Device", so the manufacturer/model rule never matches it - the tester
# keys on the VID (0x2341) for exactly that reason. One Arduino per rig: the RMC.
# A rig with another Arduino on it pins the real one in [devices] instead.
AUTO_CONNECT_VID_TYPES = {0x2341: "RMC"}

# (usb VID, usb PID) -> the device types that id can be. A board that answers
# nothing is identified by its adapter chip alone, and some chips are shared:
#   - the LCD module wears an FTDI FT232R (1027:24577 = 0x0403:0x6001) or a CH343
#     USB-serial (1A86:55D3);
#   - LCD_DATA is the LCD's own data channel, an STM32 virtual COM port
#     (0483:5740, "USB Serial Device");
#   - the UPS reports its 112-byte packet message through an FTDI port of its own.
# 1A86:55D3 names two devices - the LCD on a Functional rig and the relay board on
# the PCBA one - so the tuple lists both and the token's own type picks which one
# this port serves (a program never needs both on the same port). The ids are
# generic to the chip, so a rig with more than one should pin the real one in
# [devices] ("LCD = LCD,COM7").
AUTO_CONNECT_VID_PID = {
    (0x0403, 0x6001): ("LCD", "UPS"),
    (0x1A86, 0x55D3): ("LCD", "RLB"),
    (0x0483, 0x5740): ("LCD_DATA",),
    # The voltage controller behind OTH1 is an ESP32-S3 on its own USB CDC
    # (303A:1001, "USB Serial Device"): a general serial controller, which only takes
    # commands. Found by its ids, it still needs [devices] to say which token it is.
    (0x303A, 0x1001): ("GSC",),
}

# Devices that must never be sent *IDN?: it is not an instrument, and an unknown
# line through its serial port is a command it may try to obey. They are recognised
# from the port descriptor instead, and the health check only touches the port.
# GSC is the same shape of device pinned outright in [devices]: a voltage controller
# or the like, which only ever needs the port to be there. LCD_DATA is the LCD's data
# channel: the same board, so the same rule. RMC is a relay controller sketch: it
# would answer '*IDN?' with an error line and treat the question as a command. UPS is
# a 112-byte binary packet stream and never answers *IDN?: a text line written into
# that stream is a command to its controller, and the health check only needs the
# port to be there. PWA is on this list for a different reason: the GPM-8213 hands
# its answer over only when the NEXT write arrives (measured on the bench - a reply
# can sit in the instrument for seconds until another command is sent), so whatever
# it answers is one exchange behind. Sending *IDN? therefore puts a model string in
# front of the next :NUMeric:NORMal:VALue?, which the step then reads as "a
# non-numeric response". Every exchange with a power meter has to be the same
# measurement query, never an identification one.
NO_IDENTIFICATION_TYPES = frozenset({"LCD", "LCD_DATA", "GSC", "RMC", "UPS", "PWA"})

# Baud rates tried while identifying a serial port. Only the two rates this station's
# instruments speak: every rate costs a timeout on a port that stays silent, and a
# blind sweep of six was most of why the health check felt slow.
PROBE_BAUDS = (9600, 115200)

DEFAULT_PARAMS = {
    "DMM": {"baudrate": 9600, "timeout": 1.0},
    "UPS": {"baudrate": 9600, "timeout": 1.0},
    "PSU": {"baudrate": 9600, "timeout": 1.0},
    "ELD": {"baudrate": 9600, "timeout": 1.0},
    "PWA": {"baudrate": 9600, "timeout": 1.0},
    "LCD": {"baudrate": 9600, "timeout": 1.0},
    "LCD_DATA": {"baudrate": 9600, "timeout": 1.0},
    "GSC": {"baudrate": 9600, "timeout": 1.0},
    # The relay controller's sketch talks to the PC at 115200 - the 9600 in it is the
    # sensor side - and answers within milliseconds, which is the tester's 0.2 s.
    "RMC": {"baudrate": 115200, "timeout": 0.2, "settle_sec": 1.0},
    "MCP": {"i2c_speed": 100000},
    "RLB": {"channels": 8},
    # A BPS lives on a PCAN channel rather than a port; the channel is what its
    # "port" holds, and the supply's own address is the low three bits of the CAN id.
    "BPS": {"interface": "pcan", "channel": "PCAN_USBBUS1", "address": 0,
            "bitrate": 250000, "timeout": 1.0},
}

# How long an identification probe waits for a reply before trying the next baud.
IDENTIFY_TIMEOUT_SEC = 0.2

# A VISA ASRL<n>::INSTR resource is a COM port the VISA layer enumerates as well, not
# a device of its own: COM19 and ASRL23 were one GPM-8213 on the 901050 rig, and
# ASRL56 was a second alias of the other meter. Listing both counted every instrument
# twice and let one physical meter answer for two tokens, so discovery takes the COM
# port and never the alias. A rig that can only be reached through VISA still names
# the resource outright in [devices] or in a program's devices.csv.
ASRL_RESOURCE = re.compile(r'^ASRL\d+::INSTR$', re.IGNORECASE)

# How many devices the health check asks at the same time. A rig has a handful; the
# ceiling is only there so a huge program cannot open a thread per token.
CHECK_WORKERS = 4


def token_type(token: str):
    """The device type a step table's Device column names ('DMM1' -> 'DMM')."""
    normalized = re.sub(r'[^a-z0-9]', '', (token or '').lower())
    if normalized.startswith('mcp'):
        return "MCP"
    # LCD_DATA has to be asked before the loop: its name contains 'lcd', and the
    # generic test would answer LCD for it.
    if normalized.startswith(('lcdata', 'lcddata')):
        return "LCD_DATA"
    for key, device_type in (("dmm", "DMM"), ("ups", "UPS"), ("psu", "PSU"),
                             ("eld", "ELD"), ("pwa", "PWA"), ("lcd", "LCD"),
                             ("rlb", "RLB"), ("gsc", "GSC"), ("bps", "BPS"),
                             ("rmc", "RMC")):
        if key in normalized:
            return device_type
    return None


def token_instance(token: str):
    """A token split into its family and the number it carries: ELD2 -> ('ELD', 2).

    A token with no number ('PSU') comes back as ('PSU', None), which is what tells an
    alias apart from a second instrument of the same type.
    """
    match = re.match(r'^([A-Za-z_]+?)(\d+)$', (token or '').strip())
    if match:
        return match.group(1).upper(), int(match.group(2))
    return (token or "").strip().upper(), None


def is_mcp_token(token: str) -> bool:
    """True for an MCP2221 I2C bridge token ('MCP' or 'MCP:0x08')."""
    return (token or '').strip().upper().startswith("MCP")


def relay_channel_count(name: str, default: int = 8) -> int:
    """How many channels a relay board has, read from the name a rig gives it.

    A rig names its boards by what they are (RLB32-1, RLB8-2), and a command for
    channel 20 is refused by an 8-channel board - while devices.csv has no column to
    say how many there are. A name without a count keeps the type's default, so
    RLB1 (board one) stays an 8-channel board.
    """
    match = re.search(r'rlb\s*(\d+)[-_]', (name or '').strip().lower())
    if match:
        channels = int(match.group(1))
        if channels > 0:
            return channels
    return default


class DeviceManager:
    """Owns the live connections and answers "is this device up?"."""

    def __init__(self, log_fn=None, bindings=None):
        """Start with nothing connected; `bindings` are the [devices] lines."""
        self.log = log_fn or (lambda _message, _level="INFO": None)
        self.bindings = list(bindings or [])
        # The program's own devices.csv: token -> {'type', 'address', 'baud'}. It
        # wins over [devices] and over discovery, and it only has to mention the
        # tokens this program wires differently.
        self.declared = {}
        self.adapters = {}
        self.types = {}
        self.available_ports = {}
        # port -> (descriptor key, identification). Asking a port who it is costs a
        # timeout per baud rate, so an answer is kept: the descriptor key catches a
        # different instrument moved onto the same port.
        self._identified = {}
        self.mcp = MCPService(log_fn=self.log)
        self._visa_rm = None
        # Set by shutdown(): once the station is closing, nothing may open a port
        # again. The health check runs on its own thread, so a pass that is half way
        # through discovery would otherwise reconnect an instrument seconds after its
        # handle was closed - and that instrument then stays held until it is power
        # cycled.
        self._closing = False

    # -- discovery ------------------------------------------------------

    def _resource_manager(self):
        """The one VISA session this application uses, or None when VISA is absent."""
        if pyvisa is None:
            return None
        if self._visa_rm is None:
            try:
                self._visa_rm = pyvisa.ResourceManager()
            except Exception as exc:
                self.log(f"[Devices] VISA unavailable: {exc}", "WARNING")
                self._visa_rm = False
        return self._visa_rm or None

    def refresh_ports(self) -> dict:
        """Enumerate serial and VISA ports, skipping the ones already connected."""
        if self._closing:
            return {}
        resource_manager = self._resource_manager()
        visa_ports = ([resource for resource in resource_manager.list_resources()
                       if not ASRL_RESOURCE.match(resource.strip())]
                      if resource_manager else [])

        connected_ports = {adapter.port for adapter in self.adapters.values() if adapter.port}
        ports = {}

        for port_info in serial.tools.list_ports.comports():
            if port_info.device in connected_ports:
                continue
            key = (port_info.device, (getattr(port_info, 'serial_number', '') or '').strip())
            ports[port_info.device] = self._identify_once(port_info.device, key,
                                                          lambda: self._identify_serial_port(port_info))

        for resource in visa_ports:
            if resource in connected_ports:
                continue
            ports[resource] = self._identify_once(resource, None,
                                                  lambda: self._identify_visa_port(resource))

        # A USB relay board has no port to identify: it is addressed by the serial
        # programmed into it, which is what refresh_ports() offers as its "port".
        for serial_number in list_usb_relay_devices():
            if serial_number in connected_ports:
                continue
            ports[serial_number] = {'port': serial_number, 'manufacturer': 'USB',
                                    'model': 'USBRelay8', 'serial_number': serial_number}

        self.available_ports = ports
        return ports

    def find_port_by_vid_pid(self, vid, pid, serial_number=None):
        """The first serial port whose USB ids (and serial, when given) match, or None.

        None on either side matches anything: a step can wait on the product id alone
        ('the board, whatever adapter vendor') or on the vendor id alone. Plain
        enumeration, not identification - a step waiting for a board to be plugged in
        wants an answer now, not after two identification timeouts.

        A serial is what picks one instrument out of two that share the ids, as the
        901050 rig's two GPM-8213 do: '2184:0052@GEZ873356' is the meter that reports
        that serial, not whichever of the two Windows enumerated first. It is read off
        a label and typed by hand, so case and surrounding spaces do not count.
        """
        wanted = (serial_number or "").strip().casefold() or None
        for port_info in serial.tools.list_ports.comports():
            port_vid = getattr(port_info, 'vid', None)
            port_pid = getattr(port_info, 'pid', None)
            if vid is not None and port_vid != vid:
                continue
            if pid is not None and port_pid != pid:
                continue
            if wanted is not None:
                port_serial = (getattr(port_info, 'serial_number', '') or '').strip()
                if port_serial.casefold() != wanted:
                    continue
            return port_info.device
        return None

    def _identify_once(self, port, key, identify):
        """The identification for `port`, asking the instrument only the first time."""
        cached = self._identified.get(port)
        if cached is not None and cached[0] == key:
            return cached[1]
        info = identify()
        # Only a port that said who it is gets remembered. A silent one is asked again
        # next pass, so an instrument that was still waking up is not written off.
        if info.get('baud') or self._type_for_port(info) is not None:
            self._identified[port] = (key, info)
        return info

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

        # A port whose adapter chip already says what it is never gets asked *IDN?:
        # the LCD module would be sent a line it may treat as a command.
        if self._type_from_vid_pid(info):
            return info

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
        """Ask a VISA resource who it is, with the short probe timeout."""
        info = {'port': resource, 'manufacturer': 'Unknown', 'model': 'Unknown',
                'serial_number': 'Unknown'}
        resource_manager = self._resource_manager()
        if not resource_manager:
            return info
        try:
            instrument = resource_manager.open_resource(
                resource, timeout=VisaBackend.PROBE_TIMEOUT_MS)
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
        if self._closing:
            self.log(f"[Devices] {name}: the station is closing, {port} left untouched",
                     "WARNING")
            return False
        params = params or dict(DEFAULT_PARAMS.get(device_type, {}))
        if not port:
            self.log(f"[Devices] {name}: no port to connect", "ERROR")
            return False

        info = self.available_ports.pop(port, None) or {'port': port}
        if device_type == "RLB":
            adapter = self._relay_adapter(name, port, params)
            try:
                adapter.open(port)
            except Exception as exc:
                self.log(f"[Devices] {name} failed to open relay board {port}: {exc}",
                         "WARNING")
                adapter.close()
                return False
            self.adapters[name] = adapter
            self.types[name] = device_type
            self.log(f"[Devices] {name} connected (relay board on {port})", "INFO")
            return True

        if device_type == "BPS":
            # 'port' is the PCAN channel here, not a serial port: the supply is
            # registered now and opened per step by the step that talks to it, so two
            # supplies on one channel never hold the bus at the same time.
            adapter = bps.BPSAdapter(
                name,
                log_fn=lambda message: self.log(f"[Devices] {message}"),
                interface=params.get('interface', 'pcan'),
                channel=port,
                address=int(params.get('address', 0)),
                bitrate=int(params.get('bitrate', 250000)),
                timeout=float(params.get('timeout', 1.0)),
            )
            try:
                adapter.open(port)
                model = adapter.model_suffix()
            except Exception as exc:
                self.log(f"[Devices] {name} failed to open CAN channel {port}: {exc}",
                         "WARNING")
                adapter.close()
                return False
            adapter.close()
            self.adapters[name] = adapter
            self.types[name] = device_type
            self.log(f"[Devices] {name} connected on {port} (BPS-{model or '?'})", "INFO")
            return True

        adapter = DeviceAdapter(
            name,
            manufacturer=info.get('manufacturer', 'Unknown'),
            model=info.get('model', 'Unknown'),
            serial_number=info.get('serial_number', 'Unknown'),
            baud=params.get('baudrate', 9600),
            timeout=params.get('timeout', 1.0),
            log_fn=lambda message: self.log(f"[Devices] {message}"),
            identify=device_type not in NO_IDENTIFICATION_TYPES,
        )
        try:
            adapter.open(port, resource_manager=self._resource_manager())
        except Exception as exc:
            # Whatever was identified on that port is not what answered after all, so the
            # cache entry goes and the next pass asks again.
            self._identified.pop(port, None)
            self.log(f"[Devices] {name} failed to open {port}: {exc}", "WARNING")
            adapter.close()
            return False

        self.adapters[name] = adapter
        self.types[name] = device_type
        if device_type == "RMC":
            # An Arduino resets when its port is opened, and a command sent into that
            # reset is lost - the tester waits a second here for the same reason.
            time.sleep(float(params.get('settle_sec', 1.0)))
        self.log(f"[Devices] {name} connected on {port} "
                 f"({adapter.manufacturer} {adapter.model})", "INFO")
        return True

    def _relay_adapter(self, name, port, params):
        """A relay board on a serial port speaks Modbus; the USB HID one is by serial."""
        def log_fn(message):
            """Adapter log hook: prefix the adapter's lines with the Devices tag."""
            self.log(f"[Devices] {message}")

        channels = relay_channel_count(name, int(params.get('channels', 8)))
        if relay_port_is_modbus(port):
            return ModbusRelayAdapter(
                name, log_fn=log_fn, channels=channels,
                slave=int(params.get('slave', 1)),
                baudrate=int(params.get('baudrate', 9600)),
                read_timeout=float(params.get('read_timeout', 0.2)),
            )
        return USBRelay8Adapter(name, log_fn=log_fn, channels=channels, port=port)

    def connect_named_device(self, token: str, port: str) -> bool:
        """Connect a step table's device name to a port, using its declared type."""
        device_type = self.type_of(token)
        if device_type not in DEVICE_TYPES:
            self.log(f"[Devices] {token}: the name carries no device type", "ERROR")
            return False
        return self.connect_device(token, device_type, port)

    def disconnect_device(self, name: str):
        """Close one connection and offer its port back to discovery."""
        if is_mcp_token(name):
            self.mcp.disable()
            self.log("[Devices] MCP disconnected", "INFO")
            return
        adapter = self.adapters.pop(name, None)
        self.types.pop(name, None)
        if adapter is not None:
            adapter.close()
            # A relay board's "port" is its serial number, not a port to offer back.
            if adapter.port and not getattr(adapter, "lazy_per_step", False):
                self.available_ports[adapter.port] = {'port': adapter.port}
        self.log(f"[Devices] {name} disconnected", "INFO")

    # -- lookup ---------------------------------------------------------

    def type_of(self, token: str):
        """What kind of device a token names: the program's word, [devices], else its name."""
        declared = (self.declared.get(token) or {}).get('type')
        if declared:
            return declared
        for binding in self.bindings:
            if binding['name'] == token:
                return binding['type']
        return token_type(token)

    def resolve_step_device_name(self, token: str):
        """Resolve a step table device token to a live connection name."""
        if not token:
            return None
        if is_mcp_token(token):
            return "MCP" if self.mcp.is_enabled() else None
        if token in self.adapters:
            return token
        wanted = self.type_of(token)
        if wanted:
            family, number = token_instance(token)
            for name, device_type in self.types.items():
                if device_type != wanted:
                    continue
                # A numbered token is an instrument of its own: letting ELD2 run on
                # ELD1 puts the 60 W steps on the 250 W load and then reports them as
                # if the second load had measured them. Only an unnumbered alias may
                # stand in - PSU for PSU1 and the other way round, which is how some
                # step tables are written.
                other_family, other_number = token_instance(name)
                if number is not None and other_number is not None:
                    if other_family != family or other_number != number:
                        continue
                return name
        return None

    def get_adapter(self, token: str):
        """The live adapter a step table token talks to, or None when it is not connected."""
        if is_mcp_token(token):
            return self.mcp
        name = self.resolve_step_device_name(token)
        return self.adapters.get(name) if name else None

    def connected_names(self) -> list:
        """Every live connection name, sorted, with 'MCP' last when the bridge is enabled."""
        return sorted(self.adapters) + (["MCP"] if self.mcp.is_enabled() else [])

    def is_connected(self, token: str) -> bool:
        """True when a step table token resolves to a connection that is up."""
        if is_mcp_token(token):
            return self.mcp.is_connected()
        name = self.resolve_step_device_name(token)
        adapter = self.adapters.get(name) if name else None
        if adapter is None:
            return False
        # A relay board is opened per step and closed straight after, so "registered"
        # is what there is to know between steps - probe() asks the board itself.
        if getattr(adapter, "lazy_per_step", False):
            return True
        return bool(adapter.is_connected)

    # -- the health check -------------------------------------------------

    def check(self, tokens):
        """
        Bring up whatever the program needs and report on every device token.

        Returns {token: (connected, detail)}. Called from the monitor thread: the
        missing devices are discovered first (one at a time, because that decides who
        goes on which port), then the devices are asked in parallel - a silent
        instrument costs its read timeout, and waiting for four of those in a row is
        what made the panel slow to settle.
        """
        self._discover_missing(tokens)

        tokens = list(tokens)
        if not tokens:
            return {}

        # Several tokens can name one connection: the 902051 table writes PSU1 in one
        # row and PSU in another, and both resolve to the same adapter. Probing that
        # adapter once per token put two *IDN? down one session, split the single reply
        # between them, and the loser reported VI_ERROR_TMO and dropped the connection
        # the other token was still using. Ask each connection once, then hand the
        # verdict to every token that named it.
        groups = {}
        for token in tokens:
            groups.setdefault(self._check_key(token), []).append(token)
        keys = list(groups)

        if len(keys) == 1:
            verdicts = {keys[0]: self._check_token(groups[keys[0]][0])}
        else:
            with ThreadPoolExecutor(max_workers=min(CHECK_WORKERS, len(keys))) as pool:
                verdicts = dict(zip(keys, pool.map(
                    lambda key: self._check_token(groups[key][0]), keys)))

        return {token: verdicts[key]
                for key, group in groups.items() for token in group}

    def _check_key(self, token):
        """What one probe answers for: the MCP bridge, one connection, or one token."""
        if is_mcp_token(token):
            return ("mcp",)
        name = self.resolve_step_device_name(token)
        return ("adapter", name) if name else ("token", token)

    def _check_token(self, token):
        """One token's verdict; a probe that throws is a device that is not there."""
        try:
            if is_mcp_token(token):
                return self._check_mcp_token(token)
            return self._check_instrument_token(token)
        except Exception as exc:
            return False, str(exc)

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

        # The program's own devices.csv comes first: it names the port for the tokens
        # this program wires differently, and a token it does not mention keeps
        # falling through to [devices] and to discovery.
        for token, device_type in missing:
            declaration = self.declared.get(token) or {}
            address = (declaration.get('address') or '').strip()
            if not address:
                continue
            port = self._declared_port(address)
            if not port:
                continue      # declared but not attached: stay red, ask again next pass
            self.connect_device(token, device_type, port,
                                self._declared_params(declaration))

        missing = self._missing_instruments(tokens)
        if not missing:
            return

        # An explicit binding wins over discovery: it names the port outright, and
        # may pin the baud rate for a device the station cannot interview.
        for token, device_type in missing:
            if token in self.adapters:
                continue
            binding = self._binding_for(token)
            if binding is None:
                continue
            self.connect_device(token, device_type, binding['port'],
                                binding.get('params'))

        missing = self._missing_instruments(tokens)
        if not missing:
            return

        # A BPS has no port to discover: it answers on a PCAN channel, and the model
        # it reports there is what tells two supplies on one rig apart.
        for token, device_type in missing:
            if device_type != "BPS" or token in self.adapters:
                continue
            channel = self._bps_channel_for(token)
            if channel:
                self.connect_device(token, device_type, channel)

        missing = self._missing_instruments(tokens)
        if not missing:
            return

        self.refresh_ports()
        pinned = self._pinned_tokens(tokens)
        for token, device_type in missing:
            if token in self.adapters or token in pinned:
                continue
            port = self._find_port_for_type(device_type)
            if port:
                self.connect_device(token, device_type, port)

    def _pinned_tokens(self, tokens):
        """Tokens whose port is named outright, so discovery must not substitute one.

        A devices.csv address or a [devices] line says which device this is. If that
        device is not there, connecting "whatever else answers as an RLB" would run
        the test against the wrong board without saying so - so those tokens stay red.
        """
        pinned = set()
        for token in tokens:
            if (self.declared.get(token) or {}).get('address'):
                pinned.add(token)
            elif self._binding_for(token) is not None:
                pinned.add(token)
        return pinned

    def describe(self, token):
        """(type, type source, port, port source) - what the load log prints."""
        declaration = self.declared.get(token) or {}
        binding = next((line for line in self.bindings if line['name'] == token), None)
        if declaration.get('type'):
            type_text, type_source = declaration['type'], 'devices.csv'
        elif binding is not None:
            type_text, type_source = binding['type'], 'config.ini'
        else:
            type_text, type_source = token_type(token), 'name'

        address = (declaration.get('address') or '').strip()
        if address:
            return type_text, type_source, address, 'devices.csv'
        pinned = self._binding_for(token)
        if pinned is not None:
            return type_text, type_source, pinned['port'], 'config.ini'
        return type_text, type_source, '', 'auto'

    def _declared_port(self, address):
        """The port a devices.csv address names: a COM/VISA/serial, or a <vid>:<pid>.

        A '<vid>:<pid>@<usb serial>' address names one of two boards that share the
        ids; the serial is resolved against the ports attached right now.
        """
        pair_text, serial_number = usb_ids.split_serial(address)
        if usb_ids.is_pair(pair_text):
            vid, pid = usb_ids.parse(pair_text)
            return self.find_port_by_vid_pid(vid, pid, serial_number)
        return address

    @staticmethod
    def _declared_params(declaration):
        """The connect parameters a declaration pins; empty means the type's defaults."""
        baud = declaration.get('baud')
        return {'baudrate': baud} if baud else None

    def _binding_for(self, token):
        """The [devices] line that covers a token: by its name, or by its type.

        One rig has one relay box, and its programs call it RLB in one step table and
        RLB1 in another; a line written as RLB has to cover both.
        """
        for binding in self.bindings:
            if binding['name'] == token:
                return binding
        wanted = self.type_of(token)
        if wanted:
            for binding in self.bindings:
                if binding['name'].upper() == wanted:
                    return binding
        return None

    def _missing_instruments(self, tokens):
        """[(token, type)] for the instrument tokens with no live connection."""
        missing = []
        for token in tokens:
            if is_mcp_token(token):
                continue
            device_type = self.type_of(token)
            if device_type not in DEVICE_TYPES:
                continue
            if not self.is_connected(token):
                missing.append((token, device_type))
        return missing

    def _bps_channel_for(self, token: str):
        """The free PCAN channel holding the supply this token names (BPS-48 -> '48').

        Two supplies on one rig report their model on whichever channel they are
        wired to, so the token's own suffix is what picks one; a token written
        without a suffix takes the first channel that answers.
        """
        match = re.search(r'(\d+)\s*$', token or '')
        wanted = match.group(1) if match else None
        taken = {adapter.channel for adapter in self.adapters.values()
                 if isinstance(adapter, bps.BPSAdapter)}
        try:
            channels = bps.list_channels()
        except Exception as exc:
            self.log(f"[Devices] BPS discovery unavailable: {exc}", "WARNING")
            return None
        for channel in channels:
            if channel in taken:
                continue
            model = bps.probe_model(channel)
            if model is not None and (wanted is None or model == wanted):
                return channel
        return None

    def _find_port_for_type(self, device_type: str):
        """A free port that can serve the wanted type.

        A port is a candidate for every type its USB ids name (1A86:55D3 is the LCD
        on one rig and the relay board on another), so the token's own type decides
        which of them this port is taken to be.
        """
        for port, info in sorted(self.available_ports.items()):
            if device_type in self._types_from_vid_pid(info):
                return port
            if self._type_for_port(info) == device_type:
                return port
        return None

    @staticmethod
    def _type_for_port(info: dict):
        """The device type a port's identification names, or None when nothing matches.

        Tried in order: the USB ids, then a vendor-only id rule (the Arduino relay
        controller), then the manufacturer/model descriptor rules.
        """
        identified = DeviceManager._type_from_vid_pid(info)
        if identified:
            return identified
        vid = info.get('vid')
        try:
            if vid is not None and int(vid) in AUTO_CONNECT_VID_TYPES:
                return AUTO_CONNECT_VID_TYPES[int(vid)]
        except (TypeError, ValueError):
            pass
        detected = (re.sub(r'[^a-z0-9]', '', str(info.get('manufacturer', '')).lower()),
                    re.sub(r'[^a-z0-9]', '', str(info.get('model', '')).lower()))
        for manufacturer, model, device_type in AUTO_CONNECT_RULES:
            wanted = (re.sub(r'[^a-z0-9]', '', manufacturer.lower()),
                      re.sub(r'[^a-z0-9]', '', model.lower()))
            if detected == wanted:
                return device_type
        return None

    @staticmethod
    def _type_from_vid_pid(info: dict):
        """The device type a port's USB VID:PID names, or None when it names nothing."""
        types = DeviceManager._types_from_vid_pid(info)
        return types[0] if types else None

    @staticmethod
    def _types_from_vid_pid(info: dict) -> tuple:
        """Every device type a port's USB VID:PID names; () when it names nothing."""
        vid, pid = info.get('vid'), info.get('pid')
        if vid is None or pid is None:
            return ()
        try:
            return AUTO_CONNECT_VID_PID.get((int(vid), int(pid)), ())
        except (TypeError, ValueError):
            return ()

    def _check_mcp_token(self, token):
        """Verdict for an MCP token: the bridge is up, and the chip it names answers."""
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
        """Verdict for a serial/BPS token: probe the adapter, drop it when the probe fails."""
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
        """Close every instrument; safe to call more than once.

        Every exit path runs this - the window button, the event loop ending, an
        exception escaping main() - because a USB-serial instrument whose handle is
        still open is not reachable again until it is power cycled. After the first
        call nothing is allowed to reopen a port (see _closing).
        """
        self._closing = True
        for name in list(self.adapters):
            try:
                self.disconnect_device(name)
            except Exception as exc:
                # Keep going: one instrument that refuses to close must not leave the
                # others held.
                self.log(f"[Devices] {name} could not be closed: {exc}", "ERROR")
        self.adapters.clear()
        self.types.clear()
        self.mcp.shutdown()
        if self._visa_rm:
            try:
                self._visa_rm.close()
            except Exception:
                pass
            self._visa_rm = None
