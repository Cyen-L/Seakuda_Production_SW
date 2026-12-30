"""Regression tests for the BTS test runner, adapters, services and UI helpers.

The tests avoid real hardware by replacing device managers, MCP adapters and
serial backends with small in-memory fakes.
"""

from datetime import datetime
from pathlib import Path
import csv
import queue
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import call, patch

from app.application import Application
from app.events import EventBus
from app.services.config_service import ConfigService
from app.services.device_manager import DeviceManager
from app.services.device_types import ARDUINO_VID
from app.services.history_service import HistoryService
from app.services.mcp_service import MCPService
from app.services.test_runner import TestRunnerService
from app.state import AppState
from domain.step_result import StepResult
from domain.step_selection import parse_step_selection, select_steps
from domain.test_run import TestRun
from domain.test_step import TestStep
from infrastructure.device_adapter import DeviceAdapter
from infrastructure.serial_adapter import SerialBackend, parse_ups_packet
from infrastructure.usb_relay8 import USBRelay8Adapter, list_usb_relay_devices, normalize_usb_relay_serial
from ui.panels.status import StatusPanel


def make_step(
    step_number: int,
    *,
    enabled: bool = True,
    device: str = "",
    action: str = "SLEEP",
    command: str = "0",
    required_pass_steps: list[int] | None = None,
) -> TestStep:
    """Build a minimal TestStep with sensible defaults for tests."""
    return TestStep(
        step_number=step_number,
        enabled=enabled,
        device=device,
        action=action,
        command=command,
        response_format=[],
        required_pass_steps=required_pass_steps or [],
        on_fail="STOP",
        pass_criteria=[],
        delay_sec=0,
        on_display=True,
        test_item="",
        test_description="",
    )


class NoAdapterDeviceManager:
    """Device manager stub whose get_adapter always returns None."""
    def get_adapter(self, _):
        """Return None for every device name."""
        return None


class RecordingHistory:
    """History service stub that records saved run IDs."""
    def __init__(self):
        """Start with an empty list of saved run IDs."""
        self.saved_run_ids = []

    def save(self, test_run):
        """Record the run ID instead of writing files."""
        self.saved_run_ids.append(test_run.run_id)


class TestRunnerRegressionTests(unittest.TestCase):
    """Run-level behaviour of TestRunnerService: dependency skips, failures and aborts."""
    def setUp(self):
        """Build a runner wired to a null device manager and the recording history stub."""
        self.state = AppState()
        self.history = RecordingHistory()
        self.runner = TestRunnerService(
            self.state,
            EventBus(),
            NoAdapterDeviceManager(),
            self.history,
        )

    def run_synchronously(self, test_run: TestRun):
        """Run the worker body on the current thread with a RUNNING metadata status."""
        self.state.start_run(test_run)
        test_run.metadata["RunStatus"] = "RUNNING"
        self.runner._run_test(test_run)

    def test_dependency_failure_marks_the_run_failed(self):
        """A step whose required step did not PASS fails and marks the run FAIL."""
        test_run = TestRun(
            "dependency",
            {},
            datetime.now(),
            [
                make_step(1, enabled=False),
                make_step(2, required_pass_steps=[1]),
            ],
        )

        self.run_synchronously(test_run)

        self.assertEqual("FAIL", test_run.metadata["RunStatus"])
        self.assertFalse(test_run.overall_result)
        self.assertEqual("FAIL", test_run.results[0].result)
        self.assertEqual(["dependency"], self.history.saved_run_ids)

    def test_setup_failure_is_recorded_and_persisted(self):
        """An MCP preload failure fails the run, saves history and clears the active flag."""
        test_run = TestRun(
            "mcp-unavailable",
            {},
            datetime.now(),
            [
                make_step(
                    1,
                    device="MCP:0x08",
                    action="MCP_READ",
                    command="0,1,little",
                )
            ],
        )

        self.run_synchronously(test_run)

        self.assertEqual("FAIL", test_run.metadata["RunStatus"])
        self.assertFalse(test_run.overall_result)
        self.assertEqual(["mcp-unavailable"], self.history.saved_run_ids)
        self.assertFalse(self.state.is_run_active())

    def test_stop_requested_during_final_step_marks_the_run_aborted(self):
        """An abort requested during the last step still ends the run as ABORTED."""
        test_run = TestRun("abort-final-step", {}, datetime.now(), [make_step(1)])
        self.runner._execute_step = lambda step, _: (
            self.state.request_run_abort()
            or StepResult(
                step_number=step.step_number,
                device=step.device,
                action=step.action,
                command=step.command,
                result="PASS",
            )
        )

        self.run_synchronously(test_run)

        self.assertEqual("ABORTED", test_run.metadata["RunStatus"])
        self.assertFalse(test_run.overall_result)


class ReadUpsRunnerTests(unittest.TestCase):
    """READ_UPS / WAIT_UPS step handling against a stub UPS adapter."""
    class DeviceManager:
        """Device manager stub resolving only the UPS device."""
        def __init__(self, adapter):
            """Store the wrapped adapter."""
            self.adapter = adapter

        def resolve_step_device_name(self, device_name):
            """Return the given device name unchanged."""
            return device_name

        def get_adapter(self, device_name):
            """Return the adapter only for 'UPS'."""
            return self.adapter if device_name == "UPS" else None

    class Adapter:
        """UPS adapter stub returning a fixed value and recording calls."""
        def __init__(self, value):
            """Store the fixed return value."""
            self.value = value
            self.calls = []

        def read_ups_value(self, field_name, should_abort):
            """Record the call and return the fixed value."""
            self.calls.append((field_name, should_abort))
            return self.value

    def make_runner(self, adapter):
        """Build an AppState and runner wired to the adapter stub."""
        state = AppState()
        return state, TestRunnerService(
            state,
            EventBus(),
            self.DeviceManager(adapter),
            RecordingHistory(),
        )

    def test_read_ups_selects_the_command_field_and_evaluates_it(self):
        """READ_UPS reads the field named in Command and evaluates PassCriteria."""
        adapter = self.Adapter(85)
        state, runner = self.make_runner(adapter)
        step = make_step(1, device="UPS", action="READ_UPS", command="soc")
        step.pass_criteria = ["==85"]

        result = runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("85", result.response)
        self.assertEqual(["soc"], [field_name for field_name, _ in adapter.calls])
        self.assertFalse(adapter.calls[0][1]())
        self.assertFalse(state.should_abort_run())

    def test_read_ups_rejects_a_non_ups_device(self):
        """READ_UPS is rejected unless Device resolves to UPS."""
        adapter = self.Adapter(85)
        _, runner = self.make_runner(adapter)
        step = make_step(1, device="OTH", action="READ_UPS", command="soc")

        result = runner._execute_step(step, {})

        self.assertEqual("FAIL", result.result)
        self.assertEqual("READ_UPS is only available for Device='UPS'", result.info)
        self.assertEqual([], adapter.calls)

    def test_read_ups_returns_not_applicable_when_aborted(self):
        """An aborted READ_UPS returns N/A instead of failing."""
        adapter = self.Adapter(None)
        state, runner = self.make_runner(adapter)
        state.request_run_abort()
        step = make_step(1, device="UPS", action="READ_UPS", command="soc")

        result = runner._execute_step(step, {})

        self.assertEqual("N/A", result.result)
        self.assertEqual("READ_UPS aborted", result.info)

    def test_wait_ups_polls_until_pass_criteria_matches(self):
        """WAIT_UPS polls until PassCriteria matches and publishes START/UPDATE/CLOSE."""
        class SequenceAdapter(self.Adapter):
            """UPS adapter returning queued values, one per poll."""
            def __init__(self):
                """Queue two values."""
                super().__init__(None)
                self.values = [80, 85]

            def read_ups_value(self, field_name, should_abort):
                """Record the call and pop the next queued value."""
                self.calls.append((field_name, should_abort))
                return self.values.pop(0)

        adapter = SequenceAdapter()
        _, runner = self.make_runner(adapter)
        wait_statuses = []
        runner.event_bus.subscribe(EventBus.WAIT_STATUS, lambda *args: wait_statuses.append(args))
        step = make_step(1, device="UPS", action="WAIT_UPS", command="soc,0")
        step.pass_criteria = ["==85"]

        with patch("app.services.test_runner.time.sleep"):
            result = runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("85", result.response)
        self.assertEqual(["soc", "soc"], [field_name for field_name, _ in adapter.calls])
        self.assertEqual(
            ["START", "UPDATE", "UPDATE", "CLOSE"],
            [status[0] for status in wait_statuses],
        )
        self.assertEqual("==85", wait_statuses[1][2])
        self.assertEqual("80", wait_statuses[1][3])
        self.assertEqual("85", wait_statuses[2][3])

    def test_wait_timeout_zero_is_parsed_as_no_deadline(self):
        """A timeout of 0 means no deadline."""
        _, runner = self.make_runner(self.Adapter(85))

        command, timeout_sec = runner._parse_wait_command("soc,0")

        self.assertEqual("soc", command)
        self.assertEqual(0.0, timeout_sec)


class CalculateMeasurementReferenceTests(unittest.TestCase):
    """CALCULATE [step:index] measurement reference resolution."""
    def setUp(self):
        """Fabricate a completed run containing two multi-measurement steps."""
        self.state = AppState()
        self.runner = TestRunnerService(
            self.state,
            EventBus(),
            NoAdapterDeviceManager(),
            RecordingHistory(),
        )
        self.test_run = TestRun("calculate-index", {}, datetime.now(), [])
        self.state.start_run(self.test_run)
        self.test_run.results.extend([
            StepResult(
                step_number=63,
                device="PWA1",
                action="QUERY",
                command="MEAS?",
                metadata={"all_measurements": [
                    {"item": "Voltage", "unit": "V", "value": 10.0},
                    {"item": "Current", "unit": "A", "value": 2.0},
                    {"item": "Frequency", "unit": "Hz", "value": 50.0},
                ]},
            ),
            StepResult(
                step_number=64,
                device="PWA2",
                action="QUERY",
                command="MEAS?",
                metadata={"all_measurements": [
                    {"item": "Voltage", "unit": "V", "value": 20.0},
                    {"item": "Current", "unit": "A", "value": 4.0},
                    {"item": "Frequency", "unit": "Hz", "value": 50.0},
                ]},
            ),
        ])

    def test_calculate_reference_selects_one_based_measurement_index(self):
        """The optional index in [step:index] selects a 1-based measurement."""
        step = make_step(65, action="CALCULATE", command="=[64:1]/[63:1]")

        result = self.runner._execute_step(step, {})

        self.assertEqual("2.0", result.response)
        self.assertEqual(20.0, result.metadata["source_measurements"][0]["value"])
        self.assertEqual("Voltage", result.metadata["source_measurements"][0]["item"])

    def test_calculate_reference_rejects_out_of_range_measurement_index(self):
        """An out-of-range measurement index fails the CALCULATE step."""
        step = make_step(65, action="CALCULATE", command="=[64:4]")

        result = self.runner._execute_step(step, {})

        self.assertEqual("FAIL", result.result)
        self.assertIn("measurement index 4 is out of range", result.info)


