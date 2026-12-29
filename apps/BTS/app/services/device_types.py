"""Device type definitions for the connection UI and DeviceManager.

Each device type declares its display label, whether it needs a serial/VISA
port, and its configurable parameters (with defaults). This table drives the
New Connection dialog's dynamic parameter form.
"""

from __future__ import annotations

from dataclasses import dataclass

# USB vendor ID shared by port identification (New Connection dialog) and
# Auto Connect: any port with this VID is an Arduino (RMC).
ARDUINO_VID = 0x2341


@dataclass(frozen=True)
class DeviceParam:
    """Description of one configurable parameter of a device type."""
    key: str
    label: str
    default: object
    choices: tuple = ()

    @property
    def is_bool(self) -> bool:
        """True when the parameter is a boolean toggle."""
        return isinstance(self.default, bool)

    @property
    def is_choice(self) -> bool:
        """True when the parameter must be picked from a fixed set of choices."""
        return bool(self.choices)

    def parse(self, text: str):
        """Coerce a user-supplied string back to the parameter's native type."""
        if isinstance(self.default, bool):
            return str(text).strip().lower() in ("true", "1", "yes", "on")
        if isinstance(self.default, int):
            return int(text)
        if isinstance(self.default, float):
            return float(text)
        return text


@dataclass(frozen=True)
class DeviceType:
    """Static definition of a connectable device type (code, UI label, port need, params)."""
    code: str
    label: str
    needs_port: bool
    params: tuple[DeviceParam, ...]


_BAUD_TIMEOUT = (
    DeviceParam("baudrate", "Baudrate", 9600),
    DeviceParam("timeout", "Timeout (s)", 1.0),
)

# RLB parameters that apply to the 8-channel USB HID board. The other RLB
# parameters (slave address, baudrate, read timeout, close-port-after-each-call)
# are Modbus-only, so the New Connection dialog hides them for the USB variant.
RLB_USB_HID_PARAMS = ("channels",)

DEVICE_TYPES = {
    "DMM": DeviceType(
        "DMM",
        "Digital Multimeter - DMM",
        needs_port=True,
        params=_BAUD_TIMEOUT,
    ),
    "UPS": DeviceType(
        "UPS",
        "Uninterruptible Power Supply - UPS",
        needs_port=True,
        params=_BAUD_TIMEOUT,
    ),
    "RLB": DeviceType(
        "RLB",
        "Relay Box - RLB",
        needs_port=True,
        params=(
            DeviceParam("channels", "Channels", 8, choices=(8, 32)),
            DeviceParam("slaveaddress", "Slave Address", 1),
            DeviceParam("baudrate", "Baudrate", 9600),
            DeviceParam("read_timeout", "Read Timeout (s)", 0.2),
            DeviceParam("close_port_after_each_call", "Close Port After Each Call", False),
        ),
    ),
    "PSU": DeviceType(
        "PSU",
        "Power Supply Unit - PSU",
        needs_port=True,
        params=_BAUD_TIMEOUT,
    ),
    "ELD": DeviceType(
        "ELD",
        "Electric Load - ELD",
        needs_port=True,
        params=_BAUD_TIMEOUT,
    ),
    "PWA": DeviceType(
        "PWA",
        "Power Analyzer - PWA",
        needs_port=True,
        params=_BAUD_TIMEOUT,
    ),
    "MCP": DeviceType(
        "MCP",
        "MCP2221 Board - MCP",
        needs_port=False,
        params=(
            DeviceParam("i2c_speed", "I2C Bus Speed (Hz)", 100000),
            DeviceParam("reg_bytes", "Register Bytes", 1),
        ),
    ),
    "RMC": DeviceType(
        "RMC",
        "Relay Module Controller - RMC",
        needs_port=True,
        params=(
            DeviceParam("baudrate", "Baudrate", 115200),
            DeviceParam("timeout", "Timeout (s)", 0.2),
        ),
    ),
    "BPS": DeviceType(
        "BPS",
        "Bidirectional Power Supply - BPS",
        needs_port=False,
        params=(
            DeviceParam("interface", "CAN Interface", "pcan"),
            DeviceParam("channel", "CAN Channel", "PCAN_USBBUS1"),
            DeviceParam("address", "Device Address", 0),
            DeviceParam("bitrate", "Bitrate", 250000),
            DeviceParam("timeout", "Timeout (s)", 1.0),
        ),
    ),
}
