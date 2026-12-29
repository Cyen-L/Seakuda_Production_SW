"""Tests for the device manager: what the health check asks, and how many times.

No hardware and no VISA: the port list, the identification probe and the adapters are
stubs, so the cost of a check is counted instead of waited for.

Run with:  python tests/test_manager.py
"""
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import devices as devices_module  # noqa: E402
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


class _ClosableAdapter:
    """A connected instrument that records how many times it was closed."""

    def __init__(self, name, port=None):
        self.name = name
        self.port = port
        self.closed = 0

    def close(self):
        self.closed += 1
        self.port = None


class _QueuedPort:
    """A port with answers already waiting on it, as a late *IDN? reply would be."""

    is_open = True

    def __init__(self, waiting, reply):
        self.waiting = list(waiting)
        self.reply = reply
        self.writes = []
        self.flushes = 0

    def reset_input_buffer(self):
        self.flushes += 1
        self.waiting = []

    def write(self, data):
        self.writes.append(data)
        self.waiting.append(self.reply)

    def read(self, _n=256):
        return self.waiting.pop(0) if self.waiting else ""


def test_a_query_does_not_return_the_answer_nobody_read():
    """A stale *IDN? reply must not come back as the reply to a measurement query."""
    from devices import DeviceAdapter

    adapter = DeviceAdapter("PWA1", "GWInstek", "GPM-8213", "GEZ873356")
    port = _QueuedPort(["GWInstek,GPM-8213,GEZ873356,V1.09"], "1.1900E+02,2.4000E+00,NAN")
    adapter._backend = port

    reply = adapter.query(":NUMeric:NORMal:VALue?")

    assert reply.startswith("1.1900E+02"), reply
    assert port.flushes == 1, port.flushes
    assert port.writes == [":NUMeric:NORMal:VALue?"], port.writes


class _StubVisa:
    """A VISA resource manager that lists resources and opens none of them."""

    def __init__(self, resources):
        self._resources = list(resources)

    def list_resources(self):
        return list(self._resources)

    def open_resource(self, resource, **_kwargs):
        raise OSError(f"{resource} is not an instrument in this test")


def _manager():
    """A DeviceManager that logs nowhere, so a test never writes engineer.log."""
    return DeviceManager(log_fn=lambda *_args: None)


def _patch_connect(devices, fail_ports=()):
    """Record what a connect would do, and register the adapter like a real one."""
    calls = []

    def connect(name, device_type, port, params=None):
        calls.append((name, device_type, port, params))
        if port in fail_ports:
            return False
        devices.adapters[name] = _StubAdapter(name)
        devices.types[name] = device_type
        return True

    devices.connect_device = connect
    return calls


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
    """A different serial number on the same COM port is a different instrument."""
    with _Patched([_PortInfo("COM5", serial_number="A1")],
                  reply="Rigol Technologies,DM3058E,A1") as patched:
        devices = _manager()
        devices.refresh_ports()
        manager.serial.tools.list_ports.comports = lambda: [
            _PortInfo("COM5", serial_number="B2")]
        devices.refresh_ports()

        assert patched.probes == 2, patched.probes


def test_only_the_short_baud_list_is_swept():
    """Probing tries two baud rates only, with a timeout short enough for a health check."""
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
    """A probe that raises counts as missing, with the error text as the detail."""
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


def test_the_lcd_data_channel_is_recognised_from_its_usb_ids():
    """0483:5740 is the LCD's data channel, an STM32 virtual COM port; also silent."""
    port = _PortInfo("COM41", description="USB Serial Device (COM41)",
                     vid=0x0483, pid=0x5740)
    with _Patched([port]) as patched:
        devices = _manager()
        ports = devices.refresh_ports()

        assert devices._type_for_port(ports["COM41"]) == "LCD_DATA"
        assert patched.probes == 0, "LCD_DATA must never be asked *IDN?"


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


class _StubRelayBoard:
    """A Modbus board that records what was asked of it."""

    def __init__(self, port, slaveaddress=1, channels=8, baudrate=9600,
                 read_timeout=0.2):
        self.port = port
        self.slave = slaveaddress
        self.channels = channels
        self.states = {}
        self.writes = []
        self.reads = []
        self.closed = False

    def read_relay(self, channel):
        self.reads.append(channel)
        return self.states.get(channel, False)

    def set_relay(self, channel, state):
        self.writes.append((channel, state))
        self.states[channel] = state

    def open_all(self):
        self.writes.append(('all', True))

    def close_all(self):
        self.writes.append(('all', False))

    def close(self):
        self.closed = True


def test_a_relay_board_on_a_com_port_is_spoken_to_with_modbus():
    """COM14 is the Modbus board; SkdR1 is a HID board's programmed serial."""
    devices = _manager()

    assert isinstance(devices._relay_adapter('RLB', 'COM14', {}),
                      manager.ModbusRelayAdapter)
    assert isinstance(devices._relay_adapter('RLB', 'SkdR1', {}),
                      manager.USBRelay8Adapter)