class FakeSlave:
    """MCP I2C slave stub returning fixed bytes and recording calls."""
    def __init__(self):
        """Start with no recorded calls."""
        self.calls = []

    def read_register(self, register, length):
        """Return fixed bytes and record the read."""
        self.calls.append(("read", register, length))
        return b"\xff\x80"

    def write_register(self, register, data):
        """Record the write."""
        self.calls.append(("write", register, data))

    def close(self):
        """Nothing to release."""
        pass


class FakeMcp:
    """MCP2221 device stub that records slave factory calls."""
    def __init__(self):
        """Create the slave stub and call log."""
        self.factory_calls = []
        self.slave = FakeSlave()

    def I2C_Slave(self, unit, force=False, reg_bytes=1, reg_byteorder="big"):
        """Record the factory call and return the single slave stub."""
        self.factory_calls.append((unit, reg_bytes, reg_byteorder))
        return self.slave


class MCPServiceRegressionTests(unittest.TestCase):
    """MCPService register format and data-width behaviour."""
    def test_register_format_and_unsigned_data_are_preserved(self):
        """Register width/byte order reach the factory and reads are unsigned."""
        fake_mcp = FakeMcp()
        service = MCPService(None, EventBus())
        service._enabled = True
        service.mcp = fake_mcp

        value = service.read_register(0x08, 0x1234, 2, reg_bytes=2, byte_order="little")

        self.assertEqual(0x80FF, value)
        self.assertTrue(
            service.write_register(0x08, 0x1234, 0x7F, reg_bytes=2, byte_order="little")
        )
        self.assertEqual([(0x08, 2, "little")], fake_mcp.factory_calls)
        self.assertEqual(
            [("read", 0x1234, 2), ("write", 0x1234, 0x7F)],
            fake_mcp.slave.calls,
        )
        self.assertFalse(
            service.write_register(0x08, 0x1234, 0x100, reg_bytes=2, byte_order="little")
        )


class MCPServiceLifecycleTests(unittest.TestCase):
    """MCPService enable/disable/probe lifecycle."""
    def test_disabled_service_rejects_register_access(self):
        """A disabled MCP service refuses reads and writes without touching I2C."""
        class FailingMcp:
            """Wrapper that fails loudly if any I2C call is made."""
            def I2C_Slave(self, *_args, **_kwargs):
                """Fail the test if a disabled service touches I2C."""
                raise AssertionError("Disabled MCP must not access I2C")

        service = MCPService(None, EventBus())
        service.mcp = FailingMcp()

        self.assertIsNone(service.read_register(0x08, 0x40, 1))
        self.assertFalse(service.write_register(0x08, 0x40, 1))

    def test_enable_probes_targets_and_disable_closes_connection(self):
        """enable() probes the known targets; disable() closes the chip and resets status."""
        probe_completed = threading.Event()

        class ProbeMcp:
            """MCP2221 stub reporting 0x55 present and 0x08 missing."""
            def __init__(self):
                """Start with nothing closed or probed."""
                self.closed = False
                self.probed_addresses = []

            def I2C_speed(self, _speed):
                """Accept the speed setting."""
                pass

            def I2C_read(self, address, size=1):
                """Answer 0x55 and raise for 0x08, signalling probe completion."""
                self.probed_addresses.append((address, size))
                if address == 0x08:
                    probe_completed.set()
                    raise RuntimeError("target unavailable")
                return b"\x01"

            def close(self):
                """Record that the handle was closed."""
                self.closed = True

        fake_mcp = ProbeMcp()
        service = MCPService(None, EventBus())

        with patch("app.services.mcp_service.EasyMCP2221.Device", return_value=fake_mcp):
            self.assertTrue(service.enable(interval_sec=0.01))
            self.assertTrue(probe_completed.wait(timeout=1.0))

        self.assertEqual("Connected", service.get_status())
        self.assertEqual({0x55: True, 0x08: False}, service.get_target_presence())
        self.assertEqual([(0x55, 1), (0x08, 1)], fake_mcp.probed_addresses[:2])

        service.disable()

        self.assertFalse(service.is_enabled())
        self.assertEqual("Disconnected", service.get_status())
        self.assertTrue(fake_mcp.closed)

    def test_connection_check_resets_an_unresponsive_mcp(self):
        """_verify_connection() drops and closes an unresponsive MCP2221 handle."""
        class UnresponsiveMcp:
            """MCP2221 stub whose I2C_speed always raises (chip unplugged)."""
            def __init__(self):
                """Start with the closed flag unset."""
                self.closed = False

            def I2C_speed(self, _speed):
                """Raise as an unplugged/disconnected MCP2221 would."""
                raise RuntimeError("MCP2221 disconnected")

            def close(self):
                """Record that the handle was closed."""
                self.closed = True

        fake_mcp = UnresponsiveMcp()
        service = MCPService(AppState(), EventBus())
        service._enabled = True
        service.mcp = fake_mcp

        self.assertFalse(service._verify_connection())
        self.assertIsNone(service.mcp)
        self.assertTrue(fake_mcp.closed)


class DeviceManagerSerialProbeTests(unittest.TestCase):
    """DeviceManager._get_port_info serial *IDN? probing."""
    def test_serial_probe_accepts_idn_response_without_line_ending(self):
        """A *IDN? reply without a trailing newline is still parsed as the device identity."""
        class SerialWithoutLineEnding:
            """serial.Serial stand-in answering *IDN? without a trailing newline."""
            instances = []

            def __init__(self, **_):
                """Queue the IDN reply and a log of written bytes."""
                self.response = bytearray(b"Acme,Model-1,SN123")
                self.writes = []
                self.__class__.instances.append(self)

            def __enter__(self):
                """Support use as a context manager."""
                return self

            def __exit__(self, *_):
                """Leave the context without suppressing exceptions."""
                return False

            def reset_input_buffer(self):
                """No-op input flush."""
                pass

            def reset_output_buffer(self):
                """No-op output flush."""
                pass

            def write(self, data):
                """Record the command written."""
                self.writes.append(data)

            @property
            def in_waiting(self):
                """Report the remaining queued reply bytes."""
                return len(self.response)

            def read(self, size):
                """Drain up to size bytes from the queued reply."""
                data = bytes(self.response[:size])
                del self.response[:size]
                return data

        manager = DeviceManager.__new__(DeviceManager)
        manager.devices = []

        with patch("app.services.device_manager.serial.Serial", SerialWithoutLineEnding):
            info = manager._get_port_info("COM7")

        self.assertEqual("Acme", info["manufacturer"])
        self.assertEqual("Model-1", info["model"])
        self.assertEqual("SN123", info["serial_number"])
        self.assertEqual(9600, info["baud"])
        self.assertEqual([b"*IDN?\n"], SerialWithoutLineEnding.instances[0].writes)


class FakeSerialBackend:
    """SerialBackend stub that only records open/close."""
    def __init__(self, port, **_):
        """Record the port and start closed."""
        self.port = port
        self.opened = False
        self.closed = False

    def open(self):
        """Mark the backend open."""
        self.opened = True

    def close(self):
        """Mark the backend closed."""
        self.closed = True


class DeviceAdapterRegressionTests(unittest.TestCase):
    """DeviceAdapter open/reopen behaviour."""
    def test_reopen_closes_the_previous_backend_without_deadlocking(self):
        """Opening a new port closes the old backend without deadlocking the lock."""
        with patch("infrastructure.device_adapter.SerialBackend", FakeSerialBackend):
            adapter = DeviceAdapter("DMM1", "", "", "", 9600, 1, lambda _: None)
            old_backend = FakeSerialBackend("COM1")
            old_backend.open()
            adapter._backend = old_backend
            adapter.port = "COM1"
            adapter._query_device_info = lambda: None

            adapter.open("COM2")

        self.assertTrue(old_backend.closed)
        self.assertEqual("COM2", adapter.port)
        self.assertTrue(adapter._backend.opened)

    def test_open_forwards_configured_serial_settings(self):
        """open() passes the configured baudrate and timeout to the serial backend."""
        class RecordingSerialBackend:
            """Serial backend stub recording constructor arguments."""
            calls = []

            def __init__(self, port, **kwargs):
                """Record the port and keyword settings."""
                self.__class__.calls.append((port, kwargs))

            def open(self):
                """Nothing to open."""
                pass

            def close(self):
                """Nothing to close."""
                pass

        with patch("infrastructure.device_adapter.SerialBackend", RecordingSerialBackend):
            adapter = DeviceAdapter("PSU1", "", "", "", 115200, 1.5, lambda _: None)
            adapter._query_device_info = lambda: None

            adapter.open("COM7")

        self.assertEqual([("COM7", {"baud": 115200, "timeout": 1.5})], RecordingSerialBackend.calls)


