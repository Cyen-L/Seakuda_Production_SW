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
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dsp_sn  # noqa: E402
import loader  # noqa: E402
import paths  # noqa: E402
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


class FakeDsp(FakeMCP):
    """The DSP at 0x0B: holds one serial number and speaks the 0xB1 protocol.

    statuses are the 0xB3 answers before the default OK, so a test can make the
    DSP look busy while it writes its flash; store_error refuses every write,
    ignore_write answers OK without storing, report_different answers
    0x03 0x0E after replacing the number - what the bench board does - and
    commit_late keeps 0xB2 at 0 for the first reads after a write,
    flaky_length_reads answers 0xFFFF to the first 0xB2 reads.
    """

    def __init__(self, serial=None, statuses=(), store_error=0, ups_serial=None,
                 report_different=False, ignore_write=False, commit_late=False,
                 flaky_length_reads=0):
        super().__init__()
        self.serial = serial
        self.statuses = [bytes(status) for status in statuses]
        self.store_error = store_error
        self.ups_serial = ups_serial
        self.report_different = report_different
        self.ignore_write = ignore_write
        self.commit_late = commit_late
        self.flaky_length_reads = flaky_length_reads
        self.pending_reads = 0
        self.frames = []
        self.flags = []

    def read_bytes(self, unit, register, length, reg_bytes=1):
        if register == dsp_sn.CMD_SN_STATUS:
            return self.statuses.pop(0) if self.statuses else bytes([dsp_sn.ST_OK, 0])
        if register == dsp_sn.CMD_SN_LEN:
            if self.pending_reads:
                self.pending_reads -= 1
                return bytes([0, 0])
            if self.flaky_length_reads:
                self.flaky_length_reads -= 1
                return bytes([0xFF, 0xFF])
            return bytes([len(self.serial or ""), 0])
        if register >= dsp_sn.CMD_SN_CHAR0:
            index = 2 * (register - dsp_sn.CMD_SN_CHAR0)
            text = (self.serial or "")[index:index + 2].encode("ascii")
            return text.ljust(2, b"\x00")
        if register == dsp_sn.CMD_UPS_SN:
            seen = self.serial if self.ups_serial is None else self.ups_serial
            return (seen or "").encode("ascii")[:dsp_sn.UPS_SN_LEN].ljust(
                dsp_sn.UPS_SN_LEN, b"\x00")
        return None

    def write_bytes(self, unit, register, data):
        payload = bytes(data)
        self.frames.append(bytes([register]) + payload)
        flags, length = payload[0], payload[1]
        written = payload[2:2 + length].decode("ascii")
        self.flags.append(flags)
        if self.store_error:
            self.statuses.insert(0, bytes([dsp_sn.ST_ERROR, self.store_error]))
            return True
        if self.ignore_write:
            return True
        replaced_other = self.serial is not None and self.serial != written
        self.serial = written
        if self.commit_late:
            self.pending_reads = 2
        if self.report_different and replaced_other:
            self.statuses.insert(0, bytes([dsp_sn.ST_ERROR, dsp_sn.ERR_DIFFERENT_SN]))
        return True


class FakeInstrument:
    """A serial instrument that replays queued responses and records writes.

    chunks are bytes that arrive over time, one entry per read; stale is what was
    already sitting in the port before the step began.
    """

    def __init__(self, responses=(), chunks=(), stale=""):
        self.responses = list(responses)
        self.chunks = list(chunks)
        self.stale = stale
        self.writes = []
        self.raw_writes = []
        self.resets = 0

    def write(self, data):
        self.writes.append(data)

    def write_bytes(self, data):
        self.raw_writes.append(bytes(data))

    def read_available(self):
        if self.stale:
            text, self.stale = self.stale, ""
            return text
        return self.chunks.pop(0) if self.chunks else ""

    def reset_input_buffer(self):
        self.resets += 1
        self.stale = ""

    def read(self, n=256):
        return self.responses.pop(0) if self.responses else ""

    def query(self, data, delay=0.1):
        self.writes.append(data)
        return self.responses.pop(0) if self.responses else ""

    def read_ups_value(self, field_name, should_abort=None):
        return 42


class FakeRelay:
    """A relay board whose channels report back what was switched."""

    verify_readback = True
    lazy_per_step = False

    def __init__(self):
        self.channels = {}
        self.calls = []

    def set_channel(self, channel, on):
        self.calls.append((channel, on))
        self.channels[channel] = bool(on)

    def read_channel(self, channel):
        return self.channels.get(channel, False)

    def set_all(self, on):
        self.calls.append(("all", on))
        self.channels = {channel: bool(on) for channel in self.channels}


class StuckRelay(FakeRelay):
    """A board that ignores the command: TOGGLE must notice the read-back."""

    def set_channel(self, channel, on):
        self.calls.append((channel, on))


class FakeHint:
    """The dialog handle BUTTON_CHECK gets back; the runner closes it when done."""

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakePrompter:
    """Answers the operator's questions on the runner's behalf, and records them."""

    def __init__(self, confirm=True, input_text="0", visual_check=True, pauses=()):
        self.confirm_answer = confirm
        self.input_answer = input_text
        self.visual_answer = visual_check
        self.pauses = list(pauses)
        self.messages = []
        self.pause_messages = []
        # Not "hint": that is the method name, and an attribute would shadow it.
        self.last_hint = None

    def confirm(self, message):
        self.messages.append(("confirm", message))
        return self.confirm_answer

    def input_text(self, prompt):
        self.messages.append(("input", prompt))
        return self.input_answer

    def visual_check(self, image_path, prompt_text=None):
        self.messages.append(("visual_check", str(image_path), prompt_text))
        return self.visual_answer

    def button_check(self, images, durations):
        self.messages.append(("button_check", [str(image) for image in images],
                              list(durations)))
        self.last_hint = FakeHint()
        return self.last_hint

    def hint(self, message):
        self.messages.append(("hint", message))
        self.last_hint = FakeHint()
        return self.last_hint

    def gif_hint(self, gif_path):
        self.messages.append(("gif_hint", str(gif_path)))
        self.last_hint = FakeHint()
        return self.last_hint

    def pause_after_step(self, message):
        self.pause_messages.append(message)
        return self.pauses.pop(0) if self.pauses else "next"


class FakeManager:
    """A DeviceManager stand-in: one MCP (or fake DSP) plus named instruments."""

    def __init__(self, mcp=None, instruments=None, types=None):
        self.mcp = mcp or FakeMCP()
        self.instruments = instruments or {}
        self.types = dict(types or {})

    def get_adapter(self, token):
        if str(token).upper().startswith("MCP"):
            return self.mcp
        return self.instruments.get(token)

    def resolve_step_device_name(self, token):
        if str(token).upper().startswith("MCP"):
            return "MCP"
        return token if token in self.instruments else None

    def type_of(self, token):
        return self.types.get(token)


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


def run_program(rows, manager, limits_rows=None, metadata=None, prompter=None,
                pause_each_step=False, pause_from_step=1):
    """Write a program, run it to completion and return the finished TestRun."""
    steps_path, limits_path = write_program(rows, limits_rows)
    return run_program_file(steps_path, manager, limits_path, metadata, prompter,
                            pause_each_step, pause_from_step)


def run_program_file(steps_path, manager, limits_path=None, metadata=None,
                     prompter=None, pause_each_step=False, pause_from_step=1):
    """Run a step table that is already on disk."""
    steps, limits, _missing = loader.load_program(steps_path, limits_path)

    finished = []
    runner = TestRunner(
        device_manager=manager,
        log_fn=lambda *_args: None,
        on_step=lambda _result: None,
        on_progress=lambda *_args: None,
        on_finished=lambda run: finished.append(run),
        on_wait=lambda _message: None,
        prompter=prompter,
        pause_each_step=pause_each_step,
        pause_from_step=pause_from_step,
    )
    run_metadata = dict(metadata or {})
    # What station.py records: the step table the run came from. VISUAL_CHECK reads
    # its image folder from it.
    run_metadata.setdefault("TestStepFile", str(steps_path))
    test_run = TestRun(run_id="test", metadata=run_metadata,
                       start_time=datetime.datetime.now(), steps=steps)
    if runner.start(test_run, limits):
        deadline = time.time() + 30
        while not finished and time.time() < deadline:
            time.sleep(0.01)
    return finished[0] if finished else test_run