def test_a_modbus_relay_board_reads_and_writes_its_channels():
    """ModbusRelayAdapter against a stubbed board: probe, set, read, all off, close."""
    original = devices_module.RelayBoard
    devices_module.RelayBoard = _StubRelayBoard
    try:
        adapter = devices_module.ModbusRelayAdapter('RLB', channels=8, slave=1)
        adapter.open('COM14')
        board = adapter._board

        connected, detail = adapter.probe()
        assert connected and 'COM14' in detail, detail
        # open() proves the slave address; probe() then reads one channel.
        assert board.reads == [1, 1], board.reads

        adapter.set_channel(3, True)
        assert board.writes == [(3, True)], board.writes
        assert adapter.read_channel(3) is True
        adapter.set_all(False)
        assert board.writes[-1] == ('all', False), board.writes

        adapter.close()
        assert board.closed and not adapter.is_connected
    finally:
        devices_module.RelayBoard = original


def test_a_binding_written_as_rlb_covers_rlb1():
    """One relay box, two spellings in the step tables: the line is written once."""
    devices = _manager()
    devices.bindings = [{'name': 'RLB', 'type': 'RLB', 'port': 'COM14', 'params': {}}]

    assert devices._binding_for('RLB')['port'] == 'COM14'
    assert devices._binding_for('RLB1')['port'] == 'COM14'
    assert devices._binding_for('PSU1') is None


def test_a_program_devices_file_names_the_port():
    """The program's own rule wins over the station's."""
    devices = _manager()
    devices.declared = {'RLB1': {'type': 'RLB', 'address': 'COM14', 'baud': None}}
    calls = _patch_connect(devices)

    devices._discover_missing(['RLB1'])

    assert calls == [('RLB1', 'RLB', 'COM14', None)], calls


def test_a_token_the_program_does_not_mention_keeps_the_station_rule():
    """With no devices.csv row for RLB1, the config.ini binding is what is connected."""
    devices = _manager()
    devices.bindings = [{'name': 'RLB', 'type': 'RLB', 'port': 'COM9', 'params': {}}]
    devices.declared = {'GSC': {'type': 'GSC', 'address': 'COM16', 'baud': None}}
    calls = _patch_connect(devices)

    devices._discover_missing(['RLB1'])

    assert calls == [('RLB1', 'RLB', 'COM9', {})], calls


def test_a_declared_vid_pid_is_resolved_to_its_port():
    """A devices.csv Address written as vid:pid is matched to the COM port it is on."""
    devices = _manager()
    devices.declared = {'DMM1': {'type': 'DMM', 'address': '1342:5123', 'baud': None}}
    calls = _patch_connect(devices)
    original = manager.serial.tools.list_ports.comports
    manager.serial.tools.list_ports.comports = lambda: [
        _PortInfo('COM7', vid=1342, pid=5123)]
    try:
        devices._discover_missing(['DMM1'])
    finally:
        manager.serial.tools.list_ports.comports = original

    assert calls == [('DMM1', 'DMM', 'COM7', None)], calls


def test_a_declared_vid_pid_with_a_serial_picks_that_board():
    """The 901050 rig's two GPM-8213 share 2184:0052; the serial says which is which."""
    devices = _manager()
    devices.declared = {
        'PWA1': {'type': 'PWA', 'address': '2184:0052@GEZ873356', 'baud': None},
        'PWA2': {'type': 'PWA', 'address': '2184:0052@GEZ873374', 'baud': None},
    }
    calls = _patch_connect(devices)
    original = manager.serial.tools.list_ports.comports
    manager.serial.tools.list_ports.comports = lambda: [
        _PortInfo('COM20', vid=0x2184, pid=0x0052, serial_number='GEZ873374'),
        _PortInfo('COM19', vid=0x2184, pid=0x0052, serial_number='GEZ873356')]
    try:
        devices._discover_missing(['PWA1', 'PWA2'])
    finally:
        manager.serial.tools.list_ports.comports = original

    assert calls == [('PWA1', 'PWA', 'COM19', None),
                     ('PWA2', 'PWA', 'COM20', None)], calls


def test_a_serial_that_is_not_attached_does_not_fall_back_to_its_twin():
    """A re-typed serial leaves the row red; the other meter must not stand in."""
    devices = _manager()
    devices.declared = {'PWA1': {'type': 'PWA', 'address': '2184:0052@GEZ000000',
                                 'baud': None}}
    calls = _patch_connect(devices)
    devices.available_ports = {'COM20': {'port': 'COM20', 'vid': 0x2184, 'pid': 0x0052}}
    devices.refresh_ports = lambda: devices.available_ports
    original = manager.serial.tools.list_ports.comports
    manager.serial.tools.list_ports.comports = lambda: [
        _PortInfo('COM20', vid=0x2184, pid=0x0052, serial_number='GEZ873374')]
    try:
        devices._discover_missing(['PWA1'])
    finally:
        manager.serial.tools.list_ports.comports = original

    assert calls == [], calls