class SerialBackendUpsReadTests(unittest.TestCase):
    """SerialBackend UPS packet parsing and polling."""
    def test_parse_ups_packet_applies_all_requested_conversions(self):
        """parse_ups_packet scales every raw field to its engineering unit."""
        values = (
            1234, 503, 1, 2, 3, -87, 4, 5, 456, 789, 6, 12, 100, -31,
            125, 234, 35, 30, 42, 39, 4123, 4012, 3023, 2987, 85, 7, 8,
            9, 10, 11, 12,
        )

        packet = parse_ups_packet(struct.pack("<31h", *values))

        self.assertEqual(12, packet["UPS_ST_raw"])
        self.assertEqual({
            "ups_state": 1.2,
            "ups_ac_v": 123.4,
            "ups_ac_p": 45.6,
            "ups_mb_soc": 85,
            "ups_mb_v": 50.3,
            "ups_mb_i": -8.7,
            "ups_bb_v": 78.9,
            "ups_bb_i": -3.1,
            "ups_vlv": 12.5,
            "ups_vhv": 32.2,
            "ups_temp_tf": 23.4,
            "ups_mb_tcell": 35,
            "ups_mb_tint": 42,
            "ups_mb_vcellmax": 412.3,
            "ups_mb_vcellmin": 302.3,
            "ups_bb_tcell": 30,
            "ups_bb_tint": 39,
            "ups_bb_vcellmax": 401.2,
            "ups_bb_vcellmin": 298.7,
        }, {field_name: packet[field_name] for field_name in (
            "ups_state", "ups_ac_v", "ups_ac_p", "ups_mb_soc", "ups_mb_v",
            "ups_mb_i", "ups_bb_v", "ups_bb_i", "ups_vlv", "ups_vhv",
            "ups_temp_tf", "ups_mb_tcell", "ups_mb_tint", "ups_mb_vcellmax",
            "ups_mb_vcellmin", "ups_bb_tcell", "ups_bb_tint", "ups_bb_vcellmax",
            "ups_bb_vcellmin",
        )})

    def test_read_ups_value_retries_short_packet_and_selects_requested_field(self):
        """Short reads are discarded and the requested field is returned from a full packet."""
        class RecordingConnection:
            """Serial connection stub returning queued raw reads."""
            def __init__(self):
                """Queue a short packet first, then a full packet."""
                self.reset_count = 0
                self.read_sizes = []
                self.responses = [b"\x00" * 61, struct.pack("<31h", *range(31))]

            def reset_input_buffer(self):
                """Count input flushes."""
                self.reset_count += 1

            def read(self, size):
                """Record the requested size and pop the next queued reply."""
                self.read_sizes.append(size)
                return self.responses.pop(0)

        backend = SerialBackend("COM7")
        backend._conn = RecordingConnection()

        self.assertEqual(24, backend.read_ups_value("soc"))
        backend._conn.responses.append(struct.pack("<31h", *range(31)))

        self.assertEqual(1.1, backend.read_ups_value("ups_state"))
        self.assertEqual(3, backend._conn.reset_count)
        self.assertEqual([62, 62, 62], backend._conn.read_sizes)

    def test_read_ups_value_stops_without_io_after_abort(self):
        """An abort stops polling before any serial I/O."""
        class NoIoConnection:
            """Connection that fails if any I/O is attempted (abort path)."""
            def reset_input_buffer(self):
                """Fail the test if I/O happens after abort."""
                raise AssertionError("READ_UPS must not read after abort")

        backend = SerialBackend("COM7")
        backend._conn = NoIoConnection()

        self.assertIsNone(backend.read_ups_value("soc", should_abort=lambda: True))


class StatusHarness:
    """Stand-in StatusPanel instance that records its refresh calls."""
    def __init__(self):
        """Build a minimal app namespace and call log."""
        self.app = type("App", (), {"app_state": AppState()})()
        self.calls = []

    def _is_adapter_connected(self):
        """Record that the connection check was requested."""
        self.calls.append("connected")
        return True

    def _set_panel_enabled(self, enabled):
        """Record the panel enabled state."""
        self.calls.append(("enabled", enabled))

    def _refresh_bq_sections(self):
        """Record a BQ refresh."""
        self.calls.append("bq")

    def _refresh_fg_sections(self):
        """Record an FG refresh."""
        self.calls.append("fg")


class StatusPanelRegressionTests(unittest.TestCase):
    """StatusPanel refresh gating while a run is active."""
    def test_refresh_skips_hardware_io_while_a_test_is_active(self):
        """Status polling does no hardware I/O while a test run is active."""
        status = StatusHarness()
        status.app.app_state.start_run()

        StatusPanel.refresh_now(status)

        self.assertEqual([], status.calls)


class ConfigServiceRegressionTests(unittest.TestCase):
    """ConfigService CSV parsing and validation."""
    def test_wait_ups_is_a_supported_action(self):
        """WAIT_UPS is accepted as a valid Action in a test-step CSV."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            steps_dir = root / "config" / "test_steps"
            (root / "config" / "limits").mkdir(parents=True)
            steps_dir.mkdir(parents=True)
            (steps_dir / "wait-ups.csv").write_text(
                "Step,Enabled,Device,Action,Command,ResponseFormat,RequiredPassedStep,OnFail,PassCriteria,DelaySec,OnDisplay,TestItem,TestDescription\n"
                "1,1,UPS,WAIT_UPS,\"soc,5\",,,,==85,0,1,,\n",
                encoding="utf-8",
            )
            service = ConfigService(AppState(), EventBus(), str(root))

            preview = service.preview_config("wait-ups")

        self.assertEqual("WAIT_UPS", preview["steps"][0].action)

    def test_enabled_unknown_action_is_rejected_before_execution(self):
        """An unknown Action on an enabled step is rejected when parsing."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            steps_dir = root / "config" / "test_steps"
            (root / "config" / "limits").mkdir(parents=True)
            steps_dir.mkdir(parents=True)
            (steps_dir / "bad.csv").write_text(
                "Step,Enabled,Device,Action,Command,ResponseFormat,RequiredPassedStep,OnFail,PassCriteria,DelaySec,OnDisplay,TestItem,TestDescription\n"
                "1,1,,NOT_AN_ACTION,,,,RUN,,0,1,,\n",
                encoding="utf-8",
            )
            service = ConfigService(AppState(), EventBus(), str(root))

            with self.assertRaisesRegex(ValueError, "Unsupported Action"):
                service.preview_config("bad")


class HistoryServiceRegressionTests(unittest.TestCase):
    """HistoryService detail CSV and legacy history alignment."""
    def test_detail_report_preserves_measurement_units(self):
        """The detail CSV keeps the MeasurementUnits column."""
        with tempfile.TemporaryDirectory() as temp_dir:
            step_result = StepResult(
                step_number=1,
                device="DMM1",
                action="QUERY",
                command="MEAS?",
                result="PASS",
                measurement_items=["Voltage"],
                measurement_values=[1.25],
                measurement_units=["V"],
            )
            test_run = TestRun(
                "units",
                {"RunStatus": "PASS"},
                datetime.now(),
                [],
                [step_result],
            )
            service = HistoryService(AppState(), EventBus(), temp_dir)

            service.save(test_run)

            details_files = [p for p in Path(temp_dir).glob("*.csv") if p.name != "history.csv"]
            self.assertEqual(1, len(details_files))
            self.assertIn("MeasurementUnits", details_files[0].read_text(encoding="utf-8").splitlines()[0])

    def test_legacy_barcode_history_header_keeps_new_rows_aligned(self):
        """A legacy Barcode first column is padded so new summary rows stay aligned."""
        with tempfile.TemporaryDirectory() as temp_dir:
            history_path = Path(temp_dir, "history.csv")
            history_path.write_text(
                "Barcode,ProductID,ProductSerial,WorkOrder,EmployeeID,StartingTimestamp,Result,File\n",
                encoding="utf-8",
            )
            test_run = TestRun("legacy", {"RunStatus": "PASS", "ProductID": "P1"}, datetime.now(), [])

            HistoryService(AppState(), EventBus(), temp_dir).save(test_run)

            row = history_path.read_text(encoding="utf-8").splitlines()[1].split(",")
            self.assertEqual("", row[0])
            self.assertEqual("P1", row[1])


class HistorySummaryResultTests(unittest.TestCase):
    """history.csv Result names the first failing step when the run fails."""

    @staticmethod
    def _step_result(step_number: int, result: str, info: str = "") -> StepResult:
        """Build a StepResult with the given step number, result and info."""
        return StepResult(
            step_number=step_number,
            device="DMM1",
            action="QUERY",
            command="MEAS?",
            result=result,
            info=info,
        )

    def _saved_result(self, test_run: TestRun) -> str:
        """Save the run to a temp dir and return history.csv's Result cell."""
        with tempfile.TemporaryDirectory() as temp_dir:
            HistoryService(AppState(), EventBus(), temp_dir).save(test_run)
            with open(Path(temp_dir, "history.csv"), newline="", encoding="utf-8") as history_file:
                return list(csv.DictReader(history_file))[0]["Result"]

    def test_a_failing_run_reports_the_first_failing_step_and_reason(self):
        """A FAIL run names the first failing step and its reason."""
        test_run = TestRun(
            "fail",
            {"RunStatus": "FAIL", "ProductID": "P1"},
            datetime.now(),
            [],
            [
                self._step_result(1, "PASS"),
                self._step_result(2, "FAIL", "Voltage=3.6 (limit 3.0-3.3) FAIL"),
                self._step_result(3, "FAIL", "Current=2.0 (limit 0-1) FAIL"),
            ],
        )

        self.assertEqual("FAIL (2, Voltage=3.6 (limit 3.0-3.3) FAIL)", self._saved_result(test_run))

    def test_a_passing_run_keeps_the_plain_status(self):
        """A PASS run keeps the plain PASS status."""
        test_run = TestRun(
            "pass",
            {"RunStatus": "PASS", "ProductID": "P1"},
            datetime.now(),
            [],
            [self._step_result(1, "PASS")],
        )

        self.assertEqual("PASS", self._saved_result(test_run))

    def test_an_aborted_run_keeps_the_plain_status(self):
        """An ABORTED run keeps the plain ABORTED status even with a failed step."""
        test_run = TestRun(
            "abort",
            {"RunStatus": "ABORTED", "ProductID": "P1"},
            datetime.now(),
            [],
            [self._step_result(1, "FAIL", "Operator cancelled")],
        )

        self.assertEqual("ABORTED", self._saved_result(test_run))

    def test_a_failing_run_without_a_failing_step_keeps_the_plain_status(self):
        """A FAIL run with no failing step keeps the plain FAIL status."""
        test_run = TestRun("setup-fail", {"RunStatus": "FAIL", "ProductID": "P1"}, datetime.now(), [], [])

        self.assertEqual("FAIL", self._saved_result(test_run))

    def test_a_failing_step_without_a_reason_omits_the_reason(self):
        """A failing step with empty info yields only the step number."""
        test_run = TestRun(
            "no-reason",
            {"RunStatus": "FAIL", "ProductID": "P1"},
            datetime.now(),
            [],
            [self._step_result(4, "FAIL", "")],
        )

        self.assertEqual("FAIL (4)", self._saved_result(test_run))