class LoaderTests(unittest.TestCase):
    """Refusals and ordering rules loader.load_program applies to a step table."""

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

    def test_a_contains_criterion_is_not_a_missing_limit(self):
        """'*={ProductSerial}' is a text criterion, not a limit name to look up."""
        steps_path, limits_path = write_program(
            ["1,1,LCD,QUERY,READ_SN,,,STOP,*={ProductSerial},0.1,1,Read,Read"],
            limits_rows=["Cell_V,1,2"])
        _steps, _limits, missing = loader.load_program(steps_path, limits_path)
        self.assertEqual(missing, [])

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
    """Step execution through TestRunner: limits, dependencies, FINAL steps, query."""

    def test_named_limit_decides_pass_and_fail(self):
        manager = FakeManager(mcp=FakeMCP(registers={(0x08, 0x14): 3600}))
        run = run_program(
            ['1,1,MCP:0x08,MCP_READ,"0x14,2,little",Voltage:mV,,STOP,Cell_V,0.1,1,Cell 1,Read'],
            manager, limits_rows=["Cell_V,3000,3700"])
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].measurement_values, [3600])
        self.assertEqual(run.results[0].lower_limits, [3000])
        self.assertEqual(run.metadata["RunStatus"], "PASS")

    def test_mcp_read_dsp_judges_only_the_second_reading(self):
        """The first reading is discarded; the one after the settle time is judged."""

        class SequencedMCP(FakeMCP):
            """Returns one queued register value per read, in order."""

            def __init__(self, values):
                super().__init__()
                self.values = list(values)
                self.reads = []

            def read_register(self, unit, register, length, reg_bytes=1,
                              byte_order="little"):
                self.reads.append((unit, register))
                return self.values.pop(0)

        mcp = SequencedMCP([1000, 3600])
        manager = FakeManager(mcp=mcp)
        with mock.patch.object(TestRunner, "MCP_READ_DSP_SETTLE_SEC", 0):
            run = run_program(
                ['1,1,MCP:0x08,MCP_READ_DSP,"0x14,2,little",Voltage:mV,,STOP,Cell_V,'
                 '0.1,1,Cell 1,Read'],
                manager, limits_rows=["Cell_V,3000,3700"])
        self.assertEqual(len(mcp.reads), 2)
        self.assertEqual(run.results[0].response, "3600")
        self.assertEqual(run.results[0].measurement_values, [3600])
        self.assertEqual(run.results[0].result, "PASS")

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


class WriteOtpTests(unittest.TestCase):
    """WRITE_OTP runs the OTP check (0x00A0) and then the OTP write (0x00A1)."""

    def _registers(self, status=0x80):
        """Register set for a chip whose OTP length is the 3-byte minimum and status is `status`."""
        # 0x61 counts the 4-byte overhead, so 7 is the 3-byte minimum of data.
        return {(0x08, 0x61): 7, (0x08, 0x40): status}

    def test_it_runs_the_check_then_the_write(self):
        mcp = FakeMCP(registers=self._registers())
        run = run_program([
            "1,1,MCP:0x08,WRITE_OTP,,,,STOP,,0,1,OTP,Write",
        ], FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, "0x80")
        # The subcommand registers still hold the write, so the check ran first.
        self.assertEqual(mcp.registers[(0x08, 0x3E)], 0xA1)
        self.assertEqual(mcp.registers[(0x08, 0x3F)], 0x00)

    def test_a_failed_check_stops_before_the_write(self):
        mcp = FakeMCP(registers=self._registers(status=0x20))
        run = run_program([
            "1,1,MCP:0x08,WRITE_OTP,,,,STOP,,0,1,OTP,Write",
        ], FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("pre-check failed: status=0x20 (LOCKED)", run.results[0].info)
        self.assertEqual(mcp.registers[(0x08, 0x3E)], 0xA0)

    def test_a_chip_that_never_finishes_times_out(self):
        class BusyMCP(FakeMCP):
            """A chip whose subcommand register never leaves the busy value 0xAA."""

            def read_register(self, unit, register, length, reg_bytes=1, byte_order='little'):
                if register in (0x3E, 0x3F):
                    return 0xAA
                return super().read_register(unit, register, length, reg_bytes, byte_order)

        run = run_program([
            "1,1,MCP:0x08,WRITE_OTP,,,,STOP,,0,1,OTP,Write",
        ], FakeManager(mcp=BusyMCP(registers=self._registers())))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("subcommand 0x00A0 did not complete in time", run.results[0].info)

    def test_it_needs_the_chip_address(self):
        run = run_program([
            "1,1,,WRITE_OTP,,,,STOP,,0,1,OTP,Write",
        ], FakeManager(mcp=FakeMCP()))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("WRITE_OTP requires Device='MCP:0x..'", run.results[0].info)


class ReadSerialCriteriaTests(unittest.TestCase):
    """A READ_SERIAL row with a PassCriteria is judged, not silently passed."""

    def test_the_read_back_must_match_the_scanned_serial(self):
        manager = FakeManager(mcp=FakeMCP())
        run = run_program([
            "1,1,,GET_INFO,ProductSerial,,,STOP,,0,1,Serial,Get",
            "2,1,MCP:0x08,WRITE_SERIAL,[1],,,STOP,,0,1,Write,Write",
            "3,1,MCP:0x08,READ_SERIAL,,,,STOP,=={ProductSerial},0,1,Read,Read",
        ], manager, metadata={"ProductSerial": "TESTING0071"})
        self.assertEqual(run.results[1].result, "PASS")
        self.assertEqual(run.results[2].result, "PASS")
        self.assertEqual(run.results[2].response, "TESTING0071")

    def test_a_different_read_back_fails(self):
        manager = FakeManager(mcp=FakeMCP())
        run = run_program([
            "1,1,MCP:0x08,WRITE_SERIAL,TESTING0099,,,STOP,,0,1,Write,Write",
            "2,1,MCP:0x08,READ_SERIAL,,,,STOP,=={ProductSerial},0,1,Read,Read",
        ], manager, metadata={"ProductSerial": "TESTING0071"})
        self.assertEqual(run.results[1].result, "FAIL")
        self.assertIn("TESTING0099", run.results[1].info)

    def test_a_contains_criterion_still_works(self):
        manager = FakeManager(mcp=FakeMCP())
        run = run_program([
            "1,1,MCP:0x08,WRITE_SERIAL,TESTING0099,,,STOP,,0,1,Write,Write",
            "2,1,MCP:0x08,READ_SERIAL,,,,STOP,*={ProductSerial},0,1,Read,Read",
        ], manager, metadata={"ProductSerial": "TESTING"})
        self.assertEqual(run.results[1].result, "PASS")


class DspSerialNumberTests(unittest.TestCase):
    """DSP_WRITE_SERIAL / DSP_READ_SERIAL drive the DSP at 0x0B, not a TI gauge."""

    def test_write_then_read_round_trips(self):
        dsp = FakeDsp()
        run = run_program([
            "1,1,,GET_INFO,ProductSerial,,,STOP,,0,1,Serial,Get",
            "2,1,MCP:0xb,DSP_WRITE_SERIAL,[1],,,STOP,,0,1,Write,Write",
            "3,1,MCP:0xb,DSP_READ_SERIAL,,,,STOP,=={ProductSerial},0,1,Read,Read",
        ], FakeManager(mcp=dsp), metadata={"ProductSerial": "16126090009"})
        self.assertEqual(run.results[1].result, "PASS")
        self.assertEqual(run.results[2].result, "PASS")
        self.assertEqual(dsp.serial, "16126090009")
        self.assertEqual(run.results[2].response, "16126090009")

    def test_a_blank_part_gets_flags_zero_and_a_crc8(self):
        dsp = FakeDsp()
        run = run_program(
            ["1,1,MCP:0xb,DSP_WRITE_SERIAL,16126090009,,,STOP,,0,1,Write,Write"],
            FakeManager(mcp=dsp))
        self.assertEqual(run.results[0].result, "PASS")
        frame = dsp.frames[0]
        self.assertEqual(frame[0], dsp_sn.CMD_WRITE_SN)
        self.assertEqual(frame[1], 0x00)          # nothing stored: no replace flag
        self.assertEqual(frame[2], 11)
        self.assertEqual(frame[3:-1], b"16126090009")
        self.assertEqual(frame[-1], dsp_sn.crc8(frame[:-1]))

    def test_a_stored_serial_is_replaced_and_reported(self):
        dsp = FakeDsp(serial="OLD00000000")
        run = run_program(
            ["1,1,MCP:0xb,DSP_WRITE_SERIAL,NEW00000000,,,STOP,,0,1,Write,Write"],
            FakeManager(mcp=dsp))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(dsp.serial, "NEW00000000")
        self.assertEqual(dsp.flags, [0x01])       # the protocol's replace flag
        self.assertIn("replaced 'OLD00000000'", run.results[0].info)

    def test_a_busy_flash_is_polled_until_ok(self):
        dsp = FakeDsp(statuses=[bytes([dsp_sn.ST_BUSY, 0])] * 3)
        run = run_program(
            ["1,1,MCP:0xb,DSP_WRITE_SERIAL,16126090009,,,STOP,,0,1,Write,Write"],
            FakeManager(mcp=dsp))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(dsp.serial, "16126090009")

    def test_a_dsp_that_answers_a_different_serial_but_stores_it_passes(self):
        """The bench board replaces the number and answers 0x03 0x0E anyway."""
        dsp = FakeDsp(serial="OLD00000000", report_different=True)
        run = run_program(
            ["1,1,MCP:0xb,DSP_WRITE_SERIAL,NEW00000000,,,STOP,,0,1,Write,Write"],
            FakeManager(mcp=dsp))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(dsp.serial, "NEW00000000")
        self.assertIn("replaced 'OLD00000000'", run.results[0].info)

    def test_a_write_the_dsp_does_not_keep_fails(self):
        dsp = FakeDsp(ignore_write=True)
        run = run_program(
            ["1,1,MCP:0xb,DSP_WRITE_SERIAL,16126090009,,,STOP,,0,1,Write,Write"],
            FakeManager(mcp=dsp))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("read back nothing after", run.results[0].info)

    def test_a_slow_commit_is_waited_for(self):
        """0xB3 says OK while 0xB2 still reads 0 for a moment: not a failure."""
        dsp = FakeDsp(commit_late=True)
        run = run_program(
            ["1,1,MCP:0xb,DSP_WRITE_SERIAL,16126090009,,,STOP,,0,1,Write,Write"],
            FakeManager(mcp=dsp))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(dsp.serial, "16126090009")

    def test_a_flash_error_is_reported_with_its_meaning(self):
        dsp = FakeDsp(store_error=6)
        run = run_program(
            ["1,1,MCP:0xb,DSP_WRITE_SERIAL,16126090009,,,STOP,,0,1,Write,Write"],
            FakeManager(mcp=dsp))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("flash error", run.results[0].info)

    def test_a_stale_ups_view_is_reported_but_still_passes(self):
        dsp = FakeDsp(ups_serial="SOMETHING ELSE")
        run = run_program(
            ["1,1,MCP:0xb,DSP_WRITE_SERIAL,16126090009,,,STOP,,0,1,Write,Write"],
            FakeManager(mcp=dsp))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(dsp.serial, "16126090009")
        self.assertIn("0x1C shows 'SOMETHING ELSE'", run.results[0].info)

    def test_a_serial_longer_than_32_characters_is_refused(self):
        dsp = FakeDsp()
        run = run_program(
            [f"1,1,MCP:0xb,DSP_WRITE_SERIAL,{'A' * 33},,,STOP,,0,1,Write,Write"],
            FakeManager(mcp=dsp))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("1-32 characters", run.results[0].info)
        self.assertEqual(dsp.frames, [])

    def test_an_empty_serial_fails_before_anything_is_sent(self):
        dsp = FakeDsp()
        run = run_program([
            "1,1,,GET_INFO,ProductSerial,,,STOP,,0,1,Serial,Get",
            "2,1,MCP:0xb,DSP_WRITE_SERIAL,[1],,,STOP,,0,1,Write,Write",
        ], FakeManager(mcp=dsp), metadata={"ProductSerial": ""})
        self.assertEqual(run.results[1].result, "FAIL")
        self.assertIn("non-empty serial value", run.results[1].info)
        self.assertEqual(dsp.frames, [])

    def test_read_without_a_stored_serial_fails(self):
        run = run_program(
            ["1,1,MCP:0xb,DSP_READ_SERIAL,,,,STOP,,0,1,Read,Read"],
            FakeManager(mcp=FakeDsp()))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("no serial number is stored", run.results[0].info)

    def test_a_garbled_length_read_is_retried(self):
        """A single 0xFFFF from 0xB2 is the DSP being busy, not a blank part."""
        dsp = FakeDsp(serial="905021999999999000199", flaky_length_reads=3)
        run = run_program(
            ["1,1,MCP:0xb,DSP_READ_SERIAL,,,,STOP,,0,1,Read,Read"],
            FakeManager(mcp=dsp))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, "905021999999999000199")

    def test_read_after_a_write_survives_a_garbled_first_read(self):
        dsp = FakeDsp(flaky_length_reads=2)
        run = run_program([
            "1,1,MCP:0xb,DSP_WRITE_SERIAL,16126090009,,,STOP,,0,1,Write,Write",
            "2,1,MCP:0xb,DSP_READ_SERIAL,,,,STOP,,0,1,Read,Read",
        ], FakeManager(mcp=dsp))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[1].result, "PASS")
        self.assertEqual(run.results[1].response, "16126090009")

    def test_the_read_back_is_judged_by_the_pass_criteria(self):
        run = run_program(
            ["1,1,MCP:0xb,DSP_READ_SERIAL,,,,STOP,=={ProductSerial},0,1,Read,Read"],
            FakeManager(mcp=FakeDsp(serial="16126090009")),
            metadata={"ProductSerial": "16126090001"})
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("16126090009", run.results[0].info)

    def test_a_ti_gauge_address_is_refused(self):
        run = run_program(
            ["1,1,MCP:0x55,DSP_WRITE_SERIAL,16126090009,,,STOP,,0,1,Write,Write"],
            FakeManager(mcp=FakeDsp()))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("writes the DSP at 0x0B, not 0x55", run.results[0].info)