def test_a_pinned_address_that_fails_is_not_replaced_by_discovery():
    """devices.csv said which board it is; another RLB must not stand in for it."""
    devices = _manager()
    devices.declared = {'RLB1': {'type': 'RLB', 'address': 'COM99', 'baud': None}}
    calls = _patch_connect(devices, fail_ports={'COM99'})
    devices.available_ports = {'COM14': {'port': 'COM14', 'vid': 0x1A86, 'pid': 0x55D3}}
    devices.refresh_ports = lambda: devices.available_ports

    devices._discover_missing(['RLB1'])

    assert calls == [('RLB1', 'RLB', 'COM99', None)], calls


def test_a_pinned_binding_that_fails_is_not_replaced_by_discovery():
    """A config.ini pin that cannot connect is reported missing, not swapped for a COM14 found by id."""
    devices = _manager()
    devices.bindings = [{'name': 'RLB', 'type': 'RLB', 'port': 'COM9', 'params': {}}]
    calls = _patch_connect(devices, fail_ports={'COM9'})
    devices.available_ports = {'COM14': {'port': 'COM14', 'vid': 0x1A86, 'pid': 0x55D3}}
    devices.refresh_ports = lambda: devices.available_ports

    devices._discover_missing(['RLB1'])

    assert calls == [('RLB1', 'RLB', 'COM9', {})], calls


def test_describe_reports_where_each_part_came_from():
    """describe(): (type, type source, address, address source) for devices.csv, config.ini and the name."""
    devices = _manager()
    devices.declared = {'RLB1': {'type': 'RLB', 'address': '1A86:55D3', 'baud': None}}
    devices.bindings = [{'name': 'GSC', 'type': 'GSC', 'port': 'COM16', 'params': {}}]

    assert devices.describe('RLB1') == ('RLB', 'devices.csv',
                                        '1A86:55D3', 'devices.csv')
    assert devices.describe('GSC') == ('GSC', 'config.ini', 'COM16', 'config.ini')
    assert devices.describe('PSU1') == ('PSU', 'name', '', 'auto')


def test_the_lcd_token_names_the_lcd_device_type():
    """LCD tokens are a known type and one that is never sent an *IDN?."""
    assert manager.token_type("LCD") == "LCD"
    assert manager.token_type("LCD1") == "LCD"
    assert "LCD" in manager.DEVICE_TYPES
    assert "LCD" in manager.NO_IDENTIFICATION_TYPES


def test_the_lcd_data_token_names_the_data_channel():
    """'LCD_DATA' contains 'lcd'; the generic test must not swallow it."""
    assert manager.token_type("LCD_DATA") == "LCD_DATA"
    assert manager.token_type("LCD_DATA1") == "LCD_DATA"
    assert manager.token_type("LCDDATA") == "LCD_DATA"
    assert "LCD_DATA" in manager.DEVICE_TYPES
    assert "LCD_DATA" in manager.NO_IDENTIFICATION_TYPES


def test_the_general_serial_controller_is_a_known_type():
    """GSC tokens are known, and like the LCD never interviewed."""
    assert manager.token_type("GSC") == "GSC"
    assert manager.token_type("GSC1") == "GSC"
    assert "GSC" in manager.DEVICE_TYPES
    assert "GSC" in manager.NO_IDENTIFICATION_TYPES


def test_the_voltage_controller_is_recognised_by_its_usb_ids():
    """303A:1001 (the ESP32-S3 board) auto-connects as a GSC."""
    assert manager.AUTO_CONNECT_VID_PID[(0x303A, 0x1001)] == ("GSC",)


def test_a_numbered_token_never_runs_on_its_sibling():
    """ELD2 is the second load: it must not be served by ELD1's connection."""
    devices = _manager()
    devices.adapters = {"ELD1": _StubAdapter("ELD1")}
    devices.types = {"ELD1": "ELD"}

    assert devices.resolve_step_device_name("ELD1") == "ELD1"
    assert devices.resolve_step_device_name("ELD2") is None, "ELD2 took ELD1's load"
    assert devices.resolve_step_device_name("ELD3") is None


def test_an_unnumbered_token_still_takes_the_alias():
    """Some step tables write PSU and PSU1 for one supply; that alias has to work."""
    devices = _manager()
    devices.adapters = {"PSU1": _StubAdapter("PSU1")}
    devices.types = {"PSU1": "PSU"}

    assert devices.resolve_step_device_name("PSU") == "PSU1"

    devices.adapters = {"PSU": _StubAdapter("PSU")}
    devices.types = {"PSU": "PSU"}

    assert devices.resolve_step_device_name("PSU1") == "PSU"


def test_the_it8615_is_an_electronic_load():
    """The 901050 rig's first load is an IT8615, the second an IT8701.

    Their *IDN? lines do not agree on the manufacturer: the IT8615 answers
    "ITECH Electronics" and the IT8701 "ITECH Ltd.".
    """
    devices = _manager()

    assert devices._type_for_port({'manufacturer': 'ITECH Electronics',
                                   'model': 'IT8615'}) == "ELD"
    assert devices._type_for_port({'manufacturer': 'ITECH Ltd.',
                                   'model': 'IT8701'}) == "ELD"