class FakeMCPRegisters:
    """Minimal MCP adapter stand-in backed by a flat register map."""

    def __init__(self, registers=None):
        """Copy the initial register map and clear the call logs."""
        self.registers = dict(registers or {})
        self.read_requests = []
        self.writes = []

    def read_register(self, unit, register, length, reg_bytes=None, byte_order="little"):
        """Assemble bytes in the requested order and record the access."""
        self.read_requests.append(register)
        value = 0
        if byte_order == "big":
            for index in range(length):
                value = (value << 8) | self.registers.get(register + index, 0)
        else:
            for index in range(length):
                value |= self.registers.get(register + index, 0) << (8 * index)
        return value

    def write_register(self, unit, register, data, reg_bytes=None, byte_order="little"):
        """Store one byte and record the write."""
        self.registers[register] = data & 0xFF
        self.writes.append((register, data & 0xFF))
        return True


class FakeMCPDeviceManager:
    """Device manager stub returning one fixed adapter."""
    def __init__(self, adapter):
        """Store the adapter to hand out."""
        self.adapter = adapter

    def get_adapter(self, _):
        """Return the fixed adapter."""
        return self.adapter


class CalTempStepTests(unittest.TestCase):
    """CAL_TEMP clears the sensor's previous offset before measuring it."""

    def setUp(self):
        """Seed TS3 at 25.05 C and build a runner over the fake MCP adapter."""
        self.state = AppState()
        self.adapter = FakeMCPRegisters({
            0x74: 0xA6, 0x75: 0x0B,  # TS3 = 2982 -> 25.05 C
        })
        self.runner = TestRunnerService(
            self.state,
            EventBus(),
            FakeMCPDeviceManager(self.adapter),
            RecordingHistory(),
        )
        self.test_run = TestRun("cal-temp", {}, datetime.now(), [])
        self.state.start_run(self.test_run)

    def test_cal_temp_writes_zero_offset_before_the_calculated_one(self):
        """A 25.45 C reference writes offset 0 first, then the computed 4 counts."""
        step = make_step(1, device="MCP:0x08", action="CAL_TEMP", command="TS3,25.45")

        with patch("app.services.test_runner.time.sleep"):
            result = self.runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        offsets = [data for register, data in self.adapter.writes if register == 0x40]
        self.assertEqual([0, 4], offsets)
        checksums = [data for register, data in self.adapter.writes if register == 0x60]
        self.assertEqual([(~(0xD0 + 0x91)) & 0xFF, (~(4 + 0xD0 + 0x91)) & 0xFF],
                         checksums)


class GetAdcAndCalVolNoAdcTests(unittest.TestCase):
    """GET_ADC samples a sensor's raw ADC; CAL_VOL_NOADC reuses it instead of sampling."""

    def setUp(self):
        """Seed register values and a runner backed by the fake MCP adapter."""
        self.state = AppState()
        self.adapter = FakeMCPRegisters({
            0x7C: 0xA0, 0x7D: 0x0F,                             # CAL_VOL raw voltage = 4000
            0x40: 0x10, 0x41: 0x27,                             # DF 0x4010 divider = 0x1027
            0x58: 0x00, 0x59: 0x00, 0x5A: 0x40, 0x5B: 0x00,     # cell_4 24-bit ADC = 0x400000
            0x48: 0x34, 0x49: 0x12, 0x4A: 0x00, 0x4B: 0x00,     # cell_6 24-bit ADC = 0x1234
            0x46: 0xFF, 0x47: 0xFF,                             # pack 16-bit ADC = -1
        })
        self.runner = TestRunnerService(
            self.state,
            EventBus(),
            FakeMCPDeviceManager(self.adapter),
            RecordingHistory(),
        )
        self.test_run = TestRun("get-adc", {}, datetime.now(), [])
        self.state.start_run(self.test_run)

    def add_get_adc_result(self, step_number: int, value: float):
        """Append a prior GET_ADC step result carrying the given value."""
        self.test_run.results.append(
            StepResult(
                step_number=step_number,
                device="MCP:0x08",
                action="GET_ADC",
                command="cell_4,5,1",
                result="PASS",
                measurement_items=["cell_4"],
                measurement_values=[value],
                metadata={"all_measurements": [
                    {"item": "cell_4", "unit": "", "value": value, "lower_limit": None, "higher_limit": None}
                ]},
            )
        )

    def test_get_adc_averages_the_24_bit_cell_adc(self):
        """GET_ADC averages Cell 4's signed 24-bit ADC with the requested pacing."""
        step = make_step(1, device="MCP:0x08", action="GET_ADC", command="cell_4,3,0.5")

        with patch("app.services.test_runner.time.sleep") as sleep:
            result = self.runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("4194304.0", result.response)
        self.assertEqual(["cell_4"], result.measurement_items)
        self.assertEqual([4194304.0], result.measurement_values)
        self.assertEqual((0x3E, 0x71), self.adapter.writes[0])
        self.assertEqual((0x3F, 0x00), self.adapter.writes[1])
        self.assertEqual([0x58] * 3, self.adapter.read_requests)
        self.assertEqual([0.1, 0.5, 0.5, 0.5], [c.args[0] for c in sleep.call_args_list])

    def test_get_adc_addresses_the_requested_cell(self):
        """Cell 6 uses the second cell group and its own ADC register."""
        step = make_step(1, device="MCP:0x08", action="GET_ADC", command="cell_6,1,0")

        with patch("app.services.test_runner.time.sleep"):
            result = self.runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("4660.0", result.response)
        self.assertEqual((0x3E, 0x72), self.adapter.writes[0])
        self.assertEqual([0x48], self.adapter.read_requests)

    def test_get_adc_defaults_to_five_samples_one_second_apart(self):
        """Omitting samples/interval defaults to 5 samples one second apart."""
        step = make_step(1, device="MCP:0x08", action="GET_ADC", command="cell_4")

        with patch("app.services.test_runner.time.sleep") as sleep:
            result = self.runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual([0x58] * 5, self.adapter.read_requests)
        self.assertEqual([0.1] + [1.0] * 5, [c.args[0] for c in sleep.call_args_list])

    def test_get_adc_reads_the_16_bit_pack_sensor(self):
        """Pack reads the 16-bit ADC and sign-extends it."""
        step = make_step(1, device="MCP:0x08", action="GET_ADC", command="pack,2,0")

        with patch("app.services.test_runner.time.sleep"):
            result = self.runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("-1.0", result.response)
        self.assertEqual(["pack"], result.measurement_items)
        self.assertEqual((0x3E, 0x81), self.adapter.writes[0])
        self.assertEqual((0x3F, 0xF0), self.adapter.writes[1])
        self.assertEqual([0x46] * 2, self.adapter.read_requests)

    def test_get_adc_is_rejected_for_a_non_0x08_device(self):
        """GET_ADC is rejected for a device other than MCP:0x08."""
        step = make_step(1, device="MCP:0x55", action="GET_ADC", command="cell_4,5,1")

        result = self.runner._execute_step(step, {})

        self.assertEqual("FAIL", result.result)
        self.assertEqual("GET_ADC is only available for Device='MCP:0x08'", result.info)
        self.assertEqual([], self.adapter.read_requests)

    def test_get_adc_rejects_invalid_parameters(self):
        """Malformed GET_ADC commands fail with a descriptive error."""
        for command, expected in [
            ("", "GET_ADC format: 'sensor,samples,interval_sec' (e.g. 'cell_4,5,1')"),
            ("cell_4,5,1,9", "GET_ADC format: 'sensor,samples,interval_sec' (e.g. 'cell_4,5,1')"),
            ("cell_4,0,1", "GET_ADC requires samples >= 1 (got 0)"),
            ("cell_4,5,-1", "GET_ADC requires interval_sec >= 0 (got -1.0)"),
            ("cell_4,x", "GET_ADC invalid samples/interval in: 'cell_4,x'"),
            ("cell_17", "GET_ADC cell number out of range: 17"),
            ("cell_4x", "GET_ADC unknown sensor: 'cell_4x'. Supported: cell_1..cell_16, pack, tos, ld"),
        ]:
            with self.subTest(command=command):
                step = make_step(1, device="MCP:0x08", action="GET_ADC", command=command)
                result = self.runner._execute_step(step, {})
                self.assertEqual("FAIL", result.result)
                self.assertEqual(expected, result.info)

        self.assertEqual([], self.adapter.read_requests)
        self.assertEqual([], self.adapter.writes)

    def test_cal_vol_on_0x55_samples_and_writes_the_divider(self):
        """CAL_VOL on 0x55 averages the raw voltage and writes the new divider."""
        step = make_step(1, device="MCP:0x55", action="CAL_VOL", command="3.0")

        with patch("app.services.test_runner.time.sleep"):
            result = self.runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("3101", result.response)
        self.assertEqual(["VoltageDivider"], result.measurement_items)
        self.assertEqual([0x7C] * 5, self.adapter.read_requests[:5])
        self.assertEqual(5, self.adapter.read_requests.count(0x7C))

    def test_cal_vol_on_0x55_rejects_a_sensor_command(self):
        """The 0x55 variant takes only a voltage, not a sensor,voltage pair."""
        step = make_step(1, device="MCP:0x55", action="CAL_VOL", command="cell_4,3.0")

        with patch("app.services.test_runner.time.sleep"):
            result = self.runner._execute_step(step, {})

        self.assertEqual("FAIL", result.result)
        self.assertEqual("CAL_VOL invalid voltage: 'cell_4,3.0'", result.info)

    def test_cal_vol_on_0x08_calibrates_a_cell(self):
        """CAL_VOL on 0x08 computes and writes the cell CC gain."""
        step = make_step(1, device="MCP:0x08", action="CAL_VOL", command="cell_4,3.0")

        with patch("app.services.test_runner.time.sleep"):
            result = self.runner._execute_step(step, {})

        # adc = 0x400000, cc_gain = round(2**24 * 3000 mV / 4194304) = 12000 -> ccgain 0x9186.
        self.assertEqual("PASS", result.result)
        self.assertEqual("12000", result.response)
        self.assertEqual(["cell_4", "Adc"], result.measurement_items)
        self.assertEqual([12000, 4194304], result.measurement_values)
        self.assertEqual(["", ""], result.measurement_units)
        self.assertEqual(5, self.adapter.read_requests.count(0x58))
        self.assertIn((0x3F, 0x91), self.adapter.writes)
        self.assertIn((0x40, 0xE0), self.adapter.writes)
        self.assertIn((0x41, 0x2E), self.adapter.writes)

    def test_cal_vol_rejects_an_unsupported_device(self):
        """CAL_VOL is limited to 0x08 and 0x55."""
        step = make_step(1, device="MCP:0x0B", action="CAL_VOL", command="3000")

        result = self.runner._execute_step(step, {})

        self.assertEqual("FAIL", result.result)
        self.assertEqual("CAL_VOL is only available for Device='MCP:0x08' or 'MCP:0x55' (got 0xb)", result.info)

    def test_cal_vol_noadc_uses_the_referenced_get_adc_step(self):
        """CAL_VOL_NOADC uses the ADC of the referenced GET_ADC step and does not resample."""
        self.add_get_adc_result(9, 4194304)
        step = make_step(10, device="MCP:0x08", action="CAL_VOL_NOADC", command="cell_4,3.0,[9]")

        with patch("app.services.test_runner.time.sleep"):
            result = self.runner._execute_step(step, {})

        # cc_gain = round(2**24 * 3000 mV / 4194304) = 12000, written to ccgain 0x9186.
        self.assertEqual("PASS", result.result)
        self.assertEqual("12000", result.response)
        self.assertEqual(["cell_4"], result.measurement_items)
        self.assertEqual([12000], result.measurement_values)
        self.assertNotIn(0x58, self.adapter.read_requests)
        self.assertIn((0x3F, 0x91), self.adapter.writes)
        self.assertIn((0x40, 0xE0), self.adapter.writes)
        self.assertIn((0x41, 0x2E), self.adapter.writes)

    def test_cal_vol_noadc_falls_back_to_the_latest_get_adc_step(self):
        """Without an explicit ADC step the latest GET_ADC result is used."""
        self.add_get_adc_result(4, 4194304)
        step = make_step(5, device="MCP:0x08", action="CAL_VOL_NOADC", command="cell_4,3.0")

        with patch("app.services.test_runner.time.sleep"):
            result = self.runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("12000", result.response)
        self.assertNotIn(0x58, self.adapter.read_requests)

    def test_cal_vol_noadc_fails_without_a_get_adc_result(self):
        """No prior GET_ADC result fails the step before any write."""
        step = make_step(1, device="MCP:0x08", action="CAL_VOL_NOADC", command="cell_4,3.0")

        with patch("app.services.test_runner.time.sleep"):
            result = self.runner._execute_step(step, {})

        self.assertEqual("FAIL", result.result)
        self.assertIn("no prior GET_ADC step", result.info)
        self.assertEqual([], self.adapter.writes)

    def test_cal_vol_noadc_rejects_a_non_numeric_voltage(self):
        """A non-numeric voltage fails CAL_VOL_NOADC."""
        self.add_get_adc_result(9, 4194304)
        step = make_step(10, device="MCP:0x08", action="CAL_VOL_NOADC", command="cell_4,abc,[9]")

        result = self.runner._execute_step(step, {})

        self.assertEqual("FAIL", result.result)
        self.assertEqual("CAL_VOL_NOADC invalid voltage: 'abc'", result.info)

    def test_cal_vol_noadc_is_rejected_for_a_non_0x08_device(self):
        """CAL_VOL_NOADC is only available for MCP:0x08."""
        step = make_step(1, device="MCP:0x55", action="CAL_VOL_NOADC", command="cell_4,3.0")

        result = self.runner._execute_step(step, {})

        self.assertEqual("FAIL", result.result)
        self.assertEqual("CAL_VOL_NOADC is only available for Device='MCP:0x08'", result.info)