class DspSerialNumberProtocolTests(unittest.TestCase):
    """The pure helpers of the DSP serial-number protocol (CRC and text check)."""

    def test_crc8_matches_the_standard_check_value(self):
        self.assertEqual(dsp_sn.crc8(b"123456789"), 0xF4)

    def test_check_serial_text_accepts_printable_ascii_only(self):
        self.assertEqual(dsp_sn.check_serial_text(" 16126090009 ")[0], "16126090009")
        with self.assertRaises(dsp_sn.SerialNumberError):
            dsp_sn.check_serial_text("SN\x07")
        with self.assertRaises(dsp_sn.SerialNumberError):
            dsp_sn.check_serial_text("")


class OperatorStepTests(unittest.TestCase):
    """The steps that stop and wait for a person - and the relay box."""

    def test_operator_and_relay_actions_load(self):
        steps_path, _ = write_program([
            '1,1,,CONFIRM,"Is it seated?",,,RUN,,0,1,,',
            "2,1,,INPUT,Gap,,,RUN,,0,1,,",
            "3,1,,VISUAL_CHECK,LCD_Polarity,,,RUN,,0,1,,",
            '4,1,RLB,TOGGLE,"1,ON",,,RUN,,0,1,,',
            "5,1,LCD,BUTTON_CHECK,xaaUy,,,RUN,,0,1,,",
            "6,1,,WAIT_DEVICE,1027:24577,,,RUN,,0,1,,",
        ])
        steps, _limits, _missing = loader.load_program(steps_path, None)
        self.assertEqual([s.action for s in steps],
                         ["CONFIRM", "INPUT", "VISUAL_CHECK", "TOGGLE", "BUTTON_CHECK",
                          "WAIT_DEVICE"])

    def test_confirm_passes_when_the_operator_accepts(self):
        prompter = FakePrompter(confirm=True)
        run = run_program(
            ["1,1,,CONFIRM,Sample is seated?,,,STOP,,0,1,Seat,Check"],
            FakeManager(), prompter=prompter)
        self.assertEqual(prompter.messages, [("confirm", "Sample is seated?")])
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.metadata["RunStatus"], "PASS")

    def test_confirm_fails_when_the_operator_cancels(self):
        prompter = FakePrompter(confirm=False)
        run = run_program(
            ["1,1,,CONFIRM,Sample is seated?,,,STOP,,0,1,Seat,Check"],
            FakeManager(), prompter=prompter)
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertEqual(run.metadata["RunStatus"], "FAIL")

    def test_confirm_message_names_an_earlier_measurement(self):
        manager = FakeManager(mcp=FakeMCP(registers={(0x08, 0x14): 3600}))
        prompter = FakePrompter(confirm=True)
        run_program([
            '1,1,MCP:0x08,MCP_READ,"0x14,2,little",Voltage:mV,,RUN,,0.1,1,Cell 1,Read',
            "2,1,,CONFIRM,Cell is [1]mV - does the label match?,,,STOP,,0,1,Label,Check",
        ], manager, prompter=prompter)
        self.assertEqual(prompter.messages[0][1],
                         "Cell is 3600.0mV - does the label match?")

    def test_input_value_is_judged_by_a_named_limit(self):
        prompter = FakePrompter(input_text="12.4")
        run = run_program(
            ["1,1,,INPUT,Measure the fixture gap,,,STOP,Gap_mm,0,1,Gap,Type it"],
            FakeManager(), limits_rows=["Gap_mm,12,13"], prompter=prompter)
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, "12.4")
        self.assertEqual(run.results[0].measurement_values, [12.4])

    def test_cancelled_input_fails_the_step(self):
        prompter = FakePrompter(input_text=None)
        run = run_program(
            ["1,1,,INPUT,Measure the fixture gap,,,STOP,,0,1,Gap,Type it"],
            FakeManager(), prompter=prompter)
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("cancelled", run.results[0].info)

    def _visual_program(self, command="LCD_Polarity", image_name="LCD_Polarity.png"):
        """A one-step VISUAL_CHECK program with the picture in the program's own folder."""
        steps_path, limits_path = write_program(
            [f'1,1,,VISUAL_CHECK,"{command}",,,STOP,,0,1,LCD,Look at it'])
        image_folder = os.path.join(os.path.dirname(steps_path), "program")
        os.makedirs(image_folder, exist_ok=True)
        if image_name:
            open(os.path.join(image_folder, image_name), "wb").close()
        return steps_path, limits_path

    def test_visual_check_shows_the_picture_beside_the_step_table(self):
        steps_path, limits_path = self._visual_program()
        prompter = FakePrompter(visual_check=True)
        run = run_program_file(steps_path, FakeManager(), limits_path, prompter=prompter)
        self.assertEqual(run.results[0].result, "PASS")
        self.assertTrue(prompter.messages[0][1].endswith("LCD_Polarity.png"))
        self.assertIsNone(prompter.messages[0][2], "no prompt text given")

    def test_visual_check_takes_the_text_after_the_image_name(self):
        steps_path, limits_path = self._visual_program(
            command="LCD_Polarity,Please plug in the charger")
        prompter = FakePrompter(visual_check=True)
        run = run_program_file(steps_path, FakeManager(), limits_path, prompter=prompter)
        self.assertEqual(run.results[0].result, "PASS")
        self.assertTrue(prompter.messages[0][1].endswith("LCD_Polarity.png"))
        self.assertEqual(prompter.messages[0][2], "Please plug in the charger")

    def test_visual_check_finds_a_gif_beside_the_step_table(self):
        steps_path, limits_path = self._visual_program(
            command="plug_in", image_name="plug_in.gif")
        prompter = FakePrompter(visual_check=True)
        run = run_program_file(steps_path, FakeManager(), limits_path, prompter=prompter)
        self.assertEqual(run.results[0].result, "PASS")
        self.assertTrue(prompter.messages[0][1].endswith("plug_in.gif"))

    def test_visual_check_fails_when_the_operator_fails_it(self):
        steps_path, limits_path = self._visual_program()
        run = run_program_file(steps_path, FakeManager(), limits_path,
                               prompter=FakePrompter(visual_check=False))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertEqual(run.metadata["RunStatus"], "FAIL")

    def test_missing_visual_check_picture_fails_the_step(self):
        steps_path, limits_path = self._visual_program(image_name=None)
        prompter = FakePrompter()
        run = run_program_file(steps_path, FakeManager(), limits_path, prompter=prompter)
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("image not found", run.results[0].info)
        self.assertEqual(prompter.messages, [])

    def test_toggle_switches_the_relay_and_checks_the_readback(self):
        relay = FakeRelay()
        run = run_program(['1,1,RLB,TOGGLE,"3,ON",,,RUN,,0.1,1,Relay,Switch'],
                          FakeManager(instruments={"RLB": relay}))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(relay.calls, [(3, True)])
        self.assertEqual(run.results[0].response, "True")

    def test_toggle_all_is_one_command(self):
        relay = FakeRelay()
        run = run_program(['1,1,RLB,TOGGLE,"all,OFF",,,RUN,,0.1,1,Relay,Switch'],
                          FakeManager(instruments={"RLB": relay}))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(relay.calls, [("all", False)])

    def test_toggle_fails_when_the_board_does_not_switch(self):
        run = run_program(['1,1,RLB,TOGGLE,"3,ON",,,RUN,,0.1,1,Relay,Switch'],
                          FakeManager(instruments={"RLB": StuckRelay()}))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("did not switch", run.results[0].info)

    def test_debug_pause_can_stop_the_run(self):
        prompter = FakePrompter(pauses=["stop"])
        run = run_program([
            "1,1,,SLEEP,0.01,,,RUN,,0,1,Wait,Wait",
            "2,1,,SLEEP,0.01,,,RUN,,0,1,Wait,Wait",
        ], FakeManager(), prompter=prompter, pause_each_step=True)
        self.assertEqual([r.step_number for r in run.results], [1])
        self.assertEqual(run.metadata["RunStatus"], "ABORTED")

    def test_debug_pause_can_be_switched_off_for_the_rest_of_the_run(self):
        prompter = FakePrompter(pauses=["continue"])
        run = run_program([
            "1,1,,SLEEP,0.01,,,RUN,,0,1,Wait,Wait",
            "2,1,,SLEEP,0.01,,,RUN,,0,1,Wait,Wait",
        ], FakeManager(), prompter=prompter, pause_each_step=True)
        self.assertEqual(run.metadata["RunStatus"], "PASS")
        self.assertEqual(len(prompter.pause_messages), 1)

    def test_debug_pause_from_step_holds_only_at_and_after_that_step(self):
        prompter = FakePrompter(pauses=["next", "next"])
        run = run_program([
            "1,1,,SLEEP,0.01,,,RUN,,0,1,Wait,Wait",
            "2,1,,SLEEP,0.01,,,RUN,,0,1,Wait,Wait",
            "3,1,,SLEEP,0.01,,,RUN,,0,1,Wait,Wait",
        ], FakeManager(), prompter=prompter, pause_each_step=True,
            pause_from_step=2)
        self.assertEqual(run.metadata["RunStatus"], "PASS")
        self.assertEqual(len(prompter.pause_messages), 2)
        self.assertIn("Step 2", prompter.pause_messages[0])
        self.assertIn("Step 3", prompter.pause_messages[1])