def test_a_power_meter_is_never_asked_who_it_is():
    """GPM-8213 releases each answer on the next write, so a *IDN? would land in a
    measurement read; every exchange with it has to be the same NUM query."""
    assert "PWA" in manager.NO_IDENTIFICATION_TYPES

    from devices import DeviceAdapter

    adapter = DeviceAdapter("PWA1", "GWInstek", "GPM-8213", "GEZ873356", identify=False)
    backend = _StubBackend()
    adapter._backend = backend
    adapter.port = "COM19"

    connected, detail = adapter.probe()

    assert connected, detail
    assert backend.writes == [], backend.writes


def test_both_usb_boards_are_recognised_by_their_ids():
    """The ESP32 controller and the CH343 board need no [devices] line."""
    devices = _manager()

    assert devices._type_for_port({'vid': 0x303A, 'pid': 0x1001}) == "GSC"
    assert devices._type_for_port({'vid': 0x1A86, 'pid': 0x55D3}) == "LCD"


def test_shutdown_closes_every_connected_instrument():
    """Closing the application has to release each port exactly once."""
    devices = _manager()
    first = _ClosableAdapter("DMM1", "COM3")
    second = _ClosableAdapter("PSU1", "COM4")
    devices.adapters = {"DMM1": first, "PSU1": second}
    devices.types = {"DMM1": "DMM", "PSU1": "PSU"}

    devices.shutdown()
    devices.shutdown()

    assert first.closed == 1, first.closed
    assert second.closed == 1, second.closed
    assert devices.adapters == {}


def test_a_port_is_not_reopened_once_the_station_is_closing():
    """A health-check pass still running must not take a port back after shutdown."""
    devices = _manager()
    devices.shutdown()

    assert devices.connect_device("DMM1", "DMM", "COM3") is False
    assert devices.adapters == {}
    assert devices.refresh_ports() == {}


def test_a_serial_handle_is_dropped_even_when_close_throws():
    """A port whose device was unplugged can throw out of close(); the handle must go."""
    from devices import SerialBackend

    class _RefusingPort:
        is_open = True

        def close(self):
            raise OSError("the device is gone")

    backend = SerialBackend("COM3")
    backend._conn = _RefusingPort()

    backend.close()

    assert backend._conn is None
    assert backend.is_open is False


def test_a_visa_asrl_alias_is_not_a_device_of_its_own():
    """ASRL23 is COM19 seen through VISA; listing both counts one meter twice."""
    with _Patched([_PortInfo("COM19")],
                  reply="GWInstek,GPM-8213,GEZ873356") as patched:
        manager.pyvisa = object()
        devices = _manager()
        devices._visa_rm = _StubVisa(["ASRL23::INSTR", "ASRL56::INSTR",
                                      "USB0::0x1AB1::0x09C4::DM1::INSTR"])
        ports = devices.refresh_ports()

        assert "ASRL23::INSTR" not in ports, ports
        assert "ASRL56::INSTR" not in ports, ports
        assert "USB0::0x1AB1::0x09C4::DM1::INSTR" in ports, ports
        assert "COM19" in ports, ports


def test_the_power_meter_is_a_pwa_and_a_load_is_an_eld():
    """GPM-8213 is what a program calls PWA; the IT87xx that takes FUNC POW is ELD."""
    devices = _manager()

    assert devices._type_for_port({'manufacturer': 'GWInstek',
                                   'model': 'GPM-8213'}) == "PWA"
    assert devices._type_for_port({'manufacturer': 'ITECH Ltd.',
                                   'model': 'IT8701'}) == "ELD"


def test_a_ch343_port_can_serve_the_lcd_or_the_relay_board():
    """One id, two rigs: the CH343 is the LCD on a Functional rig, the relay on PCBA."""
    devices = _manager()
    devices.available_ports = {'COM40': {'vid': 0x1A86, 'pid': 0x55D3}}

    assert devices._types_from_vid_pid({'vid': 0x1A86, 'pid': 0x55D3}) == ("LCD", "RLB")
    assert devices._find_port_for_type("LCD") == "COM40"
    assert devices._find_port_for_type("RLB") == "COM40"


def test_a_port_serves_only_the_types_its_ids_name():
    """The STM32 data channel is not a relay board, and never becomes one."""
    devices = _manager()
    devices.available_ports = {'COM41': {'vid': 0x0483, 'pid': 0x5740}}

    assert devices._find_port_for_type("LCD_DATA") == "COM41"
    assert devices._find_port_for_type("RLB") is None


# One real 112-byte message captured from the 901050 bench (UPS SW 01_62):
# 118.9 V AC, 46.33 V pack, SOC 96, state 1.4, MB SN 905021031112612000101.
UPS_SAMPLE_MESSAGE = bytes.fromhex(
    "a5 04 19 12 01 00 00 00 3c 0f e6 ff 4a 01 00 00"
    "18 00 88 05 01 00 0e 00 c5 08 00 00 fb 11 4b 01"
    "00 00 ac 0c 62 01 61 01 7a 0c 56 0b 01 00 c6 0b"
    "60 00 00 00 ac 0c f4 0c 84 0e 3b 00 64 00 01 00"
    "b5 06 39 30 35 30 32 31 30 33 31 31 31 32 36 31"
    "32 30 30 30 31 30 31 00 ff ff ff ff ff ff ff ff"
    "ff ff ff ff ff ff ff ff ff ff ff ff ff ff a2 00")