class SerialStepTests(unittest.TestCase):
    """WRITE_SERIAL/READ_SERIAL against an MCP:0x55 (BQ34110) chip."""

    def setUp(self):
        """Create a runner whose MCP adapter is a flat register map."""
        self.state = AppState()
        self.adapter = FakeMCPRegisters()
        self.runner = TestRunnerService(
            self.state,
            EventBus(),
            FakeMCPDeviceManager(self.adapter),
            RecordingHistory(),
        )

    def seed_serial(self, text: str):
        """Write the serial characters into registers 0x40.."""
        for index, char in enumerate(text):
            self.adapter.registers[0x40 + index] = ord(char)

    def test_write_serial_writes_chars_checksum_and_length(self):
        """WRITE_SERIAL writes the characters plus the inverted checksum and length."""
        step = make_step(1, device="MCP:0x55", action="WRITE_SERIAL", command="16126090009")

        with patch("app.services.test_runner.time.sleep"):
            result = self.runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("16126090009", result.response)
        serial_bytes = [self.adapter.registers[0x40 + i] for i in range(11)]
        self.assertEqual([ord(c) for c in "16126090009"], serial_bytes)
        self.assertEqual(0x70, self.adapter.registers.get(0x3E))
        self.assertEqual(0x00, self.adapter.registers.get(0x3F))
        expected_checksum = ~((sum(ord(c) for c in "16126090009") + 0x70) & 0xFF) & 0xFF
        self.assertEqual(expected_checksum, self.adapter.registers[0x60])
        self.assertEqual(4 + 11, self.adapter.registers[0x61])

    def test_read_serial_uses_the_command_length(self):
        """READ_SERIAL reads the number of bytes given in Command."""
        self.seed_serial("16126090009")
        step = make_step(1, device="MCP:0x55", action="READ_SERIAL", command="11")

        with patch("app.services.test_runner.time.sleep"):
            result = self.runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("16126090009", result.response)
        self.assertEqual(["Serial"], result.measurement_items)

    def test_read_serial_defaults_to_11_bytes_when_command_is_empty(self):
        """An empty Command reads the default 11 bytes."""
        self.seed_serial("16126090009")
        step = make_step(1, device="MCP:0x55", action="READ_SERIAL", command="")

        with patch("app.services.test_runner.time.sleep"):
            result = self.runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("16126090009", result.response)

    def test_read_serial_stops_at_a_short_command_length(self):
        """READ_SERIAL returns only the requested number of characters."""
        self.seed_serial("ABCDEF")
        step = make_step(1, device="MCP:0x55", action="READ_SERIAL", command="4")

        with patch("app.services.test_runner.time.sleep"):
            result = self.runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("ABCD", result.response)

    def test_read_serial_rejects_a_non_numeric_length(self):
        """A non-numeric length fails READ_SERIAL."""
        step = make_step(1, device="MCP:0x55", action="READ_SERIAL", command="abc")

        result = self.runner._execute_step(step, {})

        self.assertEqual("FAIL", result.result)
        self.assertEqual("READ_SERIAL invalid length: 'abc'", result.info)

    def test_read_serial_rejects_an_out_of_range_length(self):
        """A length outside 1..32 fails READ_SERIAL."""
        step = make_step(1, device="MCP:0x55", action="READ_SERIAL", command="33")

        result = self.runner._execute_step(step, {})

        self.assertEqual("FAIL", result.result)
        self.assertEqual("READ_SERIAL length must be between 1 and 32, got 33", result.info)


class AutoConnectUsbRelayTests(unittest.TestCase):
    """Auto Connect picks up the 8-channel USB relay boards by serial."""

    def _manager(self):
        """Build a DeviceManager with no hardware probing and empty port list."""
        manager = DeviceManager.__new__(DeviceManager)
        manager.devices = []
        manager.adapters = {}
        manager.mcp_adapter = None
        manager.state = AppState()
        manager.event_bus = EventBus()
        manager.refresh_ports = lambda: None
        manager._auto_connect_mcp = lambda: False
        manager._bps_channels_to_probe = lambda: []
        manager.state.set_available_ports({})
        return manager

    @staticmethod
    def _registering_connector(manager, calls):
        """Return a connect_device replacement that registers devices and records calls."""
        def connect(name, device_type, port, params):
            """Register the device in state and record the connection."""
            manager.state.connect_device_state(name, None, info={"usb": port}, params=params)
            calls.append((name, device_type, port, dict(params)))
            return True
        return connect

    def test_each_board_is_connected_by_serial_with_eight_channels(self):
        """Each attached USB relay serial becomes an 8-channel RLB."""
        manager = self._manager()
        calls = []
        manager.connect_device = self._registering_connector(manager, calls)

        with patch("app.services.device_manager.list_usb_relay_devices", return_value=["SkdR1", "SkdR2"]):
            connected = manager.auto_connect()

        self.assertEqual({"RLB8-1": "RLB", "RLB8-2": "RLB"}, connected)
        self.assertEqual(
            [("RLB8-1", "RLB", "SkdR1"), ("RLB8-2", "RLB", "SkdR2")],
            [(name, device_type, port) for name, device_type, port, _ in calls],
        )
        self.assertEqual([8, 8], [params["channels"] for _, _, _, params in calls])

    def test_an_already_connected_board_is_skipped(self):
        """A board serial already in use is not connected again."""
        manager = self._manager()
        manager.state.connect_device_state("RLB8-1", None, info={"usb": "SkdR1"}, params={"channels": 8})
        calls = []
        manager.connect_device = self._registering_connector(manager, calls)

        with patch("app.services.device_manager.list_usb_relay_devices", return_value=["SkdR1", "SkdR2"]):
            connected = manager.auto_connect()

        self.assertEqual({"RLB8-2": "RLB"}, connected)
        self.assertEqual(
            [("RLB8-2", "RLB", "SkdR2")],
            [(name, device_type, port) for name, device_type, port, _ in calls],
        )

    def test_no_boards_are_connected_when_the_library_is_missing(self):
        """No boards are connected when no serials can be enumerated."""
        manager = self._manager()
        calls = []
        manager.connect_device = self._registering_connector(manager, calls)

        with patch("app.services.device_manager.list_usb_relay_devices", return_value=[]):
            connected = manager.auto_connect()

        self.assertEqual({}, connected)
        self.assertEqual([], calls)

    def test_an_enumeration_failure_is_logged_as_an_error(self):
        """An enumeration failure is surfaced through the error callback and logged."""
        manager = self._manager()
        messages = []
        manager.event_bus.subscribe(EventBus.LOG_MESSAGE, lambda *args, **kwargs: messages.append(args[0]))

        def listing(on_error=None):
            """Enumeration stub that reports a failure and returns no boards."""
            on_error("RuntimeError: libusb backend missing")
            return []

        with patch("app.services.device_manager.list_usb_relay_devices", side_effect=listing):
            connected = manager.auto_connect()

        self.assertEqual({}, connected)
        self.assertTrue(
            any(
                "USB relay enumeration failed: RuntimeError: libusb backend missing" in message
                for message in messages
            ),
            messages,
        )