class HexFrameTests(unittest.TestCase):
    """HEX2BYTE builds a binary frame; WRITE sends it byte for byte."""

    # The 62-byte UPS packet the LCD panel is fed during its own test.
    FRAME = ("00 00 00 00 01 00 00 00 00 00 00 00 00 00 00 00 "
             "E8 03 00 00 01 00 0E 00 00 00 00 00 00 00 00 00 "
             "00 00 00 00 00 00 00 00 00 00 00 00 01 00 00 00 "
             "3C 00 00 00 00 00 00 00 00 00 00 00 A0 00")

    def test_hex2byte_makes_the_bytes_the_frame_was_copied_from(self):
        run = run_program([f"1,1,,HEX2BYTE,{self.FRAME},,,RUN,,0,1,Frame,Build"],
                          FakeManager(instruments={"LCD": FakeInstrument()}))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, self.FRAME.replace(" ", ""))
        self.assertEqual(len(run.results[0].metadata["byte_payload"]["bytes"]), 62)

    def test_hex2byte_needs_no_device(self):
        """It only builds bytes, so the Device column stays empty - as typed in the table."""
        steps_path, _ = write_program([
            f"1,1,,HEX2BYTE,{self.FRAME},,,RUN,,0,1,Frame,Build",
            "2,1,LCD,WRITE,[1],,,RUN,,0,1,Frame,Send",
        ])
        steps, _limits, _missing = loader.load_program(steps_path, None)

        self.assertEqual(steps[0].device, "")
        self.assertEqual(loader.device_tokens(steps), ["LCD"])

    def test_write_sends_the_bytes_and_not_the_text(self):
        lcd = FakeInstrument()
        run = run_program([
            f"1,1,,HEX2BYTE,{self.FRAME},,,RUN,,0,1,Frame,Build",
            "2,1,LCD,WRITE,[1],,,RUN,,0,1,Frame,Send",
        ], FakeManager(instruments={"LCD": lcd}))

        self.assertEqual(run.results[1].result, "PASS")
        self.assertEqual(lcd.writes, [], "a binary frame must not go out as text")
        self.assertEqual(lcd.raw_writes, [bytes.fromhex(self.FRAME)])
        self.assertEqual(len(lcd.raw_writes[0]), 62)
        self.assertEqual(lcd.raw_writes[0][0], 0x00)

    def test_a_plain_write_is_still_sent_as_text(self):
        """'12' in the LCD's own table is a decimal control value, not 0x12."""
        lcd = FakeInstrument()
        run = run_program(["1,1,LCD,WRITE,12,,,RUN,,0,1,Control,Send"],
                          FakeManager(instruments={"LCD": lcd}))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(lcd.writes, ["12"])
        self.assertEqual(lcd.raw_writes, [])

    def test_hex2byte_accepts_0x_prefixes(self):
        run = run_program(["1,1,,HEX2BYTE,0x00 0x01 0xA0,,,RUN,,0,1,Frame,Build"],
                          FakeManager(instruments={"LCD": FakeInstrument()}))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, "0001A0")

    def test_an_odd_number_of_digits_is_refused(self):
        run = run_program(["1,1,,HEX2BYTE,00 1,,,RUN,,0,1,Frame,Build"],
                          FakeManager(instruments={"LCD": FakeInstrument()}))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("even number", run.results[0].info)

    def test_hex_that_is_not_hex_is_refused(self):
        run = run_program(["1,1,,HEX2BYTE,ZZ 00,,,RUN,,0,1,Frame,Build"],
                          FakeManager(instruments={"LCD": FakeInstrument()}))
        self.assertEqual(run.results[0].result, "FAIL")

    def test_writing_a_reference_that_has_no_bytes_fails(self):
        run = run_program([
            "1,1,,GET_INFO,ProductSerial,,,RUN,,0,1,Serial,Get",
            "2,1,LCD,WRITE,[1],,,RUN,,0,1,Frame,Send",
        ], FakeManager(instruments={"LCD": FakeInstrument()}),
            metadata={"ProductSerial": "ABC"})
        self.assertEqual(run.results[1].result, "FAIL")
        self.assertIn("not a byte-producing", run.results[1].info)


class RunPlaceholderTests(unittest.TestCase):
    """A WRITE command carries the run's own fields: 'SN:{ProductSerial}'."""

    def test_the_scanned_serial_goes_out_inside_the_command(self):
        lcd = FakeInstrument()
        run = run_program(
            ["1,1,LCD,WRITE,SN:{ProductSerial},,,STOP,,0,1,Send serial,Write"],
            FakeManager(instruments={"LCD": lcd}),
            metadata={"ProductSerial": "123456789"})

        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(lcd.writes, ["SN:123456789"])
        self.assertEqual(lcd.raw_writes, [])
        self.assertIn("SN:123456789", run.results[0].info)

    def test_the_name_is_matched_like_get_info(self):
        lcd = FakeInstrument()
        run_program(
            ["1,1,LCD,WRITE,SN:{Product Serial},,,STOP,,0,1,Send serial,Write"],
            FakeManager(instruments={"LCD": lcd}),
            metadata={"ProductSerial": "123456789"})

        self.assertEqual(lcd.writes, ["SN:123456789"])

    def test_an_unknown_name_is_sent_as_written(self):
        lcd = FakeInstrument()
        run_program(
            ["1,1,LCD,WRITE,SN:{NotAField},,,STOP,,0,1,Send serial,Write"],
            FakeManager(instruments={"LCD": lcd}),
            metadata={"ProductSerial": "123456789"})

        self.assertEqual(lcd.writes, ["SN:{NotAField}"])

    def test_an_empty_field_leaves_the_placeholder_alone(self):
        lcd = FakeInstrument()
        run_program(
            ["1,1,LCD,WRITE,SN:{ProductSerial},,,STOP,,0,1,Send serial,Write"],
            FakeManager(instruments={"LCD": lcd}))

        self.assertEqual(lcd.writes, ["SN:{ProductSerial}"])