class _UpsStreamPort:
    """A fake UPS port that hands out preset chunks, one per read()."""

    is_open = True

    def __init__(self, chunks):
        self._chunks = list(chunks)
        self.resets = 0

    def reset_input_buffer(self):
        self.resets += 1

    def read(self, _n=256):
        if not self._chunks:
            return b""
        return self._chunks.pop(0)

    def close(self):
        self.is_open = False


def _ups_message_with_soc(soc):
    """The captured message with its SOC word replaced."""
    values = list(struct.unpack(devices_module.UPS_PACKET_FORMAT, UPS_SAMPLE_MESSAGE))
    values[devices_module.UPS_PACKET_FIELDS.index("soc")] = soc
    return struct.pack(devices_module.UPS_PACKET_FORMAT, *values)


def _ups_message_with_version(version):
    """The captured message with its SW version word replaced."""
    values = list(struct.unpack(devices_module.UPS_PACKET_FORMAT, UPS_SAMPLE_MESSAGE))
    values[devices_module.UPS_PACKET_FIELDS.index("sw_version")] = version
    return struct.pack(devices_module.UPS_PACKET_FORMAT, *values)


def test_a_ups_message_decodes_with_the_firmware_scaling():
    """The 56-word layout: volts in centi-volts, temperatures in centi-degrees."""
    from devices import parse_ups_packet

    packet = parse_ups_packet(UPS_SAMPLE_MESSAGE)

    assert packet["ups_ac_v"] == 118.9, packet["ups_ac_v"]
    assert packet["ups_state"] == 1.4, packet["ups_state"]
    assert packet["ups_mb_soc"] == 96, packet["ups_mb_soc"]
    assert packet["ups_mb_v"] == 46.33, packet["ups_mb_v"]
    assert packet["ups_vlv"] == 46.03, packet["ups_vlv"]
    assert packet["ups_mb_vcellmax"] == 3.31, packet["ups_mb_vcellmax"]
    assert packet["ups_temp_cn"] == 33.16, packet["ups_temp_cn"]
    assert packet["ups_sw_version"] == 162, packet["ups_sw_version"]
    assert packet["ups_mb_sn"] == "905021031112612000101", packet["ups_mb_sn"]


class _NoUpsSettle:
    """Run a UPS read without its settle and wait: the timing is not what is tested."""

    def __enter__(self):
        self._settle = devices_module.UPS_SETTLE_SEC
        self._wait = devices_module.UPS_FRESH_WAIT_SEC
        devices_module.UPS_SETTLE_SEC = 0
        devices_module.UPS_FRESH_WAIT_SEC = 0

    def __exit__(self, *_exc):
        devices_module.UPS_SETTLE_SEC = self._settle
        devices_module.UPS_FRESH_WAIT_SEC = self._wait
        return False


def test_a_ups_read_takes_the_frame_out_of_a_misaligned_window():
    """A window that starts mid-message must not be decoded as if it were a frame."""
    from devices import SerialBackend

    message = UPS_SAMPLE_MESSAGE
    misaligned = message[30:] + message
    backend = SerialBackend("COM21")
    backend._conn = _UpsStreamPort([misaligned])

    with _NoUpsSettle():
        assert backend.read_ups_value("ups_mb_soc") == 96


def test_a_ups_read_retries_until_a_frame_arrives():
    """An empty or garbage window costs one attempt, not a wrong measurement."""
    from devices import SerialBackend

    backend = SerialBackend("COM21")
    backend._conn = _UpsStreamPort([b"", b"\xff" * devices_module.UPS_FRAME_WINDOW,
                                    _ups_message_with_soc(42)])

    with _NoUpsSettle():
        assert backend.read_ups_value("ups_mb_soc") == 42


def test_a_ups_read_takes_the_newest_frame_out_of_the_window():
    """Two frames in one window: the value must come from the later one."""
    from devices import SerialBackend

    backend = SerialBackend("COM21")
    backend._conn = _UpsStreamPort([_ups_message_with_soc(96)
                                    + _ups_message_with_soc(42)])

    with _NoUpsSettle():
        assert backend.read_ups_value("ups_mb_soc") == 42


def test_a_ups_read_clears_the_port_twice_before_it_starts_reading():
    """The frame left over from before the step is dropped, not answered with.

    A frame split across two reads is kept: clearing twice happens before the read,
    so it cannot throw away the half frame that is being completed.
    """
    from devices import SerialBackend

    port = _UpsStreamPort([UPS_SAMPLE_MESSAGE[:50], UPS_SAMPLE_MESSAGE[50:]])
    backend = SerialBackend("COM21")
    backend._conn = port

    with _NoUpsSettle():
        assert backend.read_ups_value("ups_mb_soc") == 96
    assert port.resets == 2, port.resets