class AutoConnectRlb32Tests(unittest.TestCase):
    """Auto Connect picks up CH343 USB-serial ports as RLB32 relay boxes."""

    def _manager(self, ports):
        """Build a DeviceManager with the given available ports and no hardware probing."""
        manager = DeviceManager.__new__(DeviceManager)
        manager.devices = []
        manager.adapters = {}
        manager.mcp_adapter = None
        manager.state = AppState()
        manager.event_bus = EventBus()
        manager.refresh_ports = lambda: None
        manager._auto_connect_mcp = lambda: False
        manager._bps_channels_to_probe = lambda: []
        manager.state.set_available_ports(ports)
        return manager

    def test_ch343_marker_is_detected_in_the_port_descriptor(self):
        """The CH343 marker is matched in any text descriptor value."""
        self.assertTrue(DeviceManager._is_rlb32_port({"model": "USB-SERIAL CH343"}))
        self.assertTrue(DeviceManager._is_rlb32_port({"description": "USB-SERIAL CH343 (COM5)"}))
        self.assertTrue(DeviceManager._is_rlb32_port({"manufacturer": "ch343"}))
        self.assertFalse(DeviceManager._is_rlb32_port({"model": "USB-SERIAL CH340", "manufacturer": "USB-SERIAL"}))
        self.assertFalse(DeviceManager._is_rlb32_port({}))
        self.assertFalse(DeviceManager._is_rlb32_port(None))

    def test_ch343_port_is_connected_as_rlb32_with_32_channels(self):
        """A CH343 port is connected as RLB32 with 32 channels."""
        manager = self._manager(
            {"COM5": {"port": "COM5", "manufacturer": "USB-SERIAL", "model": "USB-SERIAL CH343"}}
        )
        calls = []
        manager.connect_device = lambda name, dtype, port, params: calls.append((name, dtype, port, dict(params))) or True

        connected = manager.auto_connect()

        self.assertEqual({"RLB32-1": "RLB"}, connected)
        self.assertEqual(1, len(calls))
        name, dtype, port, params = calls[0]
        self.assertEqual(("RLB32-1", "RLB", "COM5"), (name, dtype, port))
        self.assertEqual(32, params["channels"])

    def test_non_ch343_ports_are_left_alone(self):
        """A CH340 port is not treated as an RLB32."""
        manager = self._manager(
            {"COM6": {"port": "COM6", "manufacturer": "USB-SERIAL", "model": "USB-SERIAL CH340"}}
        )
        calls = []
        manager.connect_device = lambda name, dtype, port, params: calls.append((name, dtype, port)) or True

        connected = manager.auto_connect()

        self.assertEqual({}, connected)
        self.assertEqual([], calls)

    def test_rule_matched_port_is_not_also_connected_as_rlb32(self):
        """A port matched by Auto Connect rules is not also connected as RLB32."""
        manager = self._manager({
            "COM7": {
                "port": "COM7",
                "manufacturer": "ITECH",
                "model": "IT6154",
                "description": "USB-SERIAL CH343 (COM7)",
            },
        })
        calls = []
        manager.connect_device = lambda name, dtype, port, params: calls.append((name, dtype, port)) or True

        manager.auto_connect()

        self.assertEqual([("PSU1", "PSU", "COM7")], calls)


class AutoConnectArduinoTests(unittest.TestCase):
    """Auto Connect recognises Arduino ports by USB VID and connects them as RMC."""

    def _manager(self, ports):
        """Build a DeviceManager with the given available ports and no hardware probing."""
        manager = DeviceManager.__new__(DeviceManager)
        manager.devices = []
        manager.adapters = {}
        manager.mcp_adapter = None
        manager.state = AppState()
        manager.event_bus = EventBus()
        manager.refresh_ports = lambda: None
        manager._auto_connect_mcp = lambda: False
        manager._bps_channels_to_probe = lambda: []
        manager.state.set_available_ports(ports)
        return manager

    def test_arduino_vid_wins_over_manufacturer_model_rules(self):
        """The Arduino USB VID takes precedence over manufacturer/model rules."""
        info = {"vid": ARDUINO_VID, "manufacturer": "ITECH", "model": "IT6154"}

        self.assertEqual("RMC", DeviceManager._auto_connect_type_for_port(info))

    def test_arduino_port_is_connected_as_rmc(self):
        """An Arduino port becomes RMC with its default baudrate."""
        manager = self._manager({
            "COM5": {
                "port": "COM5",
                "vid": ARDUINO_VID,
                "manufacturer": "USB",
                "model": "USB Serial Device",
            },
        })
        calls = []
        manager.connect_device = lambda name, dtype, port, params: calls.append((name, dtype, port, dict(params))) or True

        connected = manager.auto_connect()

        self.assertEqual({"RMC1": "RMC"}, connected)
        self.assertEqual(1, len(calls))
        name, dtype, port, params = calls[0]
        self.assertEqual(("RMC1", "RMC", "COM5"), (name, dtype, port))
        self.assertEqual(115200, params["baudrate"])

    def test_a_non_arduino_vid_falls_through_to_the_ch343_rule(self):
        """A non-Arduino VID falls through to the CH343 (RLB32) rule."""
        manager = self._manager({
            "COM4": {
                "port": "COM4",
                "vid": 0x1A86,
                "manufacturer": "USB-Enhanced-SERIAL",
                "model": "USB-Enhanced-SERIAL CH343",
            },
        })
        calls = []
        manager.connect_device = lambda name, dtype, port, params: calls.append((name, dtype, port)) or True

        manager.auto_connect()

        self.assertEqual([("RLB32-1", "RLB", "COM4")], calls)


class DebugModeTests(unittest.TestCase):
    """Debug Mode pauses from the configured start step and offers three actions."""

    def setUp(self):
        """Start a run in debug mode from step 3 with a synchronous UI callback."""
        self.state = AppState()
        self.runner = TestRunnerService(
            self.state,
            EventBus(),
            NoAdapterDeviceManager(),
            RecordingHistory(),
        )
        self.runner._ui_invoke = lambda fn: fn()
        self.state.start_run(TestRun("debug", {}, datetime.now(), []))
        self.state.set_run_debug(True, 3)

    @staticmethod
    def _step(step_number: int) -> StepResult:
        """Build a PASS StepResult for the given step number."""
        return StepResult(step_number=step_number, device="", action="SLEEP", command="0", result="PASS")

    def test_start_step_is_clamped_to_one(self):
        """A start step below 1 is clamped to 1."""
        self.state.set_run_debug(True, 0)

        self.assertEqual(1, self.state.run.debug_start_step)

    def test_steps_before_the_start_step_do_not_pause(self):
        """Steps before debug_start_step do not show the pause dialog."""
        dialogs = []
        self.runner._prompt_debug_action = lambda message: dialogs.append(message) or "next"

        self.runner._pause_after_step(self._step(2))

        self.assertEqual([], dialogs)

    def test_next_keeps_debugging(self):
        """Choosing Next keeps debug mode on and does not abort."""
        self.runner._prompt_debug_action = lambda message: "next"

        self.runner._pause_after_step(self._step(3))

        self.assertTrue(self.state.run.debug)
        self.assertFalse(self.state.should_abort_run())

    def test_stop_requests_an_abort(self):
        """Choosing Stop requests an abort and leaves debug mode on."""
        self.runner._prompt_debug_action = lambda message: "stop"

        self.runner._pause_after_step(self._step(3))

        self.assertTrue(self.state.should_abort_run())
        self.assertTrue(self.state.run.debug)

    def test_exit_debug_mode_turns_pausing_off(self):
        """Choosing Exit Debug Mode turns pausing off without aborting."""
        self.runner._prompt_debug_action = lambda message: "exit"

        self.runner._pause_after_step(self._step(3))

        self.assertFalse(self.state.run.debug)
        self.assertFalse(self.state.should_abort_run())

    def test_without_a_ui_callback_nothing_pauses(self):
        """With no UI callback the pause is skipped."""
        self.runner._ui_invoke = None
        dialogs = []
        self.runner._prompt_debug_action = lambda message: dialogs.append(message) or "next"

        self.runner._pause_after_step(self._step(3))

        self.assertEqual([], dialogs)


class StepSelectionTests(unittest.TestCase):
    """Printer-style step selection for Selective Run."""

    def test_parses_single_numbers_and_ranges(self):
        """Parses single numbers and closed ranges."""
        self.assertEqual({4, 5, 6, 7, 8, 11, 12}, parse_step_selection("4-8,11-12"))

    def test_tolerates_whitespace_and_empty_tokens(self):
        """Whitespace and empty tokens are ignored."""
        self.assertEqual({4, 5, 11}, parse_step_selection(" 4 - 5 , , 11 "))

    def test_deduplicates_overlapping_tokens(self):
        """Overlapping tokens produce a set without duplicates."""
        self.assertEqual({4, 5, 6}, parse_step_selection("4-6,5"))

    def test_accepts_a_single_number(self):
        """A single number selects just that step."""
        self.assertEqual({7}, parse_step_selection("7"))

    def test_rejects_empty_or_blank_expressions(self):
        """Empty or blank expressions raise ValueError."""
        with self.assertRaises(ValueError):
            parse_step_selection("")
        with self.assertRaises(ValueError):
            parse_step_selection(" , ")

    def test_rejects_a_reversed_range(self):
        """A range whose start exceeds its end raises ValueError."""
        with self.assertRaises(ValueError):
            parse_step_selection("8-4")

    def test_rejects_non_numeric_tokens(self):
        """Non-numeric, zero and malformed tokens raise ValueError."""
        for expression in ("abc", "1-a", "0", "-5", "1-2-3"):
            with self.assertRaises(ValueError):
                parse_step_selection(expression)

    def test_select_steps_keeps_the_step_order(self):
        """Selection keeps the original step order."""
        steps = [make_step(number) for number in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12)]

        selected = select_steps(steps, "4-8,11-12")

        self.assertEqual([4, 5, 6, 7, 8, 11, 12], [step.step_number for step in selected])


