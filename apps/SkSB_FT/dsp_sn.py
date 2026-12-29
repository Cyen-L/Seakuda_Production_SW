"""Battery serial number through the DSP at 0x0B.

The board talks to the fuel gauge and the BMS through the DSP, and the DSP is
what the UPS asks for the pack serial number. Writing that number is a framed
command of its own (BMS v5 protocol), not a data-memory write on a TI gauge:

    write   0xB1, flags, length, serial ASCII, CRC-8   (flags 0x01 = replace)
    status  0xB3: 0x02 0x00 = OK, 0x03 <error code> = refused
    check   0xB2 length + 0xC0.. characters (up to 32 characters)
    UPS     0x1C, 22 bytes - the first 22 characters, as the UPS reads them

Ported from temp/sn_tool.py, which drove the same protocol through PyMCP2221A.

The DSP in this build replaces a stored serial number whether or not the frame
asks for it, and answers 0x03 0x0E ('a different SN is already stored') even
when it has already replaced it. So the write is judged by what the DSP reads
back, not by that status: the frame carries flags 0x01 when a different number
is stored (the protocol's way of asking for the replacement), and the step notes
what was replaced. The UPS view at 0x1C is reported but not judged - on the
bench it lags behind the stored number.
"""
from __future__ import annotations

import time

DSP_ADDRESS = 0x0B

CMD_UPS_SN = 0x1C
CMD_WRITE_SN = 0xB1
CMD_SN_LEN = 0xB2
CMD_SN_STATUS = 0xB3
CMD_SN_CHAR0 = 0xC0

SN_MAX = 32
UPS_SN_LEN = 22

ST_BUSY, ST_OK, ST_ERROR = 1, 2, 3

ERR_DIFFERENT_SN = 14
ERROR_TEXT = {
    6: "flash error",
    7: "flash verify error",
    13: "SN not valid (1-32 printable characters)",
    14: "a different SN is already stored",
}

# The DSP answers 0xB3 within one flash write; while it is writing it does not
# acknowledge at all, which is why a refused read is polled rather than failed.
POLL_SEC = 0.03
STATUS_TIMEOUT_SEC = 3.0
WRITE_ATTEMPTS = 3

# 0xB3 says OK before the new number is readable: 0xB2 still answers 0 for a
# moment (seen on the bench), so the read-back is retried instead of read once.
READBACK_TIMEOUT_SEC = 2.0
READBACK_POLL_SEC = 0.05

# A single read can come back 0x0000 / 0xFFFF while the DSP is busy (seen right
# after a write, and again one second later), so the whole read is retried.
READ_TRIES = 10
READ_RETRY_SEC = 0.1


class SerialNumberError(Exception):
    """A DSP answer that fails the step; the message goes into the step's info."""


