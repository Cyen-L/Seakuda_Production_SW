"""USB HID 8-channel relay board (dcttech USBRelay8) and its adapter.

Boards are addressed by the serial number programmed into them (up to 5
characters, for example "SkdR1"), which is what makes several boards on one rig
distinguishable - a USB bus/address changes on every replug.

The HID protocol itself lives in the third-party `pyhid_usb_relay` package, which
is imported lazily so the app still starts - and every other device type keeps
working - when it is not installed; the adapter then simply fails to open.
"""

from __future__ import annotations


def _load_library():
    """Import pyhid_usb_relay on first use so a missing package is not fatal."""
    try:
        import pyhid_usb_relay
    except ImportError as exc:
        raise RuntimeError(
            "pyhid_usb_relay is not installed; install requirements.txt to control the USB relay boards"
        ) from exc
    return pyhid_usb_relay


def list_usb_relay_devices(on_error=None):
    """Return the serial numbers of the USB relay boards currently attached.

    A failure to list them is handed to ``on_error`` as a one-line reason
    instead of being swallowed: an empty list looks exactly like "no board
    attached", which is how a broken libusb import stayed invisible. The return
    value stays [] so every caller keeps working.
    """

    def report(reason: str):
        """Hand an enumeration failure to the optional on_error callback, ignoring its errors."""
        if on_error is None:
            return
        try:
            on_error(reason)
        except Exception:
            pass

    try:
        import pyhid_usb_relay
    except ImportError as exc:
        report(f"pyhid_usb_relay is not installed ({exc})")
        return []

    try:
        boards = pyhid_usb_relay.find(find_all=True)
    except Exception as exc:
        # A board that is not attached is not an error: find_all() simply returns
        # an empty result. Anything raised here means the enumeration itself failed.
        report(f"{type(exc).__name__}: {exc}")
        return []
    return sorted(board.serial for board in boards)


def normalize_usb_relay_serial(port) -> str:
    """Return the board serial carried by a USB relay 'port' value."""
    serial = str(port or "").strip()
    if not serial:
        raise ValueError("USB relay board requires a serial number")
    return serial


class USBRelay8Adapter:
    """Adapter for the USB HID relay boards, addressed by serial number.

    The board is opened per test step (lazy_per_step) and closed right after,
    because holding several board handles open interferes with each other.
    """

    lazy_per_step = True

    # The board reports its real relay bitmask, so TOGGLE verifies the read-back.
    verify_readback = True

    def __init__(self, device_slot: str, log_fn=None, channels: int = 8, port=None):
        """Store the slot, channel count and the board serial used to find it."""
        self.device_slot = device_slot
        self._log = log_fn
        self._channels = int(channels)
        self._relay = None
        self.port = port

    def open(self, port=None):
        """Open the board whose programmed serial equals self.port."""
        if port:
            self.port = port
        serial = normalize_usb_relay_serial(self.port)
        library = _load_library()
        try:
            self._relay = library.find(serial=serial)
        except library.DeviceNotFoundError as exc:
            raise RuntimeError(
                f"[{self.device_slot}] USB relay board '{serial}' not found "
                "(the board must be a dcttech USBRelay with that serial programmed)"
            ) from exc
        if self._log:
            self._log(f"[{self.device_slot}] USB relay connected (serial={serial})")

    def close(self):
        """Release the USB interface resources and forget the handle."""
        if self._relay is not None:
            try:
                import usb.util
                usb.util.dispose_resources(self._relay.device)
            except Exception:
                pass
        self._relay = None
        # Keep self.port: it is the persistent serial used by the next open().

    @property
    def is_connected(self) -> bool:
        """True while the HID board handle is open."""
        return self._relay is not None

    def _check_channel(self, channel: int) -> int:
        """Validate and return the 1-based channel number, raising when out of range."""
        channel = int(channel)
        if not 1 <= channel <= self._channels:
            raise ValueError(
                f"[{self.device_slot}] Relay channel must be 1..{self._channels}, got {channel}"
            )
        return channel

    def set_channel(self, channel: int, on: bool):
        """Switch one relay channel on (True) or off (False)."""
        if self._relay is None:
            raise RuntimeError(f"[{self.device_slot}] USB relay is not connected")
        channel = self._check_channel(channel)
        self._relay.set_state(channel, bool(on))
        if self._log:
            self._log(f"[{self.device_slot}] Relay {channel} {'on' if on else 'off'}")

    def read_channel(self, channel: int) -> bool:
        """Read back one relay channel state from the board (True means on)."""
        if self._relay is None:
            raise RuntimeError(f"[{self.device_slot}] USB relay is not connected")
        channel = self._check_channel(channel)
        state = bool(self._relay.get_state(channel))
        if self._log:
            self._log(f"[{self.device_slot}] Relay {channel} state={state}")
        return state

    def set_all(self, on: bool):
        """Switch every relay channel on (True) or off (False) in one frame."""
        if self._relay is None:
            raise RuntimeError(f"[{self.device_slot}] USB relay is not connected")
        # The board accepts a single all-channels frame, so this switches every
        # relay in one transaction instead of one frame per channel.
        self._relay.set_state("all", bool(on))