def test_a_ups_field_name_is_matched_without_regard_to_case():
    """The Command column is hand-typed: UPS_MB_SOC and ups_mb_soc mean the same."""
    from devices import SerialBackend

    def read(name):
        backend = SerialBackend("COM21")
        backend._conn = _UpsStreamPort([UPS_SAMPLE_MESSAGE])
        with _NoUpsSettle():
            return backend.read_ups_value(name)

    assert read("UPS_MB_SOC") == 96
    assert read(" Ups_Mb_Soc ") == 96
    assert read("ups_sw_version") == 162


def test_a_ups_port_that_never_streams_a_frame_is_an_error():
    """Garbage must fail the step loudly, not read out as a plausible voltage."""
    from devices import SerialBackend

    backend = SerialBackend("COM21")
    backend._conn = _UpsStreamPort(
        [b"\xff" * devices_module.UPS_FRAME_WINDOW] * devices_module.UPS_FRAME_ATTEMPTS)

    try:
        with _NoUpsSettle():
            backend.read_ups_value("soc")
    except RuntimeError as exc:
        assert "version word" in str(exc), exc
    else:
        raise AssertionError("a port that never sends a frame must raise")


def test_a_silent_ups_port_says_nothing_arrived():
    """A UPS that is off or not streaming must not read as a wrong firmware."""
    from devices import SerialBackend

    backend = SerialBackend("COM21")
    backend._conn = _UpsStreamPort([b""] * devices_module.UPS_FRAME_ATTEMPTS)

    try:
        with _NoUpsSettle():
            backend.read_ups_value("soc")
    except RuntimeError as exc:
        assert "sent nothing" in str(exc), exc
    else:
        raise AssertionError("a silent port must raise")


def test_a_text_stream_on_the_ups_port_is_reported_as_text():
    """The LCD's FTDI port shares the UPS adapter ids: its text must be named as text."""
    from devices import SerialBackend

    text = (b"3AC_V=230.1 MB_VBAT=46.3 MB_SOC=96 UPS_STATE=1.4\r\n" * 12)
    backend = SerialBackend("COM21")
    backend._conn = _UpsStreamPort([text] + [b""] * (devices_module.UPS_FRAME_ATTEMPTS - 1))

    try:
        with _NoUpsSettle():
            backend.read_ups_value("soc")
    except RuntimeError as exc:
        assert "streaming text" in str(exc), exc
    else:
        raise AssertionError("a text stream must raise")


def test_an_unknown_firmware_version_is_named_in_the_error():
    """A UPS whose version word moved must say which version it is streaming."""
    from devices import SerialBackend

    backend = SerialBackend("COM21")
    backend._conn = _UpsStreamPort(
        [_ups_message_with_version(171) * 3]
        + [b""] * (devices_module.UPS_FRAME_ATTEMPTS - 1))

    try:
        with _NoUpsSettle():
            backend.read_ups_value("soc")
    except RuntimeError as exc:
        message = str(exc)
        assert "version word is 171" in message, message
        assert "expected 160..170" in message, message
    else:
        raise AssertionError("an unknown version word must raise")


def test_a_frame_without_the_sw_01_62_version_word_is_refused():
    """Only the SW 01_62.x layout is read; anything else fails instead of decoding."""
    from devices import parse_ups_packet

    without_version = bytes(UPS_SAMPLE_MESSAGE[:110]) + b"\x00\x00"

    try:
        parse_ups_packet(without_version)
    except ValueError as exc:
        assert "SW version" in str(exc), exc
    else:
        raise AssertionError("a frame without the SW 01_62 version word must be refused")


def test_the_ups_packet_port_is_found_by_its_adapter_chip():
    """The UPS streams its packets through an FTDI port, so an FTDI port serves UPS too."""
    devices = _manager()
    devices.available_ports = {'COM21': {'vid': 0x0403, 'pid': 0x6001}}

    assert devices._types_from_vid_pid({'vid': 0x0403, 'pid': 0x6001}) == ("LCD", "UPS")
    assert devices._find_port_for_type("UPS") == "COM21"
    assert devices._find_port_for_type("LCD") == "COM21"


def test_the_ups_health_check_never_writes_to_its_packet_stream():
    """UPS answers *IDN? with the next binary frame, so the check must send nothing."""
    from devices import DeviceAdapter

    adapter = DeviceAdapter("UPS", "FTDI", "FT232R", "A50285BIA", identify=False)
    backend = _StubBackend()
    adapter._backend = backend
    adapter.port = "COM21"

    connected, detail = adapter.probe()

    assert connected, detail
    assert backend.writes == []


def test_a_devices_line_declares_a_type_the_name_cannot():
    """OTH1 is not a name the station knows; [devices] says what it is."""
    devices = _manager()
    devices.bindings = [{'name': 'OTH1', 'type': 'GSC', 'port': 'COM16', 'params': {}}]

    assert devices.type_of('OTH1') == 'GSC'
    assert devices._missing_instruments(['OTH1']) == [('OTH1', 'GSC')]