def crc8(data) -> int:
    """CRC-8, polynomial 0x07, as the DSP expects it on the 0xB1 frame."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def check_serial_text(text):
    """(serial, ASCII bytes), or SerialNumberError: 1-32 printable ASCII characters."""
    serial = str(text or "").strip()
    try:
        raw = serial.encode("ascii")
    except UnicodeEncodeError:
        raise SerialNumberError("SN: only English letters, digits and symbols")
    if not 1 <= len(raw) <= SN_MAX:
        raise SerialNumberError(f"SN must be 1-{SN_MAX} characters (got {len(raw)})")
    if any(not 0x20 <= byte <= 0x7E for byte in raw):
        raise SerialNumberError("SN contains a character that cannot be stored")
    return serial, raw


def make_write_payload(raw, overwrite: bool = False) -> bytes:
    """The 0xB1 payload (the command byte is the register the frame is sent to)."""
    payload = bytes([0x01 if overwrite else 0x00, len(raw)]) + bytes(raw)
    return payload + bytes([crc8(bytes([CMD_WRITE_SN]) + payload)])


def read_serial(adapter, address: int = DSP_ADDRESS):
    """The full serial number from 0xB2 / 0xC0.., or None when none is stored.

    The DSP occasionally answers a read with 0x0000 / 0xFFFF or drops a character
    while it is busy, so an implausible answer is retried before it counts.
    """
    blank = object()
    failure = None
    for attempt in range(READ_TRIES):
        try:
            serial = _read_serial_once(adapter, address, blank)
        except SerialNumberError as exc:
            failure = exc
        else:
            if serial is not blank:
                return serial
            failure = None
        if attempt + 1 < READ_TRIES:
            time.sleep(READ_RETRY_SEC)

    if failure is not None:
        raise failure
    return None


def _read_serial_once(adapter, address, blank):
    """One pass over 0xB2 / 0xC0..; returns `blank` when no number is stored."""
    length = _read_word(adapter, address, CMD_SN_LEN)
    if length is None:
        raise SerialNumberError(f"SN length read failed at 0x{CMD_SN_LEN:02X}")
    if length == 0 or length > SN_MAX:
        return blank

    out = bytearray()
    for index in range((length + 1) // 2):
        word = _read_word(adapter, address, CMD_SN_CHAR0 + index)
        if word is None:
            raise SerialNumberError(
                f"SN character read failed at 0x{CMD_SN_CHAR0 + index:02X}")
        out += bytes([word & 0xFF, word >> 8])
    return out[:length].decode("ascii", "replace")


def read_ups_serial(adapter, address: int = DSP_ADDRESS):
    """The first 22 characters, as the UPS reads them from 0x1C."""
    data = adapter.read_bytes(address, CMD_UPS_SN, UPS_SN_LEN)
    if data is None:
        raise SerialNumberError(f"UPS serial read failed at 0x{CMD_UPS_SN:02X}")
    if len(data) != UPS_SN_LEN:
        raise SerialNumberError(
            f"UPS serial read returned {len(data)} of {UPS_SN_LEN} bytes")
    if all(byte == 0xFF for byte in data):
        return None
    return bytes(data).rstrip(b"\x00").decode("ascii", "replace")


def write_serial(adapter, serial, address: int = DSP_ADDRESS):
    """Write the serial number and check it back. Returns (serial, replaced, ups).

    `replaced` is the serial the DSP held before the write (None on a blank part),
    `ups` what 0x1C returns afterwards (None when it cannot be read).
    """
    serial, raw = check_serial_text(serial)
    previous = _read_stored(adapter, address)
    overwrite = bool(previous) and previous != serial

    state, error = _send_and_wait(adapter, address, make_write_payload(raw, overwrite))
    # 0x0E is a report, not a refusal: this DSP has been seen to replace the
    # stored number and answer 0x0E in the same exchange. The read-back decides.
    if state == ST_ERROR and error != ERR_DIFFERENT_SN:
        raise SerialNumberError(
            f"write failed: error {error} ({ERROR_TEXT.get(error, 'unknown')})")

    stored = _wait_for_stored(adapter, address, serial)
    if stored != serial:
        shown = "nothing" if stored is None else f"'{stored}'"
        raise SerialNumberError(
            f"read back {shown} after {READBACK_TIMEOUT_SEC:g}s, expected '{serial}'")

    return serial, previous, _read_ups(adapter, address)


def _wait_for_stored(adapter, address, expected):
    """Poll 0xB2/0xC0.. until they show `expected`, or the timeout runs out.

    The DSP answers 0xB3 before the number is readable, so the first read after a
    write can still come back empty; that is a slow commit, not a failed write.
    """
    deadline = time.monotonic() + READBACK_TIMEOUT_SEC
    stored = None
    while True:
        try:
            stored = read_serial(adapter, address)
        except SerialNumberError:
            stored = None
        if stored == expected or time.monotonic() >= deadline:
            return stored
        time.sleep(READBACK_POLL_SEC)


def _read_stored(adapter, address):
    """What the DSP holds now; None when it is blank or does not answer."""
    try:
        return read_serial(adapter, address)
    except SerialNumberError:
        return None


def _read_ups(adapter, address):
    """The 0x1C view, or None - it is recorded, never used to fail the step."""
    try:
        return read_ups_serial(adapter, address)
    except SerialNumberError:
        return None


def _read_word(adapter, address, command):
    """One little-endian 16-bit register from the DSP, or None when it does not answer."""
    data = adapter.read_bytes(address, command, 2)
    if data is None or len(data) < 2:
        return None
    return data[0] | (data[1] << 8)


def _send_and_wait(adapter, address, payload):
    """Send the 0xB1 frame and poll 0xB3. Returns (state, error code)."""
    for _attempt in range(WRITE_ATTEMPTS):
        if not adapter.write_bytes(address, CMD_WRITE_SN, payload):
            raise SerialNumberError(f"SN frame write failed at 0x{CMD_WRITE_SN:02X}")

        deadline = time.monotonic() + STATUS_TIMEOUT_SEC
        while time.monotonic() < deadline:
            time.sleep(POLL_SEC)
            status = adapter.read_bytes(address, CMD_SN_STATUS, 2)
            if status is None or len(status) < 2:
                continue                 # flash busy: the DSP is not answering yet
            state, error = status[0], status[1]
            if state == ST_BUSY:
                continue
            if state in (ST_OK, ST_ERROR):
                return state, error
            break                        # 00 00: not received, send the frame again

    raise SerialNumberError("the DSP did not answer 0xB3")
