# ./app/services/device_manager.py
'''Manage device connections, disconnections, and status updates, providing a unified interface for the application to interact with connected devices.'''

# Import libraries
import re
import time
from typing import Optional
import pyvisa
import serial
import serial.tools.list_ports

# Import modules
from app.events import EventBus
from app.services.device_types import ARDUINO_VID, DEVICE_TYPES
from app.state import AppState
from infrastructure.bic2200 import list_available_channels
from infrastructure.bps_adapter import BPSAdapter
from infrastructure.device_adapter import DeviceAdapter
from infrastructure.file_io import FileIO
from infrastructure.relay_adapter import RelayAdapter
from infrastructure.usb_relay8 import USBRelay8Adapter, list_usb_relay_devices


class DeviceManager:
    """Discover ports, connect/disconnect devices and own the per-device adapters."""

    # (manufacturer, model, device_type) pairs recognised by auto_connect().
    AUTO_CONNECT_RULES = (
        ("ITECH", "IT6154", "PSU"),
        ("Arduino", "Arduino Nano Every", "RMC"),
        ("Rigol Technologies", "DM3058E", "DMM"),
        ("ITECH Ltd.", "IT8702", "ELD"),
        ("ITECH Ltd.", "IT8512G+", "ELD"),
    )

    # (usb vid, device_type) pairs recognised by auto_connect(). These are checked
    # before AUTO_CONNECT_RULES: the detected manufacturer/model come from the OS
    # friendly name (for example "USB Serial Device"), which never matches the
    # Arduino rule above.
    AUTO_CONNECT_VID_RULES = (
        (ARDUINO_VID, "RMC"),
    )

    # BPS model probe: raw value of command 0x0020 -> model suffix.
    BPS_PROBE_COMMAND = 0x0020
    BPS_MODEL_BY_VALUE = {4400: "48", 4500: "48", 4600: "48", 4700: "48", 4800: "48", 1000: "12", 1100: "12", 1200: "12", 1300: "12", 1400: "12", 1500: "12"}

    # A CH343 USB-serial port is an RLB32 relay box. Auto Connect recognises it by
    # this marker in the port's USB descriptor; RLB8 is a USB HID relay and is not
    # auto-connected.
    RLB32_PORT_MARKER = "CH343"

    def __init__(self, state: AppState, event_bus: EventBus, device_config_path: str):
        """Load the known device list and create the empty adapter registry."""
        # Initialize the DeviceManager with references to the application state, event bus
        self.state = state
        self.event_bus = event_bus

        # Read the device configuration (known instrument models used for port identification)
        raw = FileIO.read_json(device_config_path)
        self.devices = [device for device in raw.get("devices", [])]

        # Initialize a dictionary to hold the device adapters for each connected device
        self.adapters = {}
        self.mcp_adapter = None
        self._visa_rm = pyvisa.ResourceManager()

    def refresh_ports(self):
        """Refresh the list of available serial and VISA ports and query each for device information."""
        serial_port_infos = list(serial.tools.list_ports.comports())
        visa_ports = list(self._visa_rm.list_resources())

        ports_info = {}

        # Remove ports already consumed by a connected device.
        connected_ports = {
            v["port"] for v in self.state.get_connected_devices_snapshot().values() if v.get("port")
        }
        serial_port_infos = [p for p in serial_port_infos if p.device not in connected_ports]
        visa_ports = [p for p in visa_ports if p not in connected_ports]

        for port_info in serial_port_infos:
            info = self._get_port_info(port_info, is_visa=False)
            if info:
                ports_info[port_info.device] = info
        for port in visa_ports:
            info = self._get_port_info(port, is_visa=True)
            if info:
                ports_info[port] = info

        self.state.set_available_ports(ports_info)
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] Port refresh completed: serial={len(serial_port_infos)}, visa={len(visa_ports)}, identified={len(ports_info)}", "INFO")
        self.event_bus.emit(EventBus.PORTS_REFRESHED)

    def auto_connect(self) -> dict:
        """Connect every detected device that matches a known manufacturer/model rule.

        Ports are re-scanned first, then serial/VISA instruments, the MCP2221 (only
        when its hardware is present), the relay boxes (a CH343 port as an RLB32, each
        USB HID board by its serial as an RLB8) and any BPS reachable on a PCAN channel
        are connected. Returns the {device_name: device_type} map of the new devices.
        """
        self.refresh_ports()

        connected = {}
        available_ports, _ = self.state.get_connection_snapshot()
        rule_matched_ports = set()
        for port in sorted(available_ports):
            info = available_ports[port]
            device_type = self._auto_connect_type_for_port(info)
            if not device_type:
                continue
            params = self._default_params(device_type, info)
            name = self.next_device_name(device_type, params)
            if self.connect_device(name, device_type, port, params):
                connected[name] = device_type
                rule_matched_ports.add(port)

        # A CH343 USB-serial port is an RLB32 relay box.
        for port in sorted(available_ports):
            if port in rule_matched_ports:
                continue
            if not self._is_rlb32_port(available_ports[port]):
                continue
            params = self._default_params("RLB")
            params["channels"] = 32
            name = self.next_device_name("RLB", params)
            if self.connect_device(name, "RLB", port, params):
                connected[name] = "RLB"

        # 8-channel USB HID relay boards are addressed by their programmed serial, so
        # they can be told apart and reconnected across replugs. The list is empty
        # when pyhid_usb_relay is not installed.
        for serial in self._usb_relay_serials_to_probe():
            params = self._default_params("RLB")
            params["channels"] = 8
            name = self.next_device_name("RLB", params)
            if self.connect_device(name, "RLB", serial, params):
                connected[name] = "RLB"

        if self._auto_connect_mcp():
            connected["MCP"] = "MCP"

        for channel in self._bps_channels_to_probe():
            model = self._probe_bps_model(channel)
            if not model:
                continue
            name = self._next_bps_name(f"BPS-{model}")
            params = self._default_params("BPS")
            params["channel"] = channel
            if self.connect_device(name, "BPS", None, params):
                connected[name] = "BPS"

        summary = ", ".join(f"{name}({device_type})" for name, device_type in connected.items())
        self.event_bus.emit(
            EventBus.LOG_MESSAGE,
            f"[DeviceManager] Auto connect completed: count={len(connected)}, devices=[{summary}]",
            "INFO",
        )
        return connected

    @classmethod
    def _auto_connect_type(cls, manufacturer, model) -> Optional[str]:
        """Return the device type matching a detected manufacturer/model pair, if any."""
        detected = (cls._normalize_id(manufacturer), cls._normalize_id(model))
        for rule_manufacturer, rule_model, device_type in cls.AUTO_CONNECT_RULES:
            if detected == (cls._normalize_id(rule_manufacturer), cls._normalize_id(rule_model)):
                return device_type
        return None

    @classmethod
    def _auto_connect_type_for_port(cls, info: dict) -> Optional[str]:
        """Return the device type Auto Connect should use for a detected port.

        USB VID rules win over the manufacturer/model rules.
        """
        vid = info.get("vid")
        for rule_vid, device_type in cls.AUTO_CONNECT_VID_RULES:
            if vid == rule_vid:
                return device_type
        return cls._auto_connect_type(info.get("manufacturer"), info.get("model"))

    @staticmethod
    def _normalize_id(value) -> str:
        """Lowercase a manufacturer/model string and drop punctuation for comparison."""
        return re.sub(r'[^a-z0-9]', '', str(value or '').lower())

    @classmethod
    def _is_rlb32_port(cls, info: Optional[dict]) -> bool:
        """True when a port's USB descriptor contains the RLB32 marker (CH343)."""
        if not info:
            return False
        marker = cls.RLB32_PORT_MARKER.lower()
        return any(
            marker in value.lower() for value in info.values() if isinstance(value, str)
        )

    @staticmethod
    def _default_params(device_type: str, info: Optional[dict] = None) -> dict:
        """Build a parameter dict from the device type defaults, keeping a detected baudrate."""
        params = {param.key: param.default for param in DEVICE_TYPES[device_type].params}
        baud = (info or {}).get("baud")
        if baud and "baudrate" in params:
            params["baudrate"] = baud
        return params

    def _bps_channels_to_probe(self) -> list:
        """Return the loadable PCAN channels that are not already used by a connected BPS."""
        in_use = {
            info.get("params", {}).get("channel")
            for info in self.state.get_connected_devices_snapshot().values()
        }
        return [channel for channel in list_available_channels() if channel not in in_use]

    def _probe_bps_model(self, channel: str) -> Optional[str]:
        """Probe a PCAN channel for a BPS and return its model suffix ('48' or '12')."""
        probe = BPSAdapter("BPS", log_fn=self._emit_log, channel=channel)
        try:
            probe.open()
            value = probe.read_command(cmd_code=self.BPS_PROBE_COMMAND, data_bytes=2)
        except Exception as exc:
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] BPS probe failed: channel={channel}, error={exc}", "WARNING")
            return None
        finally:
            probe.close()

        model = self.BPS_MODEL_BY_VALUE.get(value)
        self.event_bus.emit(
            EventBus.LOG_MESSAGE,
            f"[DeviceManager] BPS probe: channel={channel}, value={value}, detected={model or 'none'}",
            "INFO",
        )
        return model

    def _usb_relay_serials_to_probe(self) -> list:
        """Return the USB relay board serials that are not already connected."""
        in_use = {
            info.get("info", {}).get("usb")
            for info in self.state.get_connected_devices_snapshot().values()
        }
        serials = list_usb_relay_devices(on_error=self._log_usb_relay_error)
        return [serial for serial in serials if serial not in in_use]

    def _log_usb_relay_error(self, reason: str):
        """Say why the USB relay boards could not be listed instead of staying silent."""
        self.event_bus.emit(
            EventBus.LOG_MESSAGE,
            f"[DeviceManager] USB relay enumeration failed: {reason}",
            "ERROR",
        )

    def _next_bps_name(self, base_name: str) -> str:
        """Return base_name, or base_name-2 / base_name-3 when that name is already taken."""
        connected = self.state.get_connected_devices_snapshot()
        if base_name not in connected:
            return base_name
        suffix = 2
        while f"{base_name}-{suffix}" in connected:
            suffix += 1
        return f"{base_name}-{suffix}"

    def _auto_connect_mcp(self) -> bool:
        """Connect the MCP2221, but only when its hardware is actually present."""
        adapter = self.mcp_adapter
        if adapter is None:
            return False
        if "MCP" in self.state.get_connected_devices_snapshot():
            return False

        params = self._default_params("MCP")
        was_enabled = adapter.is_enabled()
        if not was_enabled:
            adapter.enable(i2c_speed=params["i2c_speed"], reg_bytes=params["reg_bytes"])

        if adapter.is_connected() or adapter.connect(force=True):
            return self.connect_device("MCP", "MCP", None, params)

        if not was_enabled:
            adapter.disable()
        self.event_bus.emit(EventBus.LOG_MESSAGE, "[DeviceManager] Auto connect skipped: device=MCP, reason=no_hardware", "WARNING")
        return False

    def _get_port_info(self, port, is_visa: bool = False) -> dict:
        '''Query the specified port for device information.

        ``port`` is a ListPortInfo for serial ports (or a plain port name string
        for backward compatibility with direct callers).
        '''
        port_name = getattr(port, 'device', port) if not is_visa else port
        info = {
            'port': port_name,
            'manufacturer': 'Unknown',
            'model': 'Unknown',
            'serial_number': 'Unknown'
        }
        try:
            if is_visa:
                inst = self._visa_rm.open_resource(port_name, timeout=1)
                try:
                    idn = inst.query('*IDN?').split(',')
                    info['manufacturer'] = idn[0] if len(idn) > 0 else ''
                    info['model'] = idn[1] if len(idn) > 1 else ''
                    info['serial_number'] = idn[2] if len(idn) > 2 else ''
                except Exception:
                    pass
                finally:
                    inst.close()
            else:
                # USB descriptor info first (useful for non-SCPI devices like the Arduino RMC).
                self._fill_usb_port_info(info, port)

                common_bauds = [9600, 115200, 57600, 19200, 4800, 38400]
                existing_bauds = [e['baud'] for e in self.devices if e['port_type'] == 'Serial']
                all_baud = list(dict.fromkeys(common_bauds + existing_bauds))

                for baud in all_baud:
                    try:
                        with serial.Serial(port=port_name, baudrate=baud, timeout=0.5, write_timeout=0.5) as ser:
                            ser.reset_input_buffer()
                            ser.reset_output_buffer()
                            ser.write(b'*IDN?\n')
                            response = bytearray()
                            deadline = time.monotonic() + 0.5
                            last_data_at = None
                            while time.monotonic() < deadline:
                                waiting = ser.in_waiting
                                if waiting:
                                    response.extend(ser.read(waiting))
                                    last_data_at = time.monotonic()
                                    if b'\n' in response:
                                        break
                                elif response and last_data_at and time.monotonic() - last_data_at >= 0.05:
                                    break
                                time.sleep(0.01)

                            resp = response.decode('ascii', errors='replace').strip()
                            if resp and ',' in resp:
                                parts = resp.split(',')
                                info['manufacturer'] = parts[0] if len(parts) > 0 else ''
                                info['model'] = parts[1] if len(parts) > 1 else ''
                                info['serial_number'] = parts[2] if len(parts) > 2 else ''
                                info['baud'] = baud
                                break
                    except Exception:
                        continue
        except Exception:
            pass
        return info

    @staticmethod
    def _fill_usb_port_info(info: dict, port):
        """Populate manufacturer/model/serial from the OS USB descriptor (fallback for non-SCPI devices)."""
        desc = (getattr(port, 'description', '') or '').strip()
        if desc:
            info['description'] = desc
            name = desc.split('(')[0].strip()
            if name:
                info['model'] = name
                info['manufacturer'] = name.split(' ')[0] if ' ' in name else name
        sn = (getattr(port, 'serial_number', '') or '').strip()
        if sn:
            info['serial_number'] = sn
        vid = getattr(port, 'vid', None)
        pid = getattr(port, 'pid', None)
        if vid is not None and pid is not None:
            info['vid'] = vid
            info['pid'] = pid

    def next_device_name(self, device_type: str, params: dict = None) -> str:
        """Return the next auto-numbered name for a device type.

        MCP stays "MCP". RLB names are grouped by channel count (RLB8-1,
        RLB32-1, ...); other types are DMM1, DMM2, ...
        """
        if device_type == "MCP":
            return "MCP"

        params = params or {}
        connected = self.state.get_connected_devices_snapshot()

        if device_type == "RLB":
            channels = int(params.get("channels", 8))
            prefix = f"RLB{channels}"
            pattern = re.compile(rf'^{re.escape(prefix)}-(\d+)$', re.IGNORECASE)
            numbers = []
            for name in connected:
                m = pattern.match(name)
                if m:
                    numbers.append(int(m.group(1)))
            return f"{prefix}-{max(numbers) + 1 if numbers else 1}"

        prefix = device_type.upper()
        numbers = []
        for name in connected:
            if name.upper().startswith(prefix):
                digits = re.sub(r'[^0-9]', '', name)
                if digits:
                    numbers.append(int(digits))
        return f"{prefix}{max(numbers) + 1 if numbers else 1}"

    def connect_device(self, device_name: str, device_type: str, port: Optional[str], params: dict) -> bool:
        """Connect a device by type with the given parameters."""
        if device_type == "MCP":
            # MCP is a single HID device; its name is fixed to "MCP".
            return self._connect_mcp("MCP", params)
        if device_type == "BPS":
            return self._connect_bps(device_name, params)

        # RLB with 8 channels is a USB HID relay addressed by USB Bus/Address
        # (carried in 'port'), not a serial port.
        is_usb_relay = device_type == "RLB" and int(params.get("channels", 8)) == 8

        if is_usb_relay:
            if not port:
                self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] Connect rejected: device={device_name}, reason=no_usb_address", "ERROR", popup=True)
                return False
            info = {}
            manufacturer = "USB"
            model = "USBRelay8"
            serial_number = "Unknown"
        else:
            if not port:
                self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] Connect rejected: device={device_name}, reason=no_port", "ERROR", popup=True)
                return False

            info = self.state.get_available_port_info(port)
            if not info:
                self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] Connect rejected: port={port}, reason=not_available", "ERROR", popup=True)
                return False

            manufacturer = info.get("manufacturer", "Unknown")
            model = info.get("model", "Unknown")
            serial_number = info.get("serial_number", "Unknown")

        if is_usb_relay:
            adapter = USBRelay8Adapter(
                device_name,
                log_fn=self._emit_log,
                channels=8,
                port=port,
            )
        elif device_type == "RLB":
            channels = int(params.get("channels", 8))
            adapter = RelayAdapter(
                device_name,
                log_fn=self._emit_log,
                slaveaddress=params.get("slaveaddress", 1),
                channels=channels,
                baudrate=params.get("baudrate", 9600),
                read_timeout=params.get("read_timeout", 0.2),
                close_port_after_each_call=params.get("close_port_after_each_call", False),
            )
        else:
            adapter = DeviceAdapter(
                device_name,
                manufacturer=manufacturer,
                model=model,
                serial_number=serial_number,
                baud=params.get("baudrate", 9600),
                timeout=params.get("timeout", 1),
                log_fn=self._emit_log,
            )

        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] Connect started: device={device_name}, port={port}, model={model}, serial={serial_number}", "INFO")

        try:
            if not is_usb_relay:
                adapter.open(port)
            if device_type == "RMC":
                time.sleep(1.0)  # Arduino Nano serial init delay
        except Exception as exc:
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] Connect failed: device={device_name}, port={port}, error={exc}", "ERROR", popup=True)
            return False

        self.adapters[device_name] = adapter

        if is_usb_relay:
            device_info = self.state.connect_device_state(device_name, None, info={"usb": port}, params=params)
        else:
            device_info = self.state.connect_device_state(device_name, port, params=params)
        if not device_info:
            adapter.close()
            self.adapters.pop(device_name, None)
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] Connect canceled: device={device_name}, port={port}, reason=stale_port_state", "ERROR", popup=True)
            return False

        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] Device connected: device={device_name}, port={port}", "INFO")
        self.event_bus.emit(EventBus.DEVICE_CONNECTION_CHANGED)
        return True

    def _connect_mcp(self, device_name: str, params: dict) -> bool:
        """Enable the MCP2221 with the configured I2C speed and register bytes."""
        i2c_speed = int(params.get("i2c_speed", 100000))
        reg_bytes = int(params.get("reg_bytes", 1))

        if not self.mcp_adapter:
            self.event_bus.emit(EventBus.LOG_MESSAGE, "[DeviceManager] MCP adapter not available", "ERROR", popup=True)
            return False

        if not self.mcp_adapter.enable(i2c_speed=i2c_speed, reg_bytes=reg_bytes):
            if not self.mcp_adapter.is_enabled():
                self.event_bus.emit(EventBus.LOG_MESSAGE, "[DeviceManager] MCP enable failed", "ERROR", popup=True)
                return False

        info = {"i2c_speed": i2c_speed, "reg_bytes": reg_bytes}
        self.state.connect_device_state(device_name, None, info=info, params=info)
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] MCP connected: i2c_speed={i2c_speed}, reg_bytes={reg_bytes}", "INFO")
        self.event_bus.emit(EventBus.DEVICE_CONNECTION_CHANGED)
        return True

    def _connect_bps(self, device_name: str, params: dict) -> bool:
        """Connect a Bidirectional Power Supply (BIC-2200) over CANbus."""
        adapter = BPSAdapter(
            device_name,
            log_fn=self._emit_log,
            interface=params.get("interface", "pcan"),
            channel=params.get("channel", "PCAN_USBBUS1"),
            address=params.get("address", 0),
            bitrate=params.get("bitrate", 250000),
            timeout=params.get("timeout", 1.0),
        )
        # BPS is initialized lazily per test step (open/close) so that multiple
        # BPS devices sharing a PCAN channel do not hold the bus simultaneously.
        self.adapters[device_name] = adapter
        info = {
            "interface": params.get("interface", "pcan"),
            "channel": params.get("channel", "PCAN_USBBUS1"),
            "address": params.get("address", 0),
        }
        self.state.connect_device_state(device_name, None, info=info, params=params)
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] BPS connected: device={device_name}, channel={params.get('channel')}", "INFO")
        self.event_bus.emit(EventBus.DEVICE_CONNECTION_CHANGED)
        return True

    def disconnect_device(self, device_name):
        '''Handle device disconnection logic, update state, and emit events'''

        if device_name in self.adapters:
            adapter = self.adapters[device_name]
            adapter.close()
            del self.adapters[device_name]
        elif device_name == "MCP" and self.mcp_adapter:
            self.mcp_adapter.disable()

        disconnected = self.state.disconnect_device_state(device_name)
        if not disconnected:
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] Disconnect skipped: device={device_name}, reason=not_connected", "WARNING")
            return

        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] Device disconnected: device={device_name}", "INFO")
        self.event_bus.emit(EventBus.DEVICE_CONNECTION_CHANGED)

    def get_adapter(self, device_name) -> DeviceAdapter:
        '''Return the interface for a specific connected device'''
        resolved_name = self.resolve_step_device_name(device_name)
        if resolved_name and resolved_name.upper().startswith("MCP"):
            return self.mcp_adapter
        if resolved_name:
            return self.adapters.get(resolved_name)
        return None

    def resolve_step_device_name(self, step_device_name: str) -> Optional[str]:
        '''Resolve test-step device names to a connected device name.'''
        if not step_device_name:
            return None

        # MCP special path ("MCP" or "MCP:0x08").
        if step_device_name.upper().startswith("MCP"):
            return "MCP"

        # Exact match against connected devices.
        connected = self.state.get_connected_devices_snapshot()
        if step_device_name in connected:
            return step_device_name

        # Fallback: match by type prefix (dmm -> first DMM connection).
        normalized = re.sub(r'[^a-z0-9]', '', step_device_name.lower())
        type_prefix = {
            "dmm": "DMM",
            "ups": "UPS",
            "rlb": "RLB",
            "psu": "PSU",
            "eld": "ELD",
            "pwa": "PWA",
            "rmc": "RMC",
            "bps": "BPS",
        }
        for key, prefix in type_prefix.items():
            if key in normalized:
                matches = [name for name in connected if name.upper().startswith(prefix)]
                if matches:
                    return matches[0]

        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] Resolve failed: step_device={step_device_name}", "WARNING")
        return None

    def shutdown(self):
        '''Cleanly shutdown all device connections'''
        for device_name in list(self.adapters.keys()):
            self.disconnect_device(device_name)
        if self.mcp_adapter:
            self.mcp_adapter.shutdown()
        if self._visa_rm:
            try:
                self._visa_rm.close()
            except Exception:
                pass

    def set_mcp_adapter(self, mcp_adapter):
        '''Set the MCP adapter for I2C communication'''
        self.mcp_adapter = mcp_adapter

    def _emit_log(self, msg: str):
        """Adapter log callback that forwards messages through the event bus."""
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[DeviceManager] {msg}", "INFO")
