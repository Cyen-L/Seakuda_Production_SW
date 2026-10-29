"""Tests for the device manager: what the health check asks, and how many times.

No hardware and no VISA: the port list, the identification probe and the adapters are
stubs, so the cost of a check is counted instead of waited for.

Run with:  python tests/test_manager.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import manager  # noqa: E402
from manager import DeviceManager  # noqa: E402


class _PortInfo:
    """What serial.tools.list_ports hands back for one port."""

    def __init__(self, device, description="USB Serial Device", serial_number="A1",
                 vid=0x1234, pid=0x5678):
        self.device = device
        self.description = description
        self.serial_number = serial_number
        self.vid = vid
        self.pid = pid


class _StubAdapter:
    """A connected instrument whose probe takes `delay` and always answers."""

    def __init__(self, name, delay=0.0):
        self.name = name
        self.port = None
        self.delay = delay
        self.calls = 0

    @property
    def is_connected(self):
        return True

    def probe(self):
        self.calls += 1
        time.sleep(self.delay)
        return True, "stub"


class _StubBackend:
    """A serial port that is open and says nothing; records what is written to it."""

    def __init__(self):
        self.is_open = True
        self.writes = []
        self.alive = True

    def check_alive(self):
        if not self.alive:
            raise OSError("the port has gone away")

    def write(self, data):
        self.writes.append(data)

    def read(self, _n=256):
        return ""


class _Patched:
    """Point the manager at a fake port list for the duration of a block."""

    def __init__(self, ports, reply=""):
        self._ports = ports
        self._reply = reply

    def __enter__(self):
        self._comports = manager.serial.tools.list_ports.comports
        self._probe = DeviceManager._probe_serial_port
        self._pyvisa = manager.pyvisa
        self.probes = 0

        def probe(_port, _baud):
            self.probes += 1
            return self._reply

        manager.serial.tools.list_ports.comports = lambda: list(self._ports)
        DeviceManager._probe_serial_port = staticmethod(probe)
        manager.pyvisa = None
        return self

    def __exit__(self, *exc):
        manager.serial.tools.list_ports.comports = self._comports
        DeviceManager._probe_serial_port = self._probe
        manager.pyvisa = self._pyvisa
        return False


def _manager():
    return DeviceManager(log_fn=lambda *_args: None)


def test_an_identified_port_is_not_asked_again():
    """The first pass costs one probe; the next must not touch the port at all."""
    with _Patched([_PortInfo("COM3")], reply="Rigol Technologies,DM3058E,A1") as patched:
        devices = _manager()
        first = devices.refresh_ports()
        after_first = patched.probes
        devices.refresh_ports()

        assert after_first == 1, after_first
        assert patched.probes == after_first, patched.probes
        assert devices._type_for_port(first["COM3"]) == "DMM"


def test_a_silent_port_is_asked_again_on_the_next_pass():
    """An instrument that was still waking up must not be written off."""
    with _Patched([_PortInfo("COM4")]) as patched:
        devices = _manager()
        devices.refresh_ports()
        devices.refresh_ports()

        assert patched.probes == 2 * len(manager.PROBE_BAUDS), patched.probes


def test_a_different_instrument_on_the_same_port_is_asked_again():
    with _Patched([_PortInfo("COM5", serial_number="A1")],
                  reply="Rigol Technologies,DM3058E,A1") as patched:
        devices = _manager()
        devices.refresh_ports()
        manager.serial.tools.list_ports.comports = lambda: [
            _PortInfo("COM5", serial_number="B2")]
        devices.refresh_ports()

        assert patched.probes == 2, patched.probes


def test_only_the_short_baud_list_is_swept():
    assert manager.PROBE_BAUDS == (9600, 115200)
    assert manager.IDENTIFY_TIMEOUT_SEC <= 0.2


def test_the_devices_are_asked_in_parallel():
    """Four silent instruments used to add up their timeouts one after another."""
    devices = _manager()
    tokens = ["PSU1", "PSU2", "ELD1", "DMM1"]
    for token in tokens:
        devices.adapters[token] = _StubAdapter(token, delay=0.2)
        devices.types[token] = manager.token_type(token)

    started = time.time()
    results = devices.check(tokens)
    elapsed = time.time() - started

    assert all(results.values())
    assert set(results) == set(tokens)
    # One after another this is 0.8 s; in parallel it is one 0.2 s probe.
    assert elapsed < 0.6, elapsed


def test_a_probe_that_throws_is_a_device_that_is_missing():
    devices = _manager()
    devices.adapters["PSU1"] = _StubAdapter("PSU1")
    devices.types["PSU1"] = "PSU"
    devices.adapters["PSU1"].probe = lambda: (_ for _ in ()).throw(RuntimeError("boom"))

    assert devices.check(["PSU1"]) == {"PSU1": (False, "boom")}


def test_two_tokens_that_name_one_instrument_are_probed_once():
    """'PSU1' in one row and 'PSU' in another are one instrument, not two.

    Asking it twice put two *IDN? down one session; one reply came back between them,
    the other read waited out the VISA timeout (VI_ERROR_TMO) and the health check
    dropped the connection the first token was still using.
    """
    devices = _manager()
    adapter = _StubAdapter("PSU1")
    devices.adapters["PSU1"] = adapter
    devices.types["PSU1"] = "PSU"

    results = devices.check(["PSU1", "PSU"])

    assert adapter.calls == 1, adapter.calls
    assert results == {"PSU1": (True, "stub"), "PSU": (True, "stub")}, results


def test_a_query_holds_the_connection_for_its_whole_exchange():
    """One query is one write+read: a second query must not slip in between."""
    import threading

    from devices import DeviceAdapter

    class _Session:
        """A session whose read fails if another write landed after its own."""

        def __init__(self):
            self.pending = 0
            self._lock = threading.Lock()

        def write(self, _data):
            with self._lock:
                self.pending += 1
            time.sleep(0.05)

        def read(self, _n=None):
            with self._lock:
                if self.pending != 1:
                    raise RuntimeError("VI_ERROR_TMO")
                self.pending -= 1
            return "IDN"

    adapter = DeviceAdapter("DMM1", "Rigol Technologies", "DM3058E", "A1")
    adapter._backend = _Session()

    answers = []

    def ask():
        answers.append(adapter.query("*IDN?", delay=0))

    threads = [threading.Thread(target=ask) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert answers == ["IDN", "IDN"], answers


def test_the_lcd_module_is_recognised_from_its_usb_ids():
    """1027:24577 is the FTDI adapter; nothing is sent to the port to find that out."""
    port = _PortInfo("COM9", description="USB Serial Port (COM9)",
                     vid=0x0403, pid=0x6001)
    with _Patched([port]) as patched:
        devices = _manager()
        ports = devices.refresh_ports()

        assert devices._type_for_port(ports["COM9"]) == "LCD"
        assert patched.probes == 0, "the LCD must never be asked *IDN?"


def test_an_unknown_usb_id_is_still_interviewed():
    """Only the known VID:PID skips the probe; everything else is asked as before."""
    with _Patched([_PortInfo("COM10")]) as patched:
        devices = _manager()
        devices.refresh_ports()

        assert patched.probes == len(manager.PROBE_BAUDS), patched.probes


def test_the_relay_token_names_the_relay_device_type():
    """A relay token that resolves to no type is never connected at all."""
    assert manager.token_type("RLB") == "RLB"
    assert manager.token_type("RLB1") == "RLB"
    assert "RLB" in manager.DEVICE_TYPES


def test_a_relay_board_is_offered_by_its_serial_and_wanted():
    """The board has no port and no *IDN?: its programmed serial is what is offered."""
    with _Patched([]):
        devices = _manager()
        original = manager.list_usb_relay_devices
        manager.list_usb_relay_devices = lambda: ["SkdR1"]
        try:
            ports = devices.refresh_ports()
        finally:
            manager.list_usb_relay_devices = original

        assert "SkdR1" in ports
        assert devices._type_for_port(ports["SkdR1"]) == "RLB"
        assert devices._missing_instruments(["RLB1"]) == [("RLB1", "RLB")]


def test_the_lcd_token_names_the_lcd_device_type():
    assert manager.token_type("LCD") == "LCD"
    assert manager.token_type("LCD1") == "LCD"
    assert "LCD" in manager.DEVICE_TYPES
    assert "LCD" in manager.NO_IDENTIFICATION_TYPES


def test_the_lcd_health_check_touches_the_port_without_writing():
    """A line down the LCD's port may be a command, so the check sends nothing."""
    from devices import DeviceAdapter

    adapter = DeviceAdapter("LCD", "FTDI", "FT232R", "A1", identify=False)
    backend = _StubBackend()
    adapter._backend = backend
    adapter.port = "COM9"

    connected, detail = adapter.probe()

    assert connected, detail
    assert backend.writes == [], backend.writes

    backend.alive = False
    connected, _detail = adapter.probe()
    assert not connected, "an unplugged LCD must still go red"


