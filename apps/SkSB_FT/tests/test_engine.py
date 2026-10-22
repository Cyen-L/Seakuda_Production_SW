"""Regression tests for the ported engine: program loading and step execution.

These run without Qt, hardware or a database: the devices are stubs, so the
step semantics - limits, dependencies, FINAL steps, the MCP register
round-trips - are checked on their own.

    env\\Scripts\\python.exe -m unittest discover -s apps/SkSB_FT/tests -t apps/SkSB_FT
"""
import datetime
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import loader  # noqa: E402
from models import Limit, TestRun  # noqa: E402
from runner import TestRunner  # noqa: E402

HEADER = ("Step,Enabled,Device,Action,Command,ResponseFormat,RequiredPassedStep,"
          "OnFail,PassCriteria,DelaySec,OnDisplay,TestItem,TestDescription\n")


class FakeMCP:
    """An MCP2221 whose registers live in a dict and whose targets always answer."""

    def __init__(self, registers=None, cursor=None):
        self.registers = dict(registers or {})
        self.cursor = cursor
        self.prepared = []
        self.slaves_closed = 0

    def prepare_slaves_from_steps(self, addresses):
        self.prepared = sorted(addresses)
        return True

    def close_all_slaves(self):
        self.slaves_closed += 1

    def read_register(self, unit, register, length, reg_bytes=1, byte_order='little'):
        return self.registers.get((unit, register), 0)

    def write_register(self, unit, register, data, reg_bytes=1, byte_order='little'):
        self.registers[(unit, register)] = data
        if self.cursor is not None:
            self.cursor.append((unit, register, data))
        return True

    def check_connection(self, unit):
        return True


class FakeInstrument:
    """A serial instrument that replays queued responses and records writes."""

    def __init__(self, responses=()):
        self.responses = list(responses)
        self.writes = []

    def write(self, data):
        self.writes.append(data)

    def read(self, n=256):
        return self.responses.pop(0) if self.responses else ""

    def query(self, data, delay=0.1):
        self.writes.append(data)
        return self.responses.pop(0) if self.responses else ""

    def read_ups_value(self, field_name, should_abort=None):
        return 42


class FakeManager:
    def __init__(self, mcp=None, instruments=None):
        self.mcp = mcp or FakeMCP()
        self.instruments = instruments or {}

    def get_adapter(self, token):
        if str(token).upper().startswith("MCP"):
            return self.mcp
        return self.instruments.get(token)

    def resolve_step_device_name(self, token):
        if str(token).upper().startswith("MCP"):
            return "MCP"
        return token if token in self.instruments else None


def write_program(rows, limits_rows=None):
    """Write a step table (and optionally a limits file) into a temp folder."""
    folder = tempfile.mkdtemp(prefix="sksb_ft_test_")
    steps_path = os.path.join(folder, "program.csv")
    with open(steps_path, "w", encoding="utf-8", newline="") as handle:
        handle.write(HEADER)
        handle.write("\n".join(rows) + "\n")
    limits_path = os.path.join(folder, "limits.csv")
    if limits_rows:
        with open(limits_path, "w", encoding="utf-8", newline="") as handle:
            handle.write("LimitName,Min,Max\n")
            handle.write("\n".join(limits_rows) + "\n")
    return steps_path, limits_path


def run_program(rows, manager, limits_rows=None, metadata=None):
    """Load a program, run it to completion and return the finished TestRun."""
    steps_path, limits_path = write_program(rows, limits_rows)
    steps, limits, _missing = loader.load_program(steps_path, limits_path)

    finished = []
    runner = TestRunner(
        device_manager=manager,
        log_fn=lambda *_args: None,
        on_step=lambda _result: None,
        on_progress=lambda *_args: None,
        on_finished=lambda run: finished.append(run),
        on_wait=lambda _message: None,
    )
    test_run = TestRun(run_id="test", metadata=dict(metadata or {}),
                       start_time=datetime.datetime.now(), steps=steps)
    if runner.start(test_run, limits):
        deadline = time.time() + 30
        while not finished and time.time() < deadline:
            time.sleep(0.01)
    return finished[0] if finished else test_run


