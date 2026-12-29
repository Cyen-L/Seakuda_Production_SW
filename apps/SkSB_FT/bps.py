"""MEAN WELL BIC-2200 bidirectional power supply, over CANbus (BPS-12 / BPS-48).

Ported from BTS (apps/BTS/infrastructure/bic2200.py and bps_adapter.py). A BPS is
not an instrument on a port: it answers raw 16-bit command codes on a PCAN
channel, values are raw register values (no scaling is applied here), and the
channel is opened for one step and closed again - two supplies on one channel
cannot hold the bus at the same time.

python-can is imported on first use, so a station with no BPS still runs when the
package is missing.
"""
from __future__ import annotations

import struct
import time

# A BPS counts its replies on the same extended CAN ids the tester asks on; the low
# three bits of the id are the supply's own address.
MSGID_CONTROLLER_TO_BIC = 0x000C0300
MSGID_BIC_TO_CONTROLLER = 0x000C0200

# Command 0x0020 reports the model as a number: the 4xxx readings are the 48 V unit
# and the 1xxx ones the 12 V unit. The step table names a supply by that suffix
# (BPS-48), so this is what tells two supplies on one rig apart.
MODEL_PROBE_COMMAND = 0x0020
MODEL_PROBE_TIMEOUT_SEC = 1.0
MODEL_BY_VALUE = {
    4400: "48", 4500: "48", 4600: "48", 4700: "48", 4800: "48",
    1000: "12", 1100: "12", 1200: "12", 1300: "12", 1400: "12", 1500: "12",
}

# How long a read waits for the supply's reply, and how many channels are probed.
READ_TIMEOUT_SEC = 3.0
CANDIDATE_CHANNELS = tuple(f"PCAN_USBBUS{i}" for i in range(1, 10))


def _can_library():
    """Import python-can on first use so a missing package is not fatal."""
    try:
        import can
    except ImportError as exc:
        raise RuntimeError(
            "python-can is not installed; install requirements.txt to drive a BPS") from exc
    return can


def list_channels(interface: str = "pcan", bitrate: int = 250000):
    """The PCAN channels that can be opened right now, in order.

    Each candidate is opened and closed again; one that raises has no adapter or no
    driver behind it and is simply not offered.
    """
    can = _can_library()
    available = []
    for channel in CANDIDATE_CHANNELS:
        try:
            bus = can.interface.Bus(channel=channel, interface=interface, bitrate=bitrate)
            bus.shutdown()
            available.append(channel)
        except Exception:
            continue
    return available


def probe_model(channel: str, interface: str = "pcan", address: int = 0,
                bitrate: int = 250000):
    """The model suffix ('12' or '48') of the supply on this channel, or None.

    One open/read/close, so a channel another supply is already using is left
    alone rather than stolen for the length of a probe.
    """
    probe = BPSAdapter("BPS", channel=channel, interface=interface, address=address,
                       bitrate=bitrate)
    try:
        probe.open(channel)
        value = probe.read_command(MODEL_PROBE_COMMAND, 2,
                                   timeout=MODEL_PROBE_TIMEOUT_SEC)
    except Exception:
        return None
    finally:
        probe.close()
    return MODEL_BY_VALUE.get(value)