class PassCriteriaStringTests(unittest.TestCase):
    """READ/QUERY responses judged by text: '==' equals, '*=' contains."""

    def test_contains_accepts_the_scanned_serial(self):
        lcd = FakeInstrument(responses=["SN:123456789"])
        run = run_program(
            ["1,1,LCD,QUERY,READ_SN,,,STOP,*={ProductSerial},0,1,Read serial,Read"],
            FakeManager(instruments={"LCD": lcd}),
            metadata={"ProductSerial": "123456789"})

        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, "SN:123456789")
        self.assertIn("contains '123456789'", run.results[0].info)

    def test_contains_rejects_a_different_serial(self):
        lcd = FakeInstrument(responses=["SN:999999999"])
        run = run_program(
            ["1,1,LCD,QUERY,READ_SN,,,STOP,*={ProductSerial},0,1,Read serial,Read"],
            FakeManager(instruments={"LCD": lcd}),
            metadata={"ProductSerial": "123456789"})

        self.assertEqual(run.results[0].result, "FAIL")

    def test_equals_still_needs_the_whole_field(self):
        lcd = FakeInstrument(responses=["SN:123456789", "SN:123456789"])
        run = run_program([
            "1,1,LCD,QUERY,READ_SN,,,STOP,==SN:{ProductSerial},0,1,Read serial,Read",
            "2,1,LCD,QUERY,READ_SN,,,STOP,=={ProductSerial},0,1,Read serial,Read",
        ], FakeManager(instruments={"LCD": lcd}),
            metadata={"ProductSerial": "123456789"})

        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[1].result, "FAIL")

    def test_the_two_operators_can_share_a_response(self):
        lcd = FakeInstrument(responses=["SN:123456789,OK"])
        run = run_program(
            ['1,1,LCD,QUERY,READ_SN,,,STOP,"*={ProductSerial},==OK",0,1,Read serial,Read'],
            FakeManager(instruments={"LCD": lcd}),
            metadata={"ProductSerial": "123456789"})

        self.assertEqual(run.results[0].result, "PASS")

    def test_an_unknown_placeholder_is_compared_as_written(self):
        lcd = FakeInstrument(responses=["SN:123456789"])
        run = run_program(
            ["1,1,LCD,QUERY,READ_SN,,,STOP,*={NotAField},0,1,Read serial,Read"],
            FakeManager(instruments={"LCD": lcd}),
            metadata={"ProductSerial": "123456789"})

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("contains '{NotAField}'", run.results[0].info)


class ButtonCheckTests(unittest.TestCase):
    """BUTTON_CHECK blinks the button picture and waits for the board's marker.

    A marker written x01U in the Command column is byte 0x01 followed by "U": xNN is
    how a byte that cannot go into the CSV as text is spelled, so 0x01 0x55 is what
    the board sends and what arrives decoded.
    """

    def program(self, command="x01U;5", images=("press_button_1", "press_button_2")):
        """A one-step LCD program, with the pictures its hint blinks beside it."""
        steps_path, limits_path = write_program(
            [f"1,1,LCD,BUTTON_CHECK,{command},,,RUN,,0,1,Press,"
             "Firmware reports the press"])
        for name in images:
            open(os.path.join(os.path.dirname(steps_path), name + ".png"), "wb").close()
        return steps_path, limits_path

    def test_it_blinks_the_button_and_stops_at_the_marker(self):
        steps_path, limits_path = self.program()
        lcd = FakeInstrument(chunks=["waiting\r\n", "\x01U\r\n"])
        prompter = FakePrompter()

        run = run_program_file(steps_path, FakeManager(instruments={"LCD": lcd}),
                               limits_path, prompter=prompter)

        self.assertEqual(run.results[0].result, "PASS")
        kind, images, durations = prompter.messages[0]
        self.assertEqual(kind, "button_check")
        self.assertEqual([os.path.basename(image) for image in images],
                         ["press_button_1.png", "press_button_2.png"])
        self.assertEqual(durations, [1.0, 0.5])
        self.assertTrue(prompter.last_hint.closed, "the hint must come down when it ends")
        self.assertIn("\x01U", run.results[0].response)

    def test_it_never_writes_to_the_port(self):
        """A command mid-stream would spoil the output being watched."""
        steps_path, limits_path = self.program()
        lcd = FakeInstrument(chunks=["\x01U"])

        run_program_file(steps_path, FakeManager(instruments={"LCD": lcd}),
                         limits_path, prompter=FakePrompter())

        self.assertEqual(lcd.writes, [])
        self.assertEqual(lcd.raw_writes, [])

    def test_the_marker_split_across_reads_is_still_found(self):
        steps_path, limits_path = self.program()
        lcd = FakeInstrument(chunks=["\x01", "", "U"])

        run = run_program_file(steps_path, FakeManager(instruments={"LCD": lcd}),
                               limits_path, prompter=FakePrompter())

        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, "\x01U")

    def test_output_already_in_the_buffer_is_dropped_first(self):
        """A marker left by an earlier press must not be read as this press."""
        steps_path, limits_path = self.program("PRESSED;5")
        lcd = FakeInstrument(stale="PRESSED\r\n", chunks=["PRESSED"])

        run = run_program_file(steps_path, FakeManager(instruments={"LCD": lcd}),
                               limits_path, prompter=FakePrompter())

        self.assertEqual(lcd.resets, 1, "the buffer must be cleared before waiting")
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, "PRESSED")

    def test_the_hint_comes_down_when_the_marker_never_comes(self):
        steps_path, limits_path = self.program("x01U;0.2")
        lcd = FakeInstrument(chunks=["still waiting\r\n"])
        prompter = FakePrompter()

        run = run_program_file(steps_path, FakeManager(instruments={"LCD": lcd}),
                               limits_path, prompter=prompter)

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("timeout", run.results[0].info)
        self.assertTrue(prompter.last_hint.closed, "a failed wait must not leave it up")

    def test_a_missing_button_picture_fails_before_the_hint_shows(self):
        steps_path, limits_path = self.program(images=())
        prompter = FakePrompter()

        run = run_program_file(steps_path, FakeManager(instruments={"LCD": FakeInstrument()}),
                               limits_path, prompter=prompter)

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("image not found", run.results[0].info)
        self.assertEqual(prompter.messages, [], "nothing to blink, so nothing shown")

    def test_a_marker_may_contain_a_comma(self):
        steps_path, limits_path = self.program("a,b")
        lcd = FakeInstrument(chunks=["ready:a,b\r\n"])

        run = run_program_file(steps_path, FakeManager(instruments={"LCD": lcd}),
                               limits_path, prompter=FakePrompter())

        self.assertEqual(run.results[0].result, "PASS")
        self.assertIn("a,b", run.results[0].response)

    def test_an_empty_marker_is_refused(self):
        steps_path, limits_path = self.program("")

        run = run_program_file(steps_path, FakeManager(instruments={"LCD": FakeInstrument()}),
                               limits_path, prompter=FakePrompter())

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("marker", run.results[0].info)


class WaitUpsGifHintTests(unittest.TestCase):
    """WAIT_UPS can loop a GIF beside its step table while it polls the UPS field."""

    def program(self, command, gif="wait_soc"):
        """A one-step WAIT_UPS program; `gif` names the GIF to place beside it."""
        steps_path, limits_path = write_program(
            [f'1,1,UPS,WAIT_UPS,"{command}",SOC:%,,RUN,SOC,0.1,1,Waited,Wait'],
            limits_rows=["SOC,10,100"])
        if gif:
            open(os.path.join(os.path.dirname(steps_path), gif + ".gif"), "wb").close()
        return steps_path, limits_path

    def run_program(self, steps_path, limits_path, prompter):
        """Run the program against a fake UPS with `prompter` as the operator stand-in."""
        return run_program_file(
            steps_path, FakeManager(instruments={"UPS": FakeInstrument()}),
            limits_path, prompter=prompter)

    def test_the_gif_comes_up_during_the_poll_and_down_when_it_passes(self):
        steps_path, limits_path = self.program("ups_mb_soc,0,wait_soc")
        prompter = FakePrompter()

        run = self.run_program(steps_path, limits_path, prompter)

        self.assertEqual(run.results[0].result, "PASS")
        kind, shown = prompter.messages[0]
        self.assertEqual(kind, "gif_hint")
        self.assertTrue(shown.endswith("wait_soc.gif"))
        self.assertTrue(prompter.last_hint.closed, "the GIF must come down when it ends")

    def test_two_parameters_show_no_gif(self):
        steps_path, limits_path = self.program("ups_mb_soc,0", gif=None)
        prompter = FakePrompter()

        run = self.run_program(steps_path, limits_path, prompter)

        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(prompter.messages, [])

    def test_a_missing_gif_fails_the_step_before_the_hint_shows(self):
        steps_path, limits_path = self.program("ups_mb_soc,0,missing", gif=None)
        prompter = FakePrompter()

        run = self.run_program(steps_path, limits_path, prompter)

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("image not found", run.results[0].info)
        self.assertEqual(prompter.messages, [])

    def test_command_parsing(self):
        runner = TestRunner(device_manager=None, log_fn=lambda *_args: None,
                            on_step=lambda *_result: None,
                            on_progress=lambda *_args: None,
                            on_finished=lambda _run: None)
        self.assertEqual(runner._parse_wait_ups_command("ups_mb_soc,0"),
                         ("ups_mb_soc", 0.0, ""))
        self.assertEqual(runner._parse_wait_ups_command("ups_mb_soc,3,wait_soc"),
                         ("ups_mb_soc", 3.0, "wait_soc"))
        with self.assertRaises(Exception):
            runner._parse_wait_ups_command("ups_mb_soc")
        with self.assertRaises(Exception):
            runner._parse_wait_ups_command("ups_mb_soc,0,")


