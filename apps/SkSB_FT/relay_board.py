"""A Modbus RTU relay board on a CH343 serial port (the one the operator supplies).

Ported from BTS (apps/BTS/infrastructure/relay_board.py). One coil register per
channel: writing 0x0100 opens it, 0x0200 closes it, and reading the register says
which state it is in. The state convention is the board's own - True is "open"
(COM connected to NO, LED on), False is "closed" (COM on NC).

The channel count is a property of the board (8 here, 32 in BTS), not of the
protocol: everything below works the same for either.
"""
from minimalmodbus import Instrument


class RelayBoard:
    """One relay board: open/close/read channels, or all of them at once."""

    def __init__(self, port, slaveaddress=1, channels=8, baudrate=9600,
                 read_timeout=0.2):
        """Open the board's serial port; the port stays open between calls."""
        self.board = Instrument(port=port, slaveaddress=slaveaddress,
                                close_port_after_each_call=False, debug=False)
        self.board.serial.baudrate = baudrate
        self.board.serial.timeout = read_timeout
        self.channels = int(channels)

    def check_channel(self, channel):
        """The channel number as an int, refusing anything outside the board's range."""
        channel = int(channel)
        if not 1 <= channel <= self.channels:
            raise ValueError(f"relay channel must be 1..{self.channels}, got {channel}")
        return channel

    def open_relay(self, channel):
        """Open one channel (COM to NO, LED on)."""
        channel = self.check_channel(channel)
        # Function code 6 = write single register; 0x0100 is the board's "open" value.
        self.board.write_register(channel, value=0x0100, functioncode=6)

    def close_relay(self, channel):
        """Close one channel (COM to NC)."""
        channel = self.check_channel(channel)
        self.board.write_register(channel, value=0x0200, functioncode=6)

    def set_relay(self, channel, state):
        """Open the channel when `state` is true, otherwise close it."""
        if state:
            self.open_relay(channel)
        else:
            self.close_relay(channel)

    def open_all(self):
        """Open every channel at once (register 0 is the broadcast address)."""
        self.board.write_register(0, value=0x0700, functioncode=6)

    def close_all(self):
        """Close every channel at once (register 0 is the broadcast address)."""
        self.board.write_register(0, value=0x0800, functioncode=6)

    def read_relay(self, channel):
        """True when the channel is open; one register read is also the probe."""
        channel = self.check_channel(channel)
        return 1 == self.board.read_register(channel)

    def close(self):
        """Release the serial port; a failure here is ignored (already closed)."""
        try:
            self.board.serial.close()
        except Exception:
            pass