def test_write_bytes_sends_every_byte_and_no_newline():
    """A binary frame goes out as it is; the text path keeps its terminator."""
    from devices import SerialBackend

    sent = []

    class _Conn:
        def write(self, data):
            sent.append(data)

    backend = SerialBackend("COM9")
    backend._conn = _Conn()

    backend.write_bytes(bytes.fromhex("00 01 A0"))
    backend.write("5")

    assert sent == [b"\x00\x01\xa0", b"5\n"], sent


if __name__ == '__main__':
    test_an_identified_port_is_not_asked_again()
    test_a_silent_port_is_asked_again_on_the_next_pass()
    test_a_different_instrument_on_the_same_port_is_asked_again()
    test_only_the_short_baud_list_is_swept()
    test_the_devices_are_asked_in_parallel()
    test_a_probe_that_throws_is_a_device_that_is_missing()
    test_two_tokens_that_name_one_instrument_are_probed_once()
    test_a_query_holds_the_connection_for_its_whole_exchange()
    test_the_lcd_module_is_recognised_from_its_usb_ids()
    test_an_unknown_usb_id_is_still_interviewed()
    test_the_lcd_token_names_the_lcd_device_type()
    test_the_lcd_health_check_touches_the_port_without_writing()
    print('ALL TESTS PASSED')