class LcdQueryTests(unittest.TestCase):
    """LCD_QUERY reads one field out of the frame the LCD_DATA board repeats."""

    def frame(self, vac="230.5", time_display="12"):
        """A whole frame: the reader cuts on its first line and its last one.

        The VAC_RMS and TIME_DISPLAY fields are the given values; the 32 fields in
        between are filler.
        """
        fields = [f"FIELD{index}=0" for index in range(1, 33)]
        return "\r\n".join([f"VAC_RMS={vac}"] + fields + [f"TIME_DISPLAY={time_display}"])

    def run_query(self, command, chunks, criteria="", limits_rows=None,
                  device="LCD_DATA", types=None):
        """Run one LCD_QUERY step against a fake LCD and return (run, fake device)."""
        lcd = FakeInstrument(chunks=chunks)
        manager = FakeManager(
            instruments={device: lcd},
            types=types if types is not None else {device: "LCD_DATA"})
        run = run_program(
            [f"1,1,{device},LCD_QUERY,{command},,,STOP,{criteria},0,1,Read,Read a field"],
            manager, limits_rows=limits_rows)
        return run, lcd

    def test_it_reads_a_field_out_of_a_whole_frame(self):
        frame = self.frame()
        run, lcd = self.run_query("VAC_RMS", [frame[:40], frame[40:]])

        result = run.results[0]
        self.assertEqual(result.response, "230.5")
        self.assertEqual(result.measurement_items, ["VAC_RMS"])
        self.assertEqual(result.result, "N/A", "no PassCriteria still records the value")
        self.assertEqual(lcd.writes, [])
        self.assertEqual(lcd.raw_writes, [], "the frame is only read, never answered")

    def test_a_repeating_key_value_stream_without_markers_is_framed(self):
        def block(value):
            """One repetition of the repeating key=value frame with the value under test."""
            return "\r\n".join([
                "3AC_V=230.0", "MB_VBAT=48.1", f"USB-PD_Pmeas={value}",
                "USB-PD_Pavail=20.0", "TIME=12", "Ptotal_AC+USB-PD=15.3"])
        stream = "\r\n".join([block(150), block(151), block(152)])
        run, _ = self.run_query("USB-PD_Pmeas", [stream])

        self.assertEqual(run.results[0].response, "151")

    def test_a_frame_with_lf_line_endings_is_read(self):
        frame = self.frame().replace("\r\n", "\n")
        run, _ = self.run_query("VAC_RMS", [frame])

        self.assertEqual(run.results[0].response, "230.5")

    def test_a_changed_field_count_is_still_a_whole_frame(self):
        fields = [f"FIELD{index}=0" for index in range(1, 40)]
        frame = "\r\n".join(["VAC_RMS=230.5"] + fields + ["TIME_DISPLAY=12"])
        run, _ = self.run_query("VAC_RMS", [frame])

        self.assertEqual(run.results[0].response, "230.5")

    def test_a_non_numeric_time_display_still_closes_the_frame(self):
        run, _ = self.run_query("VAC_RMS", [self.frame(time_display="--:--")])

        self.assertEqual(run.results[0].response, "230.5")

    def test_the_value_is_judged_by_a_named_limit(self):
        passing, _ = self.run_query("VAC_RMS", [self.frame(vac="230.5")],
                                    criteria="Mains", limits_rows=["Mains,220,240"])
        failing, _ = self.run_query("VAC_RMS", [self.frame(vac="203.0")],
                                    criteria="Mains", limits_rows=["Mains,220,240"])

        self.assertEqual(passing.results[0].result, "PASS")
        self.assertEqual(failing.results[0].result, "FAIL")

    def test_only_the_last_whole_frame_is_read(self):
        stream = self.frame(vac="100.0") + "\r\n" + self.frame(vac="230.5")
        run, _ = self.run_query("VAC_RMS", [stream])

        self.assertEqual(run.results[0].response, "230.5")

    def test_a_key_the_frame_does_not_carry_fails_and_names_the_fields(self):
        run, _ = self.run_query("NO_SUCH_FIELD", [self.frame()])

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("NO_SUCH_FIELD", run.results[0].info)
        self.assertIn("TIME_DISPLAY", run.results[0].info)

    def test_a_frame_that_never_arrives_whole_times_out(self):
        partial = "\r\n".join(self.frame().split("\r\n")[:-1])
        run, _ = self.run_query("VAC_RMS;0.3", [partial])

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("timeout", run.results[0].info)

    def test_it_refuses_a_device_that_is_not_the_data_channel(self):
        run, _ = self.run_query("VAC_RMS", [self.frame()], device="LCD",
                                types={"LCD": "LCD"})

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("LCD_DATA", run.results[0].info)

    def test_an_empty_command_is_refused(self):
        run, _ = self.run_query("", [self.frame()])

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("requires a key", run.results[0].info)

    def test_a_timeout_that_is_not_a_number_is_refused(self):
        run, _ = self.run_query("VAC_RMS;soon", [self.frame()])

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("must be a number", run.results[0].info)


class StreamBoard:
    """A board that only prints: each read returns the next prepared line.

    `stale` is a line already sitting in the port when the step begins; dropping the
    buffer is what keeps it from being read as this step's value.
    """

    def __init__(self, lines=(), stale=""):
        self.lines = list(lines)
        self.stale = stale
        self.resets = 0

    def reset_input_buffer(self):
        self.resets += 1
        self.stale = ""

    def read(self, n=256):
        if self.stale:
            line, self.stale = self.stale, ""
            return line
        return self.lines.pop(0) if self.lines else ""


class SerialQueryTests(unittest.TestCase):
    """SERIAL_QUERY reads one key=value line out of the stream a device prints."""

    def run_step(self, command, lines, criteria="", limits_rows=None,
                 device="LCD", stale="", action="SERIAL_QUERY"):
        """Run one SERIAL_QUERY (or CHECK_OUTPUT) step and return (run, StreamBoard)."""
        board = StreamBoard(lines, stale=stale)
        manager = FakeManager(instruments={device: board})
        run = run_program(
            [f"1,1,{device},{action},{command},,,STOP,{criteria},0,1,Read,Read"],
            manager, limits_rows=limits_rows)
        return run, board

    def test_it_reads_a_field_out_of_the_stream_and_skips_noise(self):
        run, board = self.run_step("bat1_vbat;1",
                                   ["bat1_soc=87\r\n", "??? noise\r\n",
                                    "bat1_vbat=12.60\r\n"])

        result = run.results[0]
        self.assertEqual(result.response, "12.60")
        self.assertEqual(result.measurement_items, ["bat1_vbat"])
        self.assertEqual(result.result, "N/A", "no PassCriteria still records the value")
        self.assertEqual(board.resets, 1)

    def test_a_line_already_in_the_port_is_not_read(self):
        run, _ = self.run_step("bat1_vbat;1", ["bat1_vbat=12.60\r\n"],
                               stale="bat1_vbat=9.99\r\n")

        self.assertEqual(run.results[0].response, "12.60")

    def test_the_value_is_judged_by_a_named_limit(self):
        passing, _ = self.run_step("bat1_vbat;1", ["bat1_vbat=12.60\r\n"],
                                   criteria="Bat_V", limits_rows=["Bat_V,11,13"])
        failing, _ = self.run_step("bat1_vbat;1", ["bat1_vbat=10.20\r\n"],
                                   criteria="Bat_V", limits_rows=["Bat_V,11,13"])

        self.assertEqual(passing.results[0].result, "PASS")
        self.assertEqual(failing.results[0].result, "FAIL")

    def test_a_key_the_stream_does_not_carry_names_the_fields_seen(self):
        run, _ = self.run_step("bat9_soc;0.05", ["bat1_soc=87\r\n", "noise\r\n"])

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("bat9_soc", run.results[0].info)
        self.assertIn("bat1_soc", run.results[0].info)

    def test_a_stream_that_never_arrives_times_out(self):
        run, _ = self.run_step("bat1_soc;0.05", [])

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("timeout", run.results[0].info)

    def test_it_refuses_a_device_that_cannot_be_read_as_a_stream(self):
        manager = FakeManager(mcp=FakeMCP())
        run = run_program(
            ["1,1,MCP:0x08,SERIAL_QUERY,bat1_soc;1,,,STOP,,0,1,Read,Read"],
            manager)

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("cannot be read as one", run.results[0].info)

    def test_the_older_check_output_spelling_runs_the_same_step(self):
        run, _ = self.run_step("bat1_vbat;1", ["bat1_vbat=12.60\r\n"],
                               action="CHECK_OUTPUT")

        self.assertEqual(run.results[0].response, "12.60")
        self.assertIn("CHECK_OUTPUT bat1_vbat=12.60", run.results[0].info)

    def test_an_empty_command_is_refused(self):
        run, _ = self.run_step("", ["bat1_soc=87\r\n"])

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("requires a key", run.results[0].info)

    def test_a_timeout_that_is_not_a_number_is_refused(self):
        run, _ = self.run_step("bat1_soc;soon", ["bat1_soc=87\r\n"])

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("must be a number", run.results[0].info)