class BPSAdapter:
    """One supply on one PCAN channel, opened per step (lazy_per_step)."""

    lazy_per_step = True

    def __init__(self, device_slot: str, log_fn=None, interface: str = "pcan",
                 channel: str = "PCAN_USBBUS1", address: int = 0,
                 bitrate: int = 250000, timeout: float = 1.0):
        """
        Bind this adapter to one supply without opening anything yet.

        `device_slot` is the step table's Device token (BPS-12, BPS-48) and is used
        only in log messages; `address` is the supply's 0-7 CAN station id, taken
        from the low three bits of the extended arbitration ids.
        """
        self.device_slot = device_slot
        self._log = log_fn or (lambda _message: None)
        self.interface = interface
        self.channel = channel
        self.address = int(address) & 0x07
        self.bitrate = int(bitrate)
        self.timeout = float(timeout)
        self.port = None
        self._bus = None

    # -- lifecycle ------------------------------------------------------

    def open(self, channel=None):
        """Open the CAN channel this supply answers on."""
        if channel:
            self.channel = channel
        self.port = self.channel
        can = _can_library()
        try:
            self._bus = can.interface.Bus(channel=self.channel, interface=self.interface,
                                          bitrate=self.bitrate)
        except Exception as exc:
            self._bus = None
            raise RuntimeError(
                f"[{self.device_slot}] cannot open CAN channel {self.channel}: {exc}") from exc
        self._log(f"[{self.device_slot}] BPS connected on {self.channel}")

    def close(self):
        """Shut the CAN channel down and forget the bus handle."""
        if self._bus is not None:
            try:
                self._bus.shutdown()
            except Exception:
                pass
        self._bus = None
        # Keep self.channel: it is what the next open() needs.
        self.port = None

    @property
    def is_connected(self) -> bool:
        """True while the CAN channel is open (the bus handle exists)."""
        return self._bus is not None

    def probe(self):
        """Open the channel, read the model and close it - the health check."""
        was_open = self._bus is not None
        try:
            if not was_open:
                self.open()
            value = self.read_command(MODEL_PROBE_COMMAND, 2,
                                      timeout=MODEL_PROBE_TIMEOUT_SEC)
        except Exception as exc:
            self.close()
            return False, str(exc)
        if not was_open:
            self.close()
        if value is None:
            return False, f"no reply on {self.channel}"
        model = MODEL_BY_VALUE.get(value)
        return True, f"BPS-{model} on {self.channel}" if model else f"BPS on {self.channel}"

    def model_suffix(self):
        """'12' or '48' - the model the supply reports, or None when it is silent."""
        value = self.read_command(MODEL_PROBE_COMMAND, 2, timeout=MODEL_PROBE_TIMEOUT_SEC)
        return MODEL_BY_VALUE.get(value)

    # -- raw commands ---------------------------------------------------

    def write_command(self, cmd_code: int, value: int, data_bytes: int = 2) -> bool:
        """Write a raw value with an explicit payload length (1 or 2 bytes)."""
        can = _can_library()
        if self._bus is None:
            raise RuntimeError(f"[{self.device_slot}] BPS is not connected")

        payload = struct.pack('<H', int(cmd_code))
        if data_bytes == 1:
            payload += struct.pack('<B', int(value))
        else:
            payload += struct.pack('<H', int(value))
        # Frame layout: the command code as a little-endian 16-bit word, then the
        # value in as many bytes as the command's register is wide.
        message = can.Message(arbitration_id=MSGID_CONTROLLER_TO_BIC | self.address,
                              data=payload, is_extended_id=True)
        try:
            self._bus.send(message, timeout=self.timeout)
        except Exception as exc:
            self._log(f"[{self.device_slot}] BPS write failed: cmd=0x{cmd_code:04X}, "
                      f"error={exc}")
            return False
        return True

    def read_command(self, cmd_code: int, data_bytes: int = 2,
                     timeout: float = READ_TIMEOUT_SEC):
        """Read a raw value from a command; None when the supply does not answer."""
        can = _can_library()
        if self._bus is None:
            raise RuntimeError(f"[{self.device_slot}] BPS is not connected")

        payload = struct.pack('<H', int(cmd_code))
        message = can.Message(arbitration_id=MSGID_CONTROLLER_TO_BIC | self.address,
                              data=payload, is_extended_id=True)
        try:
            self._bus.send(message, timeout=self.timeout)
        except Exception as exc:
            self._log(f"[{self.device_slot}] BPS read send failed: cmd=0x{cmd_code:04X}, "
                      f"error={exc}")
            return None

        # A reply is the command code echoed in the first two bytes followed by the
        # register's data; anything else on the bus (another supply's traffic, a
        # different command's late answer) is skipped, not treated as the reply.
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            reply = self._bus.recv(timeout=0.1)
            if reply is None:
                continue
            if reply.arbitration_id != MSGID_BIC_TO_CONTROLLER | self.address:
                continue
            if not reply.is_extended_id or len(reply.data) < 2:
                continue
            if struct.unpack('<H', reply.data[:2])[0] != int(cmd_code):
                continue
            data = bytes(reply.data[2:])
            if len(data) != data_bytes:
                self._log(f"[{self.device_slot}] BPS reply length mismatch: "
                          f"expected {data_bytes}, got {len(data)}")
                return None
            return int.from_bytes(data, byteorder='little')
        self._log(f"[{self.device_slot}] BPS read timeout: cmd=0x{cmd_code:04X}")
        return None
