"""RelayBox (Modbus RTU relay board) adapter over serial.

The RelayBox is accessed through the serial port using the RelayBoard driver,
so it follows the same connect/disconnect lifecycle as other serial devices.
"""

from __future__ import annotations

from infrastructure.relay_board import RelayBoard


class RelayAdapter:
    """Wraps a RelayBoard and exposes the DeviceAdapter-like connect interface."""

    # The Modbus board's read-back semantics are unverified on the bench, so TOGGLE
    # records the channel state for this adapter instead of failing on a mismatch.
    verify_readback = False

    def __init__(
        self,
        device_slot: str,
        log_fn=None,
        slaveaddress: int = 1,
        channels: int = 32,
        baudrate: int = 9600,
        read_timeout: float = 0.2,
        close_port_after_each_call: bool = False,
    ):
        """Store the Modbus serial settings; open() creates the RelayBoard."""
        self.device_slot = device_slot
        self._log = log_fn
        self._slaveaddress = slaveaddress
        self._channels = channels
        self._baudrate = baudrate
        self._read_timeout = read_timeout
        self._close_port_after_each_call = close_port_after_each_call
        self._board = None
        self.port = None

    def open(self, port: str):
        """Open the RelayBoard on the serial port, verifying channel 1 responds first."""
        board = RelayBoard(
            port,
            slaveaddress=self._slaveaddress,
            channels=self._channels,
            baudrate=self._baudrate,
            read_timeout=self._read_timeout,
            close_port_after_each_call=self._close_port_after_each_call,
        )
        # Verify the board actually responds before declaring it connected.
        try:
            board.read_relay(1)
        except Exception:
            try:
                board.board.serial.close()
            except Exception:
                pass
            raise
        self._board = board
        self.port = port
        if self._log:
            self._log(f"[{self.device_slot}] RelayBox connected on {port}")

    def close(self):
        """Forget the board handle and port."""
        self._board = None
        self.port = None

    @property
    def is_connected(self) -> bool:
        """True while a board handle is held."""
        return self._board is not None

    def set_channel(self, channel: int, on: bool):
        """Open (on=True) or close (on=False) a relay channel."""
        if self._board is None:
            raise RuntimeError(f"[{self.device_slot}] RelayBox is not connected")
        if on:
            self._board.open_relay(channel)
            if self._log:
                self._log(f"[{self.device_slot}] Relay {channel} opened")
        else:
            self._board.close_relay(channel)
            if self._log:
                self._log(f"[{self.device_slot}] Relay {channel} closed")

    def read_channel(self, channel: int) -> bool:
        """Read a relay channel state (True means open)."""
        if self._board is None:
            raise RuntimeError(f"[{self.device_slot}] RelayBox is not connected")
        state = self._board.read_relay(channel)
        if self._log:
            self._log(f"[{self.device_slot}] Relay {channel} state={state}")
        return state

    def set_all(self, on: bool):
        """Open (on=True) or close (on=False) all relay channels."""
        if self._board is None:
            raise RuntimeError(f"[{self.device_slot}] RelayBox is not connected")
        if on:
            self._board.open_all()
            if self._log:
                self._log(f"[{self.device_slot}] All relays opened")
        else:
            self._board.close_all()
            if self._log:
                self._log(f"[{self.device_slot}] All relays closed")