class LcdQueryCalTests(unittest.TestCase):
    """LCD_QUERY_CAL averages one field over several frames, dropping the tails."""

    def frame(self, vac):
        """One LCD_DATA frame whose VAC_RMS field carries `vac`."""
        fields = [f"FIELD{index}=0" for index in range(1, 33)]
        return "\r\n".join([f"VAC_RMS={vac}"] + fields + ["TIME_DISPLAY=12"])

    def run_cal(self, command, readings, criteria="", limits_rows=None,
                device="LCD_DATA", types=None):
        """Run LCD_QUERY_CAL over one frame per reading and return (run, fake LCD)."""
        lcd = FakeInstrument(chunks=[self.frame(value) for value in readings])
        manager = FakeManager(
            instruments={device: lcd},
            types=types if types is not None else {device: "LCD_DATA"})
        run = run_program(
            [f'1,1,{device},LCD_QUERY_CAL,"{command}",,,STOP,{criteria},0,1,Cal,Calibrate'],
            manager, limits_rows=limits_rows)
        return run, lcd

    def test_it_averages_the_samples_when_nothing_is_dropped(self):
        run, lcd = self.run_cal("VAC_RMS,5,0,0", [10, 20, 30, 40, 50])

        result = run.results[0]
        self.assertEqual(result.response, "30")
        self.assertEqual(result.measurement_items, ["VAC_RMS"])
        self.assertEqual(result.result, "N/A", "no PassCriteria still records the value")
        self.assertEqual(lcd.writes, [])
        self.assertEqual(lcd.raw_writes, [], "the frames are only read, never answered")
        self.assertEqual(lcd.chunks, [], "every sample comes from its own frame")

    def test_calibration_reads_lf_only_frames(self):
        frames = [self.frame(value).replace("\r\n", "\n") for value in (230, 231, 232)]
        lcd = FakeInstrument(chunks=frames)
        run = run_program(
            ['1,1,LCD_DATA,LCD_QUERY_CAL,"VAC_RMS,3,0,0",,,STOP,,0,1,Cal,Calibrate'],
            FakeManager(instruments={"LCD_DATA": lcd},
                        types={"LCD_DATA": "LCD_DATA"}))

        self.assertEqual(run.results[0].response, "231")

    def test_the_tails_are_cut_before_the_mean(self):
        """1 and 100 are the outliers: 0.1 of ten samples is one from each end."""
        run, _ = self.run_cal("VAC_RMS,10,0,0.1", [1, 2, 3, 4, 5, 6, 7, 8, 9, 100])

        self.assertEqual(run.results[0].response, "5.5")

    def test_the_samples_are_kept_for_tracing(self):
        """The average is judged, but the readings have to stay visible."""
        run, _ = self.run_cal("VAC_RMS,3,0,0", [230, 231, 232])

        self.assertIn("samples=[230, 231, 232]", run.results[0].info)

    def test_a_share_below_one_sample_still_drops_one_from_each_end(self):
        """0.05 of six samples is a third of a sample, and must still trim."""
        run, _ = self.run_cal("VAC_RMS,6,0,0.05", [10, 20, 30, 40, 50, 60])

        self.assertEqual(run.results[0].response, "35")

    def test_a_share_that_would_leave_no_samples_is_refused(self):
        run, _ = self.run_cal("VAC_RMS,2,0,0.05", [10, 20])

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("would drop every sample", run.results[0].info)

    def test_the_average_is_judged_by_a_named_limit(self):
        passing, _ = self.run_cal("VAC_RMS,3,0,0", [230, 231, 232],
                                  criteria="Mains", limits_rows=["Mains,220,240"])
        failing, _ = self.run_cal("VAC_RMS,3,0,0", [200, 201, 202],
                                  criteria="Mains", limits_rows=["Mains,220,240"])

        self.assertEqual(passing.results[0].result, "PASS")
        self.assertEqual(failing.results[0].result, "FAIL")

    def test_a_field_that_is_not_a_number_is_refused(self):
        lcd = FakeInstrument(chunks=[self.frame("steady")])
        run = run_program(
            ['1,1,LCD_DATA,LCD_QUERY_CAL,"VAC_RMS,2,0,0",,,STOP,,0,1,Cal,Calibrate'],
            FakeManager(instruments={"LCD_DATA": lcd},
                        types={"LCD_DATA": "LCD_DATA"}))

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("not a number", run.results[0].info)

    def test_a_key_the_frame_does_not_carry_fails_and_names_the_fields(self):
        run, _ = self.run_cal("NO_SUCH_FIELD,2,0,0", [230])

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("NO_SUCH_FIELD", run.results[0].info)
        self.assertIn("TIME_DISPLAY", run.results[0].info)

    def test_the_command_needs_four_parameters(self):
        run, _ = self.run_cal("VAC_RMS,2,0", [230])

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("key,samples,interval,outlier", run.results[0].info)

    def test_a_sample_count_below_one_is_refused(self):
        run, _ = self.run_cal("VAC_RMS,0,0,0", [230])

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("at least 1", run.results[0].info)

    def test_an_outlier_share_that_would_drop_everything_is_refused(self):
        run, _ = self.run_cal("VAC_RMS,4,0,0.5", [1, 2, 3, 4])

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("< 0.5", run.results[0].info)

    def test_it_refuses_a_device_that_is_not_the_data_channel(self):
        run, _ = self.run_cal("VAC_RMS,2,0,0", [230], device="LCD",
                              types={"LCD": "LCD"})

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("LCD_DATA", run.results[0].info)


