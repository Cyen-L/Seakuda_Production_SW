"""Device type definitions for the engineer New Connection dialog.

Mirrors the BTS device table (same labels and parameter names) and adds the
FT-only device families (LCD, LCD_DATA, GSC) that FT programs can name.
"""

from __future__ import annotations

from dataclasses import dataclass

ARDUINO_VID = 0x2341


@dataclass(frozen=True)
class DeviceParam:
    """One parameter of a device type: form label, default and optional choices."""

    key: str
    label: str
    default: object
    choices: tuple = ()

    @property
    def is_bool(self) -> bool:
        """True when the form should show a check box instead of a text field."""
        return isinstance(self.default, bool)

    @property
    def is_choice(self) -> bool:
        """True when the value is one of a fixed list, so the form shows a combo."""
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
    """What the New Connection dialog needs to know about one kind of device.

    `needs_port` is False for devices found by other means: the MCP board is on the
    PC's I2C bridge and BPS channels are selected by CAN channel name.
    """

    code: str
    label: str
    needs_port: bool
    params: tuple[DeviceParam, ...]


_BAUD_TIMEOUT = (
    DeviceParam("baudrate", "Baudrate", 9600),
    DeviceParam("timeout", "Timeout (s)", 1.0),
)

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
    "LCD": DeviceType(
        "LCD",
        "LCD Module - LCD",
        needs_port=True,
        params=_BAUD_TIMEOUT,
    ),
    "LCD_DATA": DeviceType(
        "LCD_DATA",
        "LCD Data Channel - LCD_DATA",
        needs_port=True,
        params=_BAUD_TIMEOUT,
    ),
    "GSC": DeviceType(
        "GSC",
        "General Serial Controller - GSC",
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