def test_a_bound_token_is_connected_on_its_own_port():
    """A config.ini binding connects that token with its own port and parameters."""
    devices = _manager()
    devices.bindings = [{'name': 'OTH1', 'type': 'GSC', 'port': 'COM16',
                         'params': {'baudrate': 9600}}]
    calls = _patch_connect(devices)

    devices._discover_missing(['OTH1'])

    assert calls == [('OTH1', 'GSC', 'COM16', {'baudrate': 9600})], calls


def test_a_serial_controller_is_never_asked_who_it_is():
    """It answers nothing, so *IDN? would only cost a timeout every 5 s."""
    from devices import DeviceAdapter

    adapter = DeviceAdapter('OTH1', 'Espressif', 'ESP32-S3', '', identify=False)
    backend = _StubBackend()
    adapter._backend = backend
    adapter.port = 'COM16'

    connected, detail = adapter.probe()

    assert connected, detail
    assert backend.writes == []


def test_a_serial_controller_is_written_a_line_at_a_time():
    """The voltage controller reads a line, so write('9') must reach it as '9\\n'."""
    devices = _manager()
    sent = []

    class _Conn:
        is_open = True

        def write(self, data):
            sent.append(data)

        def close(self):
            self.is_open = False

    original = devices_module.serial.Serial
    devices_module.serial.Serial = lambda **_kwargs: _Conn()
    try:
        assert devices.connect_device('GSC', 'GSC', 'COM16'), devices.types
        devices.adapters['GSC'].write('9')
    finally:
        devices_module.serial.Serial = original

    assert sent == [b'9\n'], sent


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


class _NotAck(Exception):
    """Stands in for EasyMCP2221's NotAckError: the chip did not answer."""


class _FakeChip:
    """An I2C target whose presence the test script sets."""

    def __init__(self, present):
        self.present = present
        self.registers = {}

    def is_present(self):
        return self.present

    def read_register(self, register, length=1):
        if not self.present:
            raise _NotAck("no ack")
        return (self.registers.get(int(register), b"") + b"\x00" * length)[:length]

    def write_register(self, register, data):
        if not self.present:
            raise _NotAck("no ack")
        self.registers[int(register)] = bytes(data)


class _FakeBridge:
    """An MCP2221 handle: 'silent' is a chip that NACKs, 'gone' is a dead USB handle."""

    def __init__(self, failure=None):
        self.failure = failure
        self.closed = False
        self.chips = []

    def go_dead(self):
        """Windows re-enumerated the device: the handle keeps answering nothing."""
        self.failure = 'gone'

    def I2C_speed(self, _speed):
        if self.failure == 'gone':
            raise OSError("hid device has gone away")

    def I2C_Slave(self, _unit, force=False, reg_bytes=1, reg_byteorder="little"):
        if self.failure == 'gone':
            raise OSError("hid device has gone away")
        chip = _FakeChip(self.failure != 'silent')
        self.chips.append(chip)
        return chip

    def close(self):
        self.closed = True