class BpsWriteStepTests(unittest.TestCase):
    """A failed CAN write must fail the step instead of reporting PASS."""

    class _Adapter:
        """BPS adapter stub with a configurable write result."""
        def __init__(self, write_result):
            """Store the write result and reset open/closed flags."""
            self.write_result = write_result
            self.opened = False
            self.closed = False

        def open(self):
            """Mark the adapter open."""
            self.opened = True

        def close(self):
            """Mark the adapter closed."""
            self.closed = True

        def write_command(self, cmd_code, value, data_bytes):
            """Return the configured write result."""
            return self.write_result

    class _DeviceManager:
        """Device manager stub returning the fixed BPS adapter."""
        def __init__(self, adapter):
            """Store the adapter."""
            self.adapter = adapter

        def resolve_step_device_name(self, name):
            """Return the name unchanged."""
            return name

        def get_adapter(self, _):
            """Return the fixed adapter."""
            return self.adapter

    def _run_step(self, write_result):
        """Run BPS_WRITE once and return the adapter and step result."""
        adapter = self._Adapter(write_result)
        runner = TestRunnerService(
            AppState(),
            EventBus(),
            self._DeviceManager(adapter),
            RecordingHistory(),
        )
        step = make_step(1, device="BPS1", action="BPS_WRITE", command="0x0000,1,1")
        return adapter, runner._execute_step(step, {})

    def test_a_failed_write_fails_the_step_and_closes_the_adapter(self):
        """A failed BPS write fails the step and still closes the adapter."""
        adapter, result = self._run_step(False)

        self.assertEqual("FAIL", result.result)
        self.assertEqual("BPS write failed: cmd=0x0000", result.info)
        self.assertTrue(adapter.opened)
        self.assertTrue(adapter.closed)

    def test_a_successful_write_passes_the_step(self):
        """A successful BPS write passes the step."""
        _, result = self._run_step(True)

        self.assertEqual("PASS", result.result)
        self.assertIn("BPS write cmd=0x0000", result.info)

    def test_a_missing_write_result_is_treated_as_failure(self):
        """A falsy/None write result is treated as failure."""
        _, result = self._run_step(None)

        self.assertEqual("FAIL", result.result)


class UiQueuePumpTests(unittest.TestCase):
    """A failing queued callback must not stop the UI pump."""

    class _Root:
        """Root-window stub that records after() scheduling delays."""
        def __init__(self):
            """Start with no scheduled callbacks."""
            self.after_delays = []

        def after(self, delay_ms, _fn):
            """Record the delay without scheduling."""
            self.after_delays.append(delay_ms)

    def _make_app(self):
        """Build an Application instance with only the queue and root set."""
        app = Application.__new__(Application)
        app.ui_q = queue.Queue()
        app.root = self._Root()
        return app

    def test_a_failing_callback_keeps_the_pump_alive(self):
        """A raising callback is logged and the pump keeps processing and reschedules."""
        app = self._make_app()
        logs = []
        app.log = lambda message, level="INFO", popup=False: logs.append((level, message))

        def boom():
            """Callback that raises an error."""
            raise ValueError("bad callback")

        ran = []
        app.ui_q.put(boom)
        app.ui_q.put(lambda: ran.append("ok"))

        Application._pump_ui(app)

        self.assertEqual(["ok"], ran)
        self.assertEqual([50], app.root.after_delays)
        self.assertEqual(1, len(logs))
        self.assertEqual("ERROR", logs[0][0])
        self.assertIn("bad callback", logs[0][1])

    def test_a_failing_log_handler_still_reschedules_the_pump(self):
        """Even a failing log handler cannot stop the pump rescheduling."""
        app = self._make_app()

        def failing_log(message, level="INFO", popup=False):
            """Log replacement that always raises."""
            raise OSError("log file locked")

        def boom():
            """Callback that raises an error."""
            raise RuntimeError("callback failed")

        app.log = failing_log
        app.ui_q.put(boom)

        Application._pump_ui(app)

        self.assertEqual([50], app.root.after_delays)


class FgCalWaitTests(unittest.TestCase):
    """The 0x55 BCA/CCA wait must be bounded and interruptible."""

    def _runner(self):
        """Build a runner with no adapter device manager."""
        return TestRunnerService(AppState(), EventBus(), NoAdapterDeviceManager(), RecordingHistory())

    def test_returns_as_soon_as_bca_and_cca_are_clear(self):
        """Returns immediately when BCA and CCA are already clear."""
        self._runner()._wait_fg_cal_clear(lambda: 0x0000, "CAL_BOARD_OFFSET")

    def test_gives_up_when_the_run_is_aborted(self):
        """The wait aborts as soon as the run is asked to stop."""
        runner = self._runner()
        runner.state.request_run_abort()

        with self.assertRaisesRegex(Exception, "aborted while waiting for BCA/CCA"):
            runner._wait_fg_cal_clear(lambda: 0x0030, "CAL_BOARD_OFFSET")

    def test_times_out_when_bca_and_cca_never_clear(self):
        """The wait raises when BCA/CCA never clear before the timeout."""
        runner = self._runner()

        with patch("app.services.test_runner.time.sleep"):
            with self.assertRaisesRegex(Exception, "timed out waiting for BCA/CCA"):
                runner._wait_fg_cal_clear(lambda: 0x0030, "CAL_BOARD_OFFSET", timeout=0.01)

    def test_a_zero_status_word_does_not_spin_forever(self):
        """A zero status word does not deadlock the CC offset calibration."""
        adapter = FakeMCPRegisters()
        runner = TestRunnerService(AppState(), EventBus(), FakeMCPDeviceManager(adapter), RecordingHistory())
        step = make_step(1, device="MCP:0x55", action="CAL_CC_OFFSET")

        # time is patched so that a regression to "while not val" fails the 1-hour
        # read guard instead of spinning forever inside the test.
        with patch("app.services.test_runner.time.sleep"), \
                patch("app.services.test_runner.time.time", side_effect=[0, 4000] * 20):
            result = runner._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("CAL_CC_OFFSET CC offset calibration complete", result.info)
        self.assertIn((0x3E, 0x0A), adapter.writes)
        self.assertIn((0x3E, 0x0B), adapter.writes)

    def test_bca_and_cca_are_read_from_the_second_status_byte(self):
        """A status word with 0x30 in register 0x01 is treated as busy (big-endian)."""
        # 0x30 (BCA + CCA set) sits in register 0x01: the 0x00 status word is big-endian
        # across 0x00/0x01, so the wait must not treat it as "already clear".
        adapter = FakeMCPRegisters({0x01: 0x30})
        runner = TestRunnerService(AppState(), EventBus(), FakeMCPDeviceManager(adapter), RecordingHistory())
        step = make_step(1, device="MCP:0x55", action="CAL_BOARD_OFFSET")
        ticks = iter(range(0, 100000, 1000))

        with patch("app.services.test_runner.time.sleep"), \
                patch("app.services.test_runner.time.time", side_effect=lambda: next(ticks)):
            result = runner._execute_step(step, {})

        self.assertEqual("FAIL", result.result)
        self.assertIn("timed out waiting for BCA/CCA", result.info)


class FakeUsbRelayBoard:
    """Stand-in for a pyhid_usb_relay Controller."""

    def __init__(self, serial, states=None):
        """Store the serial, optional states and call log."""
        self.serial = serial
        self.device = object()
        self.set_calls = []
        self._states = states or {}

    def set_state(self, relay, state):
        """Record the relay command."""
        self.set_calls.append((relay, state))

    def get_state(self, relay):
        """Return the configured state (default off)."""
        return self._states.get(relay, False)


class FakeUsbRelayLibrary:
    """Stand-in for the pyhid_usb_relay module."""

    class DeviceNotFoundError(Exception):
        """Error raised when the requested serial is absent."""
        pass

    def __init__(self, boards=None):
        """Store the available boards and call log."""
        self.boards = boards or {}
        self.find_calls = []

    def find(self, *, find_all=False, serial=None, bus=None, address=None):
        """Answer find_all with every board, otherwise look up by serial."""
        self.find_calls.append(serial)
        if find_all:
            return list(self.boards.values())
        if serial not in self.boards:
            raise self.DeviceNotFoundError("No device found")
        return self.boards[serial]