class WaitDeviceTests(unittest.TestCase):
    """WAIT_DEVICE polls the serial port list for a USB id, then connects the device."""

    def manager_with(self, ports=(), connected=False, connect_ok=True):
        """A FakeManager whose port list is served one item per lookup.

        With `connected` the token is already there; `connect_ok` decides whether a
        device that appears is taken up. The call counters are what the tests assert.
        """
        manager = FakeManager()
        manager.ports = list(ports)
        manager.connected = connected
        manager.connects = []
        manager.lookups = 0
        manager.ids = None

        def find_port_by_vid_pid(vid, pid):
            manager.lookups += 1
            manager.ids = (vid, pid)
            return manager.ports.pop(0) if manager.ports else None

        def connect_named_device(token, port):
            manager.connects.append((token, port))
            return connect_ok

        manager.find_port_by_vid_pid = find_port_by_vid_pid
        manager.connect_named_device = connect_named_device
        manager.is_connected = lambda _token: manager.connected
        return manager

    def test_an_already_connected_device_passes_without_scanning(self):
        manager = self.manager_with(connected=True)

        run = run_program(["1,1,LCD,WAIT_DEVICE,1027:24577,,,RUN,,0,1,Wait,Wait"],
                          manager)

        self.assertEqual(run.results[0].result, "PASS")
        self.assertIn("already connected", run.results[0].info)
        self.assertEqual(manager.lookups, 0, "no need to list ports it already has")

    def test_the_device_is_connected_when_its_port_appears(self):
        manager = self.manager_with(ports=[None, None, "COM9"])

        run = run_program(["1,1,LCD,WAIT_DEVICE,1027:24577;5,,,RUN,,0,1,Wait,Wait"],
                          manager)

        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(manager.ids, (1027, 24577))
        self.assertEqual(manager.connects, [("LCD", "COM9")])
        self.assertEqual(run.results[0].response, "COM9")

    def test_a_device_that_never_appears_times_out(self):
        manager = self.manager_with(ports=[None])

        run = run_program(["1,1,LCD,WAIT_DEVICE,1027:24577;0.6,,,RUN,,0,1,Wait,Wait"],
                          manager)

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("timeout", run.results[0].info)
        self.assertIn("1027", run.results[0].info)

    def test_a_port_that_cannot_be_opened_times_out_with_the_reason(self):
        manager = self.manager_with(ports=["COM9"], connect_ok=False)

        run = run_program(["1,1,LCD,WAIT_DEVICE,1027:24577;0.6,,,RUN,,0,1,Wait,Wait"],
                          manager)

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("could not open COM9", run.results[0].info)

    def test_it_needs_no_device(self):
        """The step is a gate on its own: no Device column, nothing to connect."""
        manager = self.manager_with(ports=["COM9"])

        run = run_program(["1,1,,WAIT_DEVICE,1027:24577;5,,,RUN,,0,1,Wait,Wait"],
                          manager)

        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, "COM9")
        self.assertEqual(manager.connects, [])

    def test_the_product_id_alone_may_be_waited_on(self):
        manager = self.manager_with(ports=[None, "COM9"])

        run = run_program(["1,1,,WAIT_DEVICE,:24577;5,,,RUN,,0,1,Wait,Wait"],
                          manager)

        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(manager.ids, (None, 24577))
        self.assertIn("*:24577", run.results[0].info)

    def test_the_ids_may_be_written_in_hex_or_decimal(self):
        parse = TestRunner._parse_wait_device_command
        self.assertEqual(parse("1027:24577"), (None, 1027, 24577, 0.0))
        self.assertEqual(parse("0x0403:0x6001"), (None, 0x0403, 0x6001, 0.0))
        self.assertEqual(parse("0403:6001"), (None, 0x0403, 0x6001, 0.0))
        self.assertEqual(parse("1027:24577;5"), (None, 1027, 24577, 5.0))

    def test_either_half_may_be_empty(self):
        parse = TestRunner._parse_wait_device_command
        self.assertEqual(parse(":24577"), (None, None, 24577, 0.0))
        self.assertEqual(parse("1027:"), (None, 1027, None, 0.0))
        self.assertEqual(parse(":"), (None, None, None, 0.0))
        self.assertEqual(parse(":24577;5"), (None, None, 24577, 5.0))

    def test_a_message_is_shown_and_taken_down_again(self):
        manager = self.manager_with(ports=[None, "COM9"])
        prompter = FakePrompter()

        run = run_program(["1,1,,WAIT_DEVICE,Wait for the board|1027:24577;5,,,RUN,,0,1,Wait,Wait"],
                          manager, prompter=prompter)

        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(prompter.messages, [("hint", "Wait for the board")])
        self.assertTrue(prompter.last_hint.closed, "the hint must come down when it passes")

    def test_a_message_may_be_written_with_a_comma(self):
        """A comma works when the step table quotes the value; '|' never needs that."""
        parse = TestRunner._parse_wait_device_command
        self.assertEqual(parse("Wait for the board,1027:24577"),
                         ("Wait for the board", 1027, 24577, 0.0))
        self.assertEqual(parse("Wait; then press,1027:24577;5"),
                         ("Wait; then press", 1027, 24577, 5.0))

    def test_no_message_means_no_hint(self):
        manager = self.manager_with(ports=["COM9"])
        prompter = FakePrompter()

        run = run_program(["1,1,,WAIT_DEVICE,1027:24577;5,,,RUN,,0,1,Wait,Wait"],
                          manager, prompter=prompter)

        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(prompter.messages, [])

    def test_the_hint_comes_down_when_the_wait_fails(self):
        manager = self.manager_with(ports=[None])
        prompter = FakePrompter()

        run = run_program(["1,1,,WAIT_DEVICE,Please plug the board in|1027:24577;0.6,,,RUN,,0,1,Wait,Wait"],
                          manager, prompter=prompter)

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertTrue(prompter.last_hint.closed, "a failed wait must not leave the hint up")

    def test_more_than_one_colon_is_refused(self):
        run = run_program(["1,1,,WAIT_DEVICE,1027:24577:1,,,RUN,,0,1,Wait,Wait"],
                          self.manager_with())

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("exactly one ':'", run.results[0].info)

    def test_an_empty_command_is_refused(self):
        run = run_program(["1,1,,WAIT_DEVICE,,,,RUN,,0,1,Wait,Wait"],
                          self.manager_with())

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("vid", run.results[0].info.lower())


class DeferredTokenTests(unittest.TestCase):
    """A device the program waits for with WAIT_DEVICE is left out of the start gate."""

    def tokens_for(self, rows):
        """Load `rows` and return (device_tokens, deferred_tokens) for the table."""
        steps_path, _limits = write_program(rows)
        steps, _loaded, _missing = loader.load_program(steps_path, None)
        return loader.device_tokens(steps), loader.deferred_tokens(steps)

    def test_a_wait_device_names_a_deferred_token(self):
        tokens, deferred = self.tokens_for([
            "1,1,PSU1,WRITE,OUTPut ON,,,STOP,,0,1,Power,Power on",
            "2,1,LCD_DATA,WAIT_DEVICE,Powering up|0483:5740;30,,,STOP,,0,1,Wait,Wait",
        ])

        self.assertEqual(tokens, ["PSU1", "LCD_DATA"])
        self.assertEqual(deferred, ["LCD_DATA"])

    def test_a_wait_device_without_a_device_defers_nothing(self):
        """A plain 'is the board plugged in' gate names no device to leave out."""
        tokens, deferred = self.tokens_for([
            "1,1,,WAIT_DEVICE,Please plug the board in|1027:24577,,,RUN,,0,1,Wait,Wait",
        ])

        self.assertEqual(tokens, [])
        self.assertEqual(deferred, [])

    def test_a_disabled_wait_device_defers_nothing(self):
        _tokens, deferred = self.tokens_for([
            "1,0,LCD_DATA,WAIT_DEVICE,1027:24577,,,RUN,,0,1,Wait,Wait",
        ])

        self.assertEqual(deferred, [])

    def test_the_token_is_deferred_once_however_often_it_is_waited_for(self):
        _tokens, deferred = self.tokens_for([
            "1,1,LCD_DATA,WAIT_DEVICE,1027:24577,,,RUN,,0,1,Wait,Wait",
            "2,1,LCD_DATA,WAIT_DEVICE,1027:24577,,,RUN,,0,1,Wait,Wait again",
        ])

        self.assertEqual(deferred, ["LCD_DATA"])

    def test_a_declared_deferred_token_is_left_out_of_the_gate(self):
        """A chip behind an always-present bridge has nothing to wait for."""
        steps_path, _limits = write_program([
            "1,1,MCP:0x08,MCP_READ,\"0x36,2,little\",,,RUN,,0,1,Pack,Read",
        ])
        steps, _loaded, _missing = loader.load_program(steps_path, None)

        deferred = loader.deferred_tokens(
            steps, {"MCP:0x08": {'type': 'MCP', 'address': '', 'baud': None,
                                 'deferred': True}})

        self.assertEqual(deferred, ["MCP:0x08"])

    def test_a_declaration_without_the_flag_defers_nothing(self):
        steps_path, _limits = write_program([
            "1,1,MCP:0x08,MCP_READ,\"0x36,2,little\",,,RUN,,0,1,Pack,Read",
        ])
        steps, _loaded, _missing = loader.load_program(steps_path, None)

        deferred = loader.deferred_tokens(
            steps, {"MCP:0x08": {'type': 'MCP', 'address': '', 'baud': None,
                                 'deferred': False}})

        self.assertEqual(deferred, [])


class ScriptingTests(unittest.TestCase):
    """SCRIPTING: a Python file in scripts/ runs on the runner thread."""

    def setUp(self):
        # app_dir points at a temp folder so the step only ever finds scripts/ there.
        self._temp = tempfile.TemporaryDirectory(prefix="sksb_ft_scripts_")
        self.root = Path(self._temp.name)
        self._app_dir = paths.app_dir
        paths.app_dir = lambda: self.root
        (self.root / "scripts").mkdir()

    def tearDown(self):
        paths.app_dir = self._app_dir
        self._temp.cleanup()

    def write_script(self, name, body):
        """Write scripts/<name>.py holding `body`."""
        (self.root / "scripts" / f"{name}.py").write_text(body, encoding="utf-8")

    def run_script(self, command, metadata=None):
        """Run one SCRIPTING step whose Command is `command` and return the TestRun."""
        return run_program([f'1,1,,SCRIPTING,"{command}",,,STOP,,0,1,Flash,Run it'],
                           FakeManager(), metadata=metadata)

    def test_a_script_that_exits_zero_passes_and_keeps_its_output(self):
        self.write_script("hello", "import sys\nprint('got', sys.argv[1:])\n")

        run = self.run_script("hello,3.3,5")

        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, "got ['3.3', '5']")

    def test_the_script_sees_the_run_and_the_devices(self):
        self.write_script(
            "probe",
            "print(metadata.get('ProductSerial'))\n"
            "print(device_manager.get_adapter('PSU1') is not None)\n"
            "print(','.join(args))\n")

        run = run_program([f'1,1,,SCRIPTING,"probe,a,b",,,STOP,,0,1,Flash,Run it'],
                          FakeManager(instruments={"PSU1": FakeInstrument()}),
                          metadata={"ProductSerial": "BOARD1"})

        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, "BOARD1\nTrue\na,b")

    def test_a_non_zero_exit_fails_the_step(self):
        self.write_script("nope", "import sys\nsys.exit(3)\n")

        run = self.run_script("nope")

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("failed (exit 3)", run.results[0].info)

    def test_a_missing_script_names_the_file_it_looked_for(self):
        run = self.run_script("absent")

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("absent.py", run.results[0].info)
        self.assertIn("scripts", run.results[0].info)

    def test_a_script_that_raises_fails_with_its_message(self):
        self.write_script("boom", "raise RuntimeError('relay stuck')\n")

        run = self.run_script("boom")

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("boom.py raised: relay stuck", run.results[0].info)

    def test_a_step_without_a_script_name_is_refused(self):
        run = run_program(["1,1,,SCRIPTING,,,,STOP,,0,1,Flash,Run it"], FakeManager())

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("requires a script name", run.results[0].info)

    def test_a_script_name_may_not_point_outside_the_folder(self):
        run = self.run_script("../evil")

        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("must be a file in scripts", run.results[0].info)


class LimitModelTests(unittest.TestCase):
    """Parsing a limits expression and resolving a named limit."""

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
