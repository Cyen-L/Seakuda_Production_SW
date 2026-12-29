"""The step tables that ship with the station all load, and every action is handled.

A program that names an action this station has no handler for is refused when it
is loaded, so this is the check that the actions ported from BTS stayed complete -
both the loader's list and the runner's registry have to carry every one.

    env\\Scripts\\python.exe -m unittest discover -s apps/SkSB_FT/tests -t apps/SkSB_FT
"""
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import loader  # noqa: E402
import paths  # noqa: E402
from runner import TestRunner  # noqa: E402

STEP_FOLDER = paths.app_dir() / "test_step"


def shipped_programs():
    """Every test_step.csv under test_step/<test type>/<model>/ in the app folder."""
    return sorted(STEP_FOLDER.glob("*/*/test_step.csv"))


def limits_beside(steps_path):
    """The limits file a program is judged by: its own, else the shared one."""
    own = steps_path.parent / "limits.csv"
    return own if own.is_file() else STEP_FOLDER / "limits.csv"


class ShippedProgramTests(unittest.TestCase):
    """The programs shipped in test_step/ load, have their limits and are runnable."""

    def test_every_program_loads(self):
        programs = shipped_programs()
        self.assertTrue(programs, "no step tables were found")
        for steps_path in programs:
            name = steps_path.relative_to(STEP_FOLDER).as_posix()
            with self.subTest(program=name):
                steps, _limits, _missing = loader.load_program(
                    steps_path, limits_beside(steps_path))
                self.assertTrue(any(step.enabled for step in steps),
                                f"{name} has no enabled step")

    def test_every_program_has_the_limits_it_names(self):
        for steps_path in shipped_programs():
            name = steps_path.relative_to(STEP_FOLDER).as_posix()
            _steps, _limits, missing = loader.load_program(
                steps_path, limits_beside(steps_path))
            with self.subTest(program=name):
                self.assertEqual(missing, [])

    def test_every_action_the_loader_accepts_has_a_handler(self):
        self.assertEqual(loader.SUPPORTED_ACTIONS, set(TestRunner.ACTION_HANDLERS))

    def test_a_device_type_is_named_for_every_installed_program(self):
        """Every Device token a shipped program uses resolves to a family it drives."""
        try:
            import manager
        except ImportError as exc:  # pyserial/pyvisa live in the station's env
            self.skipTest(f"the device layer needs its libraries: {exc}")

        for steps_path in shipped_programs():
            steps, _limits, _missing = loader.load_program(
                steps_path, limits_beside(steps_path))
            for token in loader.device_tokens(steps):
                device_type = manager.token_type(token)
                with self.subTest(program=steps_path.parent.name, token=token):
                    if manager.is_mcp_token(token):
                        self.assertEqual(device_type, "MCP")
                        continue
                    self.assertIn(device_type, manager.DEVICE_TYPES)


class RelayNameTests(unittest.TestCase):
    """A relay board's channel count is what its own name says it is."""

    def test_the_name_carries_the_channel_count(self):
        try:
            import manager
        except ImportError as exc:  # pyserial lives in the station's env
            self.skipTest(f"the device layer needs its libraries: {exc}")

        self.assertEqual(manager.relay_channel_count("RLB32-1"), 32)
        self.assertEqual(manager.relay_channel_count("RLB8-2"), 8)
        # 'RLB1' is board one, not a one-channel board.
        self.assertEqual(manager.relay_channel_count("RLB1"), 8)
        self.assertEqual(manager.relay_channel_count("RLB"), 8)


class DeviceDiscoveryTests(unittest.TestCase):
    """Which type a port is taken to be, before anything is pinned."""

    def setUp(self):
        try:
            import manager
        except ImportError as exc:  # pyserial/pyvisa live in the station's env
            self.skipTest(f"the device layer needs its libraries: {exc}")
        self.manager_module = manager

    def type_for(self, **info):
        """Ask the manager which type a port with this identification would be."""
        return self.manager_module.DeviceManager._type_for_port(info)

    def test_the_arduino_vendor_id_names_the_relay_controller(self):
        """Windows calls its port 'USB Serial Device', so only the VID identifies it."""
        self.assertEqual(
            self.type_for(vid=0x2341, pid=0x0058, manufacturer="USB",
                          model="USB Serial Device"),
            "RMC")

    def test_the_arduino_vendor_id_wins_over_a_descriptor_that_says_otherwise(self):
        self.assertEqual(
            self.type_for(vid=0x2341, pid=0x0058, manufacturer="ITECH",
                          model="IT6154"),
            "RMC")

    def test_another_vendor_id_still_falls_through_to_its_own_rule(self):
        self.assertEqual(
            self.type_for(vid=0x1A86, pid=0x55D3, manufacturer="wch.cn",
                          model="USB Single Serial"),
            "LCD")

    def test_the_relay_controller_speaks_at_its_own_baud_rate(self):
        """Its sketch is 115200 on the PC side; at 9600 a read comes back as noise."""
        self.assertEqual(
            self.manager_module.DEFAULT_PARAMS["RMC"]["baudrate"], 115200)


class VisaTimeoutTests(unittest.TestCase):
    """A measurement may take seconds; asking the instrument who it is may not."""

    def setUp(self):
        try:
            import devices
        except ImportError as exc:  # pyserial/pyvisa live in the station's env
            self.skipTest(f"the device layer needs its libraries: {exc}")
        self.devices = devices

    def test_a_measurement_gets_seconds_and_a_probe_a_second(self):
        self.assertEqual(self.devices.VisaBackend.TIMEOUT_MS, 5000)
        self.assertEqual(self.devices.VisaBackend.PROBE_TIMEOUT_MS, 1000)

    def test_set_timeout_reaches_the_open_resource(self):
        # No VISA session here: the open resource is just an object with a timeout.
        backend = self.devices.VisaBackend("USB0::TEST::INSTR")
        backend._conn = SimpleNamespace(timeout=None)

        backend.set_timeout(1000)

        self.assertEqual(backend._conn.timeout, 1000)

    def test_the_health_check_asks_with_the_short_timeout(self):
        backend = self.devices.VisaBackend("USB0::TEST::INSTR")
        backend._conn = SimpleNamespace(timeout=self.devices.VisaBackend.TIMEOUT_MS)
        seen = []

        adapter = self.devices.DeviceAdapter("DMM1", "Rigol Technologies", "DM3058E", "SN")
        adapter._backend = backend

        # Stand in for the instrument: record the timeout in force when the health
        # check asks, and answer with an IDN string so the probe succeeds.
        def query(_data, delay=0.1):
            seen.append(backend._conn.timeout)
            return "Rigol Technologies,DM3058E,SN,1.0"

        adapter.query = query

        connected, _detail = adapter.probe()

        self.assertTrue(connected)
        self.assertEqual(seen, [self.devices.VisaBackend.PROBE_TIMEOUT_MS])
        # The measurement allowance is put back for the steps that follow.
        self.assertEqual(backend._conn.timeout, self.devices.VisaBackend.TIMEOUT_MS)


if __name__ == "__main__":
    unittest.main()