class UsbRelay8AdapterTests(unittest.TestCase):
    """The USB relay board is addressed by its programmed serial number."""

    def _open_adapter(self, library, serial="SkdR1", channels=8):
        """Build an adapter and open it with the fake library injected."""
        adapter = USBRelay8Adapter("RLB8-1", channels=channels, port=serial)
        with patch.dict(sys.modules, {"pyhid_usb_relay": library}):
            adapter.open()
        return adapter

    def test_open_finds_the_board_by_serial(self):
        """open() looks the board up by its programmed serial."""
        library = FakeUsbRelayLibrary({"SkdR1": FakeUsbRelayBoard("SkdR1")})

        adapter = self._open_adapter(library)

        self.assertEqual(["SkdR1"], library.find_calls)
        self.assertTrue(adapter.is_connected)

    def test_set_and_read_a_channel(self):
        """Setting a channel is sent to the board and read back."""
        board = FakeUsbRelayBoard("SkdR1", states={3: True})
        adapter = self._open_adapter(FakeUsbRelayLibrary({"SkdR1": board}))

        adapter.set_channel(3, True)

        self.assertEqual([(3, True)], board.set_calls)
        self.assertTrue(adapter.read_channel(3))

    def test_set_all_switches_every_channel_in_one_frame(self):
        """set_all() sends one all-channels frame."""
        board = FakeUsbRelayBoard("SkdR1")
        adapter = self._open_adapter(FakeUsbRelayLibrary({"SkdR1": board}))

        adapter.set_all(False)

        self.assertEqual([("all", False)], board.set_calls)

    def test_channels_outside_the_board_are_rejected(self):
        """Channels outside 1..8 are rejected."""
        board = FakeUsbRelayBoard("SkdR1")
        adapter = self._open_adapter(FakeUsbRelayLibrary({"SkdR1": board}))

        for channel in (0, 9):
            with self.assertRaisesRegex(ValueError, "must be 1..8"):
                adapter.set_channel(channel, True)
        self.assertEqual([], board.set_calls)

    def test_operations_need_an_open_board(self):
        """Operations raise when the board is not open."""
        adapter = USBRelay8Adapter("RLB8-1", channels=8, port="SkdR1")

        with self.assertRaisesRegex(RuntimeError, "not connected"):
            adapter.set_channel(1, True)

    def test_an_unknown_serial_names_the_board(self):
        """An unknown serial raises naming the requested board."""
        adapter = USBRelay8Adapter("RLB8-2", channels=8, port="SkdR2")

        with patch.dict(sys.modules, {"pyhid_usb_relay": FakeUsbRelayLibrary()}):
            with self.assertRaisesRegex(RuntimeError, "SkdR2"):
                adapter.open()

        self.assertFalse(adapter.is_connected)

    def test_a_blank_serial_is_rejected(self):
        """A blank serial is rejected."""
        adapter = USBRelay8Adapter("RLB8-1", channels=8, port="  ")

        with self.assertRaisesRegex(ValueError, "requires a serial number"):
            adapter.open()

    def test_close_releases_the_board(self):
        """close() drops the handle but keeps the serial for reopening."""
        adapter = self._open_adapter(FakeUsbRelayLibrary({"SkdR1": FakeUsbRelayBoard("SkdR1")}))

        adapter.close()

        self.assertFalse(adapter.is_connected)
        self.assertEqual("SkdR1", adapter.port)   # the serial survives for the next open()

    def test_normalize_strips_the_serial(self):
        """normalize_usb_relay_serial strips whitespace."""
        self.assertEqual("SkdR1", normalize_usb_relay_serial(" SkdR1 "))

    def test_list_devices_returns_sorted_serials(self):
        """Attached serials are returned sorted."""
        library = FakeUsbRelayLibrary({
            "SkdR2": FakeUsbRelayBoard("SkdR2"),
            "SkdR1": FakeUsbRelayBoard("SkdR1"),
        })

        with patch.dict(sys.modules, {"pyhid_usb_relay": library}):
            self.assertEqual(["SkdR1", "SkdR2"], list_usb_relay_devices())

    def test_list_devices_is_empty_without_the_library(self):
        """A missing library yields an empty list."""
        with patch.dict(sys.modules, {"pyhid_usb_relay": None}):
            self.assertEqual([], list_usb_relay_devices())

    def test_list_devices_reports_why_the_enumeration_failed(self):
        """An enumeration failure is reported as a reason."""
        class BrokenLibrary:
            """Library stub whose enumeration always fails."""
            @staticmethod
            def find(find_all=False):
                """Raise an enumeration error."""
                raise RuntimeError("libusb backend missing")

        reasons = []
        with patch.dict(sys.modules, {"pyhid_usb_relay": BrokenLibrary}):
            self.assertEqual([], list_usb_relay_devices(on_error=reasons.append))
        self.assertEqual(["RuntimeError: libusb backend missing"], reasons)

    def test_list_devices_reports_a_missing_library(self):
        """A missing library is reported as a reason."""
        reasons = []
        with patch.dict(sys.modules, {"pyhid_usb_relay": None}):
            self.assertEqual([], list_usb_relay_devices(on_error=reasons.append))
        self.assertEqual(1, len(reasons))
        self.assertIn("pyhid_usb_relay is not installed", reasons[0])


class ToggleStepReadbackTests(unittest.TestCase):
    """TOGGLE verifies the read-back only for adapters that report a real state."""

    class _Adapter:
        """Relay adapter stub with a fixed read-back state."""
        lazy_per_step = False

        def __init__(self, state, verify=True):
            """Store the read-back state and optionally enable verification."""
            if verify:
                self.verify_readback = True
            self._state = state

        def set_channel(self, channel, on):
            """Record the channel command."""
            self.commanded = (channel, on)

        def read_channel(self, channel):
            """Return the fixed state."""
            return self._state

        def set_all(self, on):
            """Record an all-channels command."""
            self.commanded_all = on

    class _DeviceManager:
        """Device manager stub returning the fixed relay adapter."""
        def __init__(self, adapter):
            """Store the adapter."""
            self.adapter = adapter

        def resolve_step_device_name(self, name):
            """Return the name unchanged."""
            return name

        def get_adapter(self, _):
            """Return the fixed adapter."""
            return self.adapter

    def _run_step(self, adapter):
        """Run TOGGLE channel 3 ON and return the step result."""
        runner = TestRunnerService(AppState(), EventBus(), self._DeviceManager(adapter), RecordingHistory())
        step = make_step(1, device="RLB8-1", action="TOGGLE", command="3,ON")
        return runner._execute_step(step, {})

    def test_a_verified_board_that_reports_the_wrong_state_fails(self):
        """A verified board reporting the opposite state fails TOGGLE."""
        result = self._run_step(self._Adapter(state=False))

        self.assertEqual("FAIL", result.result)
        self.assertIn("did not switch on", result.info)

    def test_a_verified_board_that_reports_the_command_passes(self):
        """A verified board reporting the commanded state passes."""
        result = self._run_step(self._Adapter(state=True))

        self.assertEqual("PASS", result.result)
        self.assertEqual("True", result.response)

    def test_a_board_without_readback_verification_still_passes(self):
        """An adapter without verify_readback passes regardless of read-back."""
        result = self._run_step(self._Adapter(state=False, verify=False))

        self.assertEqual("PASS", result.result)
        self.assertEqual("False", result.response)


class TestRunRegressionTests(unittest.TestCase):
    """TestRun identifier generation."""
    def test_run_ids_include_microseconds(self):
        """Run IDs are distinct per microsecond and use the expected format."""
        first = TestRun.generate_run_id(datetime(2026, 7, 28, 10, 0, 0, 1))
        second = TestRun.generate_run_id(datetime(2026, 7, 28, 10, 0, 0, 2))

        self.assertNotEqual(first, second)
        self.assertEqual("Test-20260728-100000-000001", first)


class FakeDSPAdapter:
    """The DSP's register file: 0xB2/0xC0.. for the serial, 0xB3 for the status.

    read_bytes/write_bytes are the raw-transaction pair the DSP protocol needs; the
    fake stores whatever the 0xB1 frame carries, so a write is readable back.
    """

    def __init__(self, serial=None):
        """Start with the given serial and an OK status."""
        self.serial = serial
        self.status = (0x02, 0x00)
        self.frames = []

    def read_bytes(self, unit, register, length, reg_bytes=1):
        """Serve the length, status and character registers from the fake."""
        if register == 0xB2:
            return bytes([len(self.serial or ""), 0])
        if register == 0xB3:
            return bytes(self.status)
        if register >= 0xC0:
            index = (register - 0xC0) * 2
            text = self.serial or ""
            first = text[index:index + 1] or "\x00"
            second = text[index + 1:index + 2] or "\x00"
            return bytes([ord(first), ord(second)])
        return None

    def write_bytes(self, unit, register, data):
        """Store the serial carried by the 0xB1 frame and acknowledge it."""
        payload = bytes(data)
        self.frames.append((register, payload))
        self.serial = payload[2:-1].decode("ascii")
        self.status = (0x02, 0x00)
        return True


class _TwoReadAdapter:
    """Answers 0 on the first MCP read and 0x1234 on the second."""

    def __init__(self):
        """Start with no reads yet."""
        self.calls = 0

    def read_register(self, unit, register, length, reg_bytes=None, byte_order="little"):
        """Return 0 on the first call and 0x1234 afterwards."""
        value = 0 if self.calls == 0 else 0x1234
        self.calls += 1
        return value


class FtActionPortTests(unittest.TestCase):
    """The Actions ported from FT: HEX2BYTE and the DSP serial number."""

    def make_runner(self, adapter):
        """Build a runner with a run already active."""
        state = AppState()
        runner = TestRunnerService(state, EventBus(),
                                   FakeMCPDeviceManager(adapter), RecordingHistory())
        state.start_run(TestRun("ft-actions", {}, datetime.now(), []))
        return runner

    def test_hex2byte_keeps_the_zero_bytes_and_the_length(self):
        """HEX2BYTE preserves zero bytes and their positions."""
        step = make_step(1, device="LCD", action="HEX2BYTE", command="FC 08 00 A0")
        result = self.make_runner(FakeMCPRegisters())._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("FC0800A0", result.response)
        self.assertEqual([252, 8, 0, 160], result.metadata["byte_payload"]["bytes"])

    def test_hex2byte_refuses_an_odd_number_of_digits(self):
        """HEX2BYTE rejects an odd number of hex digits."""
        step = make_step(1, device="LCD", action="HEX2BYTE", command="FC 8")
        result = self.make_runner(FakeMCPRegisters())._execute_step(step, {})

        self.assertEqual("FAIL", result.result)
        self.assertIn("even number of hex digits", result.info)

    def test_mcp_read_dsp_throws_the_first_reading_away(self):
        """MCP_READ_DSP discards the first reading, waits, then reads again."""
        adapter = _TwoReadAdapter()
        step = make_step(1, device="MCP:0x08", action="MCP_READ_DSP", command="0x2F,2,little")

        with patch("app.services.test_runner.time.sleep") as sleep:
            result = self.make_runner(adapter)._execute_step(step, {})

        self.assertEqual(2, adapter.calls)
        self.assertEqual("4660", result.response)
        self.assertIn(call(TestRunnerService.MCP_READ_DSP_SETTLE_SEC), sleep.call_args_list)

    def test_dsp_read_serial_reads_the_length_and_characters(self):
        """DSP_READ_SERIAL reads the length and characters."""
        step = make_step(1, device="MCP:0x0B", action="DSP_READ_SERIAL", command="")

        with patch("app.services.dsp_sn.time.sleep"):
            result = self.make_runner(FakeDSPAdapter("ABC123"))._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("ABC123", result.response)

    def test_dsp_write_serial_sends_the_frame_and_reads_it_back(self):
        """DSP_WRITE_SERIAL sends the 0xB1 frame and reports what it replaced."""
        adapter = FakeDSPAdapter("OLD")
        step = make_step(1, device="MCP:0x0B", action="DSP_WRITE_SERIAL", command="NEW1")

        with patch("app.services.dsp_sn.time.sleep"):
            result = self.make_runner(adapter)._execute_step(step, {})

        self.assertEqual("PASS", result.result)
        self.assertEqual("NEW1", adapter.serial)
        self.assertEqual(0xB1, adapter.frames[0][0])
        self.assertIn("replaced 'OLD'", result.info)

    def test_dsp_write_serial_refuses_another_address(self):
        """DSP_WRITE_SERIAL only targets the DSP at 0x0B."""
        step = make_step(1, device="MCP:0x08", action="DSP_WRITE_SERIAL", command="NEW1")
        result = self.make_runner(FakeDSPAdapter("OLD"))._execute_step(step, {})

        self.assertEqual("FAIL", result.result)
        self.assertIn("writes the DSP at 0x0B", result.info)


if __name__ == "__main__":
    unittest.main()