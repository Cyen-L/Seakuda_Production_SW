"""MEAN WELL BIC-2200 bidirectional power supply CANbus protocol driver.

Raw read/write commands only: values are raw register values (no scaling factor
is applied here — the caller supplies raw values and the data length).
"""

from __future__ import annotations

import logging
import struct
import time

import can

logger = logging.getLogger(__name__)


class BIC2200:
    """MEAN WELL BIC-2200 bidirectional power supply CANbus control class."""

    MSGID_CONTROLLER_TO_BIC = 0x000C0300  # low 8 bits = device address
    MSGID_BIC_TO_CONTROLLER = 0x000C0200
    MSGID_BROADCAST = 0x000C03FF

    def __init__(self, channel='PCAN_USBBUS1', interface='pcan', address=0, bitrate=250000, timeout=1.0):
        """Open the CAN bus and derive the device's extended TX/RX arbitration IDs."""
        self.address = address & 0x07
        self.timeout = timeout
        self.bus = can.interface.Bus(channel=channel, bustype=interface, bitrate=bitrate)
        self.tx_id = self.MSGID_CONTROLLER_TO_BIC | self.address
        self.rx_id = self.MSGID_BIC_TO_CONTROLLER | self.address

    def write_register(self, cmd_code: int, value: int, data_bytes: int = 2) -> bool:
        """Write a raw value to a command with an explicit payload length (1 or 2 bytes).

        Returns True when the frame reached the bus, False on a CAN error.
        """
        cmd_bytes = struct.pack('<H', cmd_code)
        if data_bytes == 1:
            value_bytes = struct.pack('<B', int(value))
        else:
            value_bytes = struct.pack('<H', int(value))
        msg = can.Message(arbitration_id=self.tx_id, data=cmd_bytes + value_bytes, is_extended_id=True)
        try:
            self.bus.send(msg, timeout=self.timeout)
        except can.CanError:
            logger.error("BPS write send failed: cmd=0x%04X", cmd_code)
            return False
        return True

    def read_register(self, cmd_code: int, data_bytes: int = 2, timeout: float = 3.0):
        """Read a raw value from a command; return int or None."""
        cmd_bytes = struct.pack('<H', cmd_code)
        msg = can.Message(arbitration_id=self.tx_id, data=cmd_bytes, is_extended_id=True)
        try:
            self.bus.send(msg, timeout=self.timeout)
        except can.CanError:
            logger.error("BPS read send failed: cmd=0x%04X", cmd_code)
            return None

        start = time.time()
        while time.time() - start < timeout:
            rx = self.bus.recv(timeout=0.1)
            if rx is None:
                continue
            if rx.arbitration_id == self.rx_id and rx.is_extended_id:
                if len(rx.data) < 2:
                    continue
                resp_cmd = struct.unpack('<H', rx.data[:2])[0]
                if resp_cmd == cmd_code:
                    data = bytes(rx.data[2:])
                    if data_bytes is not None and len(data) != data_bytes:
                        logger.warning("BPS response length mismatch: expected %d, got %d", data_bytes, len(data))
                        return None
                    return int.from_bytes(data, byteorder='little')
        logger.error("BPS read timeout: cmd=0x%04X", cmd_code)
        return None

    def close(self):
        """Shut down the CAN bus handle."""
        if self.bus:
            self.bus.shutdown()


def list_available_channels(bitrate: int = 250000) -> list[str]:
    """Return the PCAN channel names that can currently be opened.

    Each candidate channel is opened and immediately closed; channels that raise
    on open are treated as unavailable (no hardware or driver).
    """
    candidates = [f"PCAN_USBBUS{i}" for i in range(1, 10)]
    available = []
    for channel in candidates:
        try:
            bus = can.interface.Bus(channel=channel, bustype="pcan", bitrate=bitrate)
            bus.shutdown()
            available.append(channel)
        except Exception:
            continue
    return available