class LoaderTests(unittest.TestCase):
    def test_unsupported_action_is_refused_before_execution(self):
        steps_path, _ = write_program(["1,1,PSU1,LAUNCH_MISSILE,go,,,STOP,,0,1,,"])
        with self.assertRaises(loader.ProgramError) as caught:
            loader.load_program(steps_path, None)
        self.assertIn("LAUNCH_MISSILE", str(caught.exception))

    def test_duplicate_step_number_is_refused(self):
        steps_path, _ = write_program([
            "1,1,PSU1,WRITE,A,,,STOP,,0,1,,",
            "1,1,PSU1,WRITE,B,,,STOP,,0,1,,",
        ])
        with self.assertRaises(loader.ProgramError):
            loader.load_program(steps_path, None)

    def test_dependency_on_a_later_step_is_refused(self):
        steps_path, _ = write_program([
            "1,1,PSU1,WRITE,A,,2,STOP,,0,1,,",
            "2,1,PSU1,WRITE,B,,,STOP,,0,1,,",
        ])
        with self.assertRaises(loader.ProgramError):
            loader.load_program(steps_path, None)

    def test_row_short_of_the_header_is_refused_with_a_clear_message(self):
        steps_path, _ = write_program(["1,1,PSU1,WRITE,A,,,STOP,,0"])
        with self.assertRaises(loader.ProgramError) as caught:
            loader.load_program(steps_path, None)
        self.assertIn("fewer fields", str(caught.exception))

    def test_missing_named_limit_is_reported(self):
        steps_path, limits_path = write_program(
            ['1,1,MCP:0x08,MCP_READ,"0x14,2,little",,,STOP,Cell_V,0.1,1,Cell,Read'],
            limits_rows=[])
        _steps, _limits, missing = loader.load_program(steps_path, limits_path)
        self.assertEqual(missing, ["Cell_V"])

    def test_a_limit_row_with_no_bounds_counts_as_unfilled(self):
        """A skeleton limits.csv must warn, not silently pass every value."""
        steps_path, limits_path = write_program(
            ['1,1,MCP:0x08,MCP_READ,"0x14,2,little",,,STOP,Cell_V,0.1,1,Cell,Read'],
            limits_rows=["Cell_V,,"])
        _steps, _limits, missing = loader.load_program(steps_path, limits_path)
        self.assertEqual(missing, ["Cell_V"])

    def test_device_tokens_keep_first_appearance_order(self):
        steps_path, _ = write_program([
            "1,1,MCP:0x08,MCP_READ,\"0x14,2,little\",,,RUN,,0.1,1,,",
            "2,1,PSU1,WRITE,VOLT 5,,,RUN,,0.1,1,,",
            "3,0,MCP:0x55,MCP_READ,\"0x2C,2,little\",,,RUN,,0.1,1,,",
            "4,1,,CALCULATE,=[1]*2,,,RUN,,0.1,1,,",
            "5,1,MCP:0x08,MCP_READ,\"0x16,2,little\",,,RUN,,0.1,1,,",
        ])
        steps, _limits, _missing = loader.load_program(steps_path, None)
        self.assertEqual(loader.device_tokens(steps), ["MCP:0x08", "PSU1"])


