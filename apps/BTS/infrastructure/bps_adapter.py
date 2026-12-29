"""Bidirectional Power Supply (MEAN WELL BIC-2200) adapter over CANbus."""

from __future__ import annotations

from infrastructure.bic2200 import BIC2200


class BPSAdapter:
    """Wraps a BIC2200 and exposes the DeviceAdapter-like connect interface."""

    def __init__(
        self,
        device_slot: str,
        log_fn=None,
        interface: str = "pcan",
        channel: str = "PCAN_USBBUS1",
        address: int = 0,
        bitrate: int = 250000,
        timeout: float = 1.0,
    ):
        """Store the CAN connection settings; open() creates the underlying BIC2200."""
        self.device_slot = device_slot
        self._log = log_fn
        self._interface = interface
        self._channel = channel
        self._address = address
        self._bitrate = bitrate
        self._timeout = timeout
        self._bic = None

    def open(self):
        """Open the CAN bus and create the BIC2200 protocol driver."""
        self._bic = BIC2200(
            channel=self._channel,
            interface=self._interface,
            address=self._address,
            bitrate=self._bitrate,
            timeout=self._timeout,
        )
        if self._log:
            self._log(f"[{self.device_slot}] BPS connected on {self._channel}")

    def close(self):
        """Close the CAN bus and drop the BIC2200 handle."""
        if self._bic:
            self._bic.close()
            self._bic = None

    @property
    def is_connected(self) -> bool:
        """True while the CAN bus handle is open."""
        return self._bic is not None

    def write_command(self, cmd_code: int, value: int, data_bytes: int = 2):
        """Write a raw value to a command with an explicit payload length."""
        if self._bic is None:
            raise RuntimeError(f"[{self.device_slot}] BPS is not connected")
        self._bic.write_register(cmd_code, value, data_bytes)

    def read_command(self, cmd_code: int, data_bytes: int = 2):
        """Read a raw value from a command with an explicit payload length."""
        if self._bic is None:
            raise RuntimeError(f"[{self.device_slot}] BPS is not connected")
        return self._bic.read_register(cmd_code, data_bytes)