class _FakeEasyMCP:
    """Stands in for the EasyMCP2221 module, handing out one scripted bridge."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.opens = 0

    def Device(self):
        self.opens += 1
        if isinstance(self.bridge, Exception):
            raise self.bridge
        return self.bridge


class _FakeMCPModule:
    """Swap devices.py's EasyMCP2221 / NotAckError for the test's stand-ins."""

    def __init__(self, bridge):
        self.fake = _FakeEasyMCP(bridge)

    def __enter__(self):
        self._easy = devices_module.EasyMCP2221
        self._notack = devices_module.MCP_NOT_ACK
        devices_module.EasyMCP2221 = self.fake
        devices_module.MCP_NOT_ACK = _NotAck
        return self.fake

    def __exit__(self, *_exc):
        devices_module.EasyMCP2221 = self._easy
        devices_module.MCP_NOT_ACK = self._notack


def test_a_chip_that_does_not_answer_keeps_the_bridge():
    """A BMS that is still unpowered is a red row, not a reason to reopen the bridge."""
    from devices import MCPService

    with _FakeMCPModule(_FakeBridge('silent')) as fake:
        service = MCPService()
        service.enable()
        assert service.check_connection(0x08) is False
        assert service.is_connected(), "the bridge itself still answers"
        assert fake.opens == 1


def test_a_bridge_that_was_re_enumerated_is_reopened():
    """Windows replugged the MCP2221; its old handle must not stay in the way."""
    from devices import MCPService

    logs = []
    with _FakeMCPModule(_FakeBridge()) as fake:
        service = MCPService(log_fn=lambda message, level="INFO": logs.append(message))
        service.enable()
        assert service.connect(force=True) is True
        assert service.check_connection(0x08) is True

        fake.bridge.go_dead()
        assert service.check_connection(0x08) is False
        assert service.is_connected() is False, "the dead handle was dropped"

        # The device is back on the bus; the next pass opens it again.
        fake.bridge = _FakeBridge()
        assert service.check_connection(0x08) is True
        assert fake.opens == 2
    assert any("Bridge lost" in message for message in logs), logs


def test_byte_reads_and_writes_reach_the_register():
    """The DSP serial-number frame is one transaction on one register."""
    from devices import MCPService

    with _FakeMCPModule(_FakeBridge()) as _fake:
        service = MCPService()
        service.enable()

        assert service.write_bytes(0x0B, 0xB1, b"\x00\x03ABC") is True
        assert service.read_bytes(0x0B, 0xB1, 5) == b"\x00\x03ABC"


def test_a_refused_byte_read_does_not_drop_the_bridge():
    """A DSP that NACKs while it writes its flash must not cost the MCP2221 handle."""
    from devices import MCPService

    with _FakeMCPModule(_FakeBridge('silent')) as fake:
        service = MCPService()
        service.enable()

        assert service.read_bytes(0x0B, 0xB3, 2) is None
        assert service.write_bytes(0x0B, 0xB1, b"\x00\x03ABC") is False
        assert service.is_connected()
        assert fake.opens == 1


if __name__ == '__main__':
    test_an_identified_port_is_not_asked_again()
    test_a_silent_port_is_asked_again_on_the_next_pass()
    test_a_different_instrument_on_the_same_port_is_asked_again()
    test_only_the_short_baud_list_is_swept()
    test_the_devices_are_asked_in_parallel()
    test_a_probe_that_throws_is_a_device_that_is_missing()
    test_two_tokens_that_name_one_instrument_are_probed_once()
    test_a_query_holds_the_connection_for_its_whole_exchange()
    test_a_relay_board_on_a_com_port_is_spoken_to_with_modbus()
    test_a_modbus_relay_board_reads_and_writes_its_channels()
    test_a_binding_written_as_rlb_covers_rlb1()
    test_a_program_devices_file_names_the_port()
    test_a_token_the_program_does_not_mention_keeps_the_station_rule()
    test_a_declared_vid_pid_is_resolved_to_its_port()
    test_a_declared_vid_pid_with_a_serial_picks_that_board()
    test_a_serial_that_is_not_attached_does_not_fall_back_to_its_twin()
    test_a_pinned_address_that_fails_is_not_replaced_by_discovery()
    test_a_pinned_binding_that_fails_is_not_replaced_by_discovery()
    test_describe_reports_where_each_part_came_from()
    test_the_lcd_module_is_recognised_from_its_usb_ids()
    test_the_lcd_data_channel_is_recognised_from_its_usb_ids()
    test_an_unknown_usb_id_is_still_interviewed()
    test_the_lcd_token_names_the_lcd_device_type()
    test_the_lcd_data_token_names_the_data_channel()
    test_the_general_serial_controller_is_a_known_type()
    test_the_voltage_controller_is_recognised_by_its_usb_ids()
    test_a_numbered_token_never_runs_on_its_sibling()
    test_an_unnumbered_token_still_takes_the_alias()
    test_the_it8615_is_an_electronic_load()
    test_a_power_meter_is_never_asked_who_it_is()
    test_both_usb_boards_are_recognised_by_their_ids()
    test_a_query_does_not_return_the_answer_nobody_read()
    test_shutdown_closes_every_connected_instrument()
    test_a_port_is_not_reopened_once_the_station_is_closing()
    test_a_serial_handle_is_dropped_even_when_close_throws()
    test_a_visa_asrl_alias_is_not_a_device_of_its_own()
    test_the_power_meter_is_a_pwa_and_a_load_is_an_eld()
    test_a_ch343_port_can_serve_the_lcd_or_the_relay_board()
    test_the_ups_packet_port_is_found_by_its_adapter_chip()
    test_a_ups_message_decodes_with_the_firmware_scaling()
    test_a_ups_read_takes_the_frame_out_of_a_misaligned_window()
    test_a_ups_read_retries_until_a_frame_arrives()
    test_a_ups_read_takes_the_newest_frame_out_of_the_window()
    test_a_ups_read_clears_the_port_twice_before_it_starts_reading()
    test_a_ups_field_name_is_matched_without_regard_to_case()
    test_a_ups_port_that_never_streams_a_frame_is_an_error()
    test_a_frame_without_the_sw_01_62_version_word_is_refused()
    test_the_ups_health_check_never_writes_to_its_packet_stream()
    test_a_port_serves_only_the_types_its_ids_name()
    test_a_devices_line_declares_a_type_the_name_cannot()
    test_a_bound_token_is_connected_on_its_own_port()
    test_a_serial_controller_is_never_asked_who_it_is()
    test_a_serial_controller_is_written_a_line_at_a_time()
    test_the_lcd_health_check_touches_the_port_without_writing()
    test_a_chip_that_does_not_answer_keeps_the_bridge()
    test_a_bridge_that_was_re_enumerated_is_reopened()
    test_byte_reads_and_writes_reach_the_register()
    test_a_refused_byte_read_does_not_drop_the_bridge()
    print('ALL TESTS PASSED')