class RunnerTests(unittest.TestCase):
    def test_named_limit_decides_pass_and_fail(self):
        manager = FakeManager(mcp=FakeMCP(registers={(0x08, 0x14): 3600}))
        run = run_program(
            ['1,1,MCP:0x08,MCP_READ,"0x14,2,little",Voltage:mV,,STOP,Cell_V,0.1,1,Cell 1,Read'],
            manager, limits_rows=["Cell_V,3000,3700"])
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].measurement_values, [3600])
        self.assertEqual(run.results[0].lower_limits, [3000])
        self.assertEqual(run.metadata["RunStatus"], "PASS")

    def test_out_of_limit_reading_fails_the_run(self):
        manager = FakeManager(mcp=FakeMCP(registers={(0x08, 0x14): 1000}))
        run = run_program(
            ['1,1,MCP:0x08,MCP_READ,"0x14,2,little",Voltage:mV,,STOP,Cell_V,0.1,1,Cell 1,Read'],
            manager, limits_rows=["Cell_V,3000,3700"])
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertEqual(run.metadata["RunStatus"], "FAIL")

    def test_unknown_limit_name_fails_rather_than_passing(self):
        manager = FakeManager(mcp=FakeMCP(registers={(0x08, 0x14): 3600}))
        run = run_program(
            ['1,1,MCP:0x08,MCP_READ,"0x14,2,little",,,STOP,Nope,0.1,1,Cell 1,Read'],
            manager, limits_rows=["Cell_V,3000,3700"])
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("Unknown limit name", run.results[0].info)

    def test_calculate_chain_uses_earlier_steps(self):
        manager = FakeManager(mcp=FakeMCP(registers={(0x08, 0x36): 4900, (0x08, 0x3A): 200}))
        run = run_program([
            '1,1,MCP:0x08,MCP_READ,"0x36,2,little",Voltage:cV,,RUN,,0.1,1,V,Read',
            '2,1,,CALCULATE,=[1]/100,Voltage: V,,RUN,,0,1,V to V,Convert',
            '3,1,MCP:0x08,MCP_READ,"0x3A,2,little",Current:cA,,RUN,,0.1,1,I,Read',
            '4,1,,CALCULATE,"=IF([3]>=32768,([3]-65536)*0.01,[3]*0.01)",Current:A,,RUN,,0.1,1,I to A,Convert',
            '5,1,,CALCULATE,=[2]*[4],Power:W,,STOP,Power,0.5,1,P,Calculate',
        ], manager, limits_rows=["Power,90,100"])
        self.assertEqual(run.results[1].measurement_values, [49.0])
        self.assertEqual(run.results[3].measurement_values, [2.0])
        self.assertEqual(run.results[4].result, "PASS")
        self.assertAlmostEqual(run.results[4].measurement_values[0], 98.0)

    def test_write_serial_then_read_serial_round_trips(self):
        # READ_SERIAL reads 11 bytes by default, so the round trip is checked with
        # a serial of that length - a longer one needs an explicit length.
        mcp = FakeMCP()
        manager = FakeManager(mcp=mcp)
        run = run_program([
            "1,1,,GET_INFO,ProductSerial,,,STOP,,0,1,Serial,Get",
            '2,1,MCP:0x08,WRITE_SERIAL,[1],,,STOP,,0,1,Write,Write',
            "3,1,MCP:0x08,READ_SERIAL,,,,STOP,,0,1,Read,Read",
        ], manager, metadata={"ProductSerial": "TESTING0071"})
        self.assertEqual(run.results[1].result, "PASS")
        self.assertEqual(run.results[2].result, "PASS")
        self.assertEqual(run.results[2].response, "TESTING0071")

    def test_to_byte_payload_is_written_sequentially(self):
        mcp = FakeMCP(registers={(0x08, 0x00): 0})
        manager = FakeManager(mcp=mcp)
        run = run_program([
            '1,1,,TO_BYTE,"258,2,little,False",,,RUN,,0,1,Pack,Pack',
            '2,1,MCP:0x08,MCP_WRITE,"0x3E,[1],little",,,RUN,,0,1,Write,Write',
        ], manager)
        self.assertEqual(run.results[0].response, "0201")
        self.assertEqual(run.results[1].result, "PASS")
        self.assertEqual(mcp.registers[(0x08, 0x3E)], 0x02)
        self.assertEqual(mcp.registers[(0x08, 0x3F)], 0x01)

    def test_dependency_not_passed_fails_and_stops(self):
        manager = FakeManager(mcp=FakeMCP(registers={(0x08, 0x14): 1000}))
        run = run_program([
            '1,1,MCP:0x08,MCP_READ,"0x14,2,little",,,STOP,Cell_V,0.1,1,Cell 1,Read',
            "2,1,MCP:0x08,WRITE_SERIAL,TESTING,,1,STOP,,0,1,Write,Write",
        ], manager, limits_rows=["Cell_V,3000,3700"])
        self.assertEqual([r.step_number for r in run.results], [1])
        self.assertEqual(run.metadata["RunStatus"], "FAIL")

    def test_final_steps_run_after_a_failure_and_are_ignored(self):
        manager = FakeManager(
            mcp=FakeMCP(registers={(0x08, 0x14): 1000}),
            instruments={"PSU1": FakeInstrument()})
        run = run_program([
            '1,1,MCP:0x08,MCP_READ,"0x14,2,little",,,STOP,Cell_V,0.1,1,Cell 1,Read',
            "2,1,PSU1,WRITE,OUTPut OFF,,,FINAL,,0,1,PSU off,Teardown",
        ], manager, limits_rows=["Cell_V,3000,3700"])
        self.assertEqual([r.step_number for r in run.results], [1, 2])
        self.assertEqual(run.results[1].result, "PASS")
        self.assertEqual(run.metadata["RunStatus"], "FAIL")

    def test_query_uses_the_named_limit(self):
        instrument = FakeInstrument(responses=["48.5"])
        manager = FakeManager(instruments={"PSU1": instrument})
        run = run_program(
            ["1,1,PSU1,QUERY,:MEASure:VOLTage:DC?,Voltage:V,,STOP,Pack_V,0.1,1,Pack V,Read"],
            manager, limits_rows=["Pack_V,40,58"])
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(instrument.writes, [":MEASure:VOLTage:DC?"])

    def test_get_info_reads_the_run_metadata(self):
        manager = FakeManager(mcp=FakeMCP(registers={(0x08, 0x14): 3600}))
        run = run_program([
            "1,1,,GET_INFO,ProductSerial,,,STOP,,0,1,Serial,Get",
            "2,1,,GET_INFO,EmployeeID,,,STOP,,0,1,Employee,Get",
        ], manager, metadata={"ProductSerial": "ABC123", "EmployeeID": "LOCAL"})
        self.assertEqual(run.results[0].response, "ABC123")
        self.assertEqual(run.results[1].response, "LOCAL")


class LimitModelTests(unittest.TestCase):
    def test_interval_expression(self):
        from models import parse_interval
        self.assertEqual(parse_interval(">=40&<=58"), (40.0, 58.0))
        self.assertEqual(parse_interval("3 to 6"), (3.0, 6.0))

    def test_named_limit_resolution_ignores_case_and_punctuation(self):
        from models import resolve_limit_by_name
        limits = {"Cell_V": Limit(name="Cell_V", min=3000, max=3700)}
        self.assertIsNotNone(resolve_limit_by_name(limits, "cell v"))


if __name__ == "__main__":
    unittest.main()
