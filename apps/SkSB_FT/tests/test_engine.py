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

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


class FakeInstrument:
    """A serial instrument that replays queued responses and records writes."""

    def __init__(self, responses=(), chunks=()):
        self.responses = list(responses)
        self.chunks = list(chunks)
        self.writes = []
        self.raw_writes = []

    def write(self, data):
        self.writes.append(data)

    def write_bytes(self, data):
        self.raw_writes.append(bytes(data))

    def read_available(self):
        return self.chunks.pop(0) if self.chunks else ""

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

    def visual_check(self, image_path):
        self.messages.append(("visual_check", str(image_path)))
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

    def pause_after_step(self, message):
        self.pause_messages.append(message)
        return self.pauses.pop(0) if self.pauses else "next"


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


def run_program(rows, manager, limits_rows=None, metadata=None, prompter=None,
                pause_each_step=False):
    """Write a program, run it to completion and return the finished TestRun."""
    steps_path, limits_path = write_program(rows, limits_rows)
    return run_program_file(steps_path, manager, limits_path, metadata, prompter,
                            pause_each_step)


def run_program_file(steps_path, manager, limits_path=None, metadata=None,
                     prompter=None, pause_each_step=False):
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
        steps_path, limits_path = write_program(
            [f"1,1,,VISUAL_CHECK,{command},,,STOP,,0,1,LCD,Look at it"])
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


class ButtonCheckTests(unittest.TestCase):
    """BUTTON_CHECK blinks the button picture and waits for the board's marker."""

    def program(self, command="xaaUy;5", images=("press_button_1", "press_button_2")):
        """A one-step LCD program, with the pictures its hint blinks beside it."""
        steps_path, limits_path = write_program(
            [f"1,1,LCD,BUTTON_CHECK,{command},,,RUN,,0,1,Press,"
             "Firmware reports the press"])
        for name in images:
            open(os.path.join(os.path.dirname(steps_path), name + ".png"), "wb").close()
        return steps_path, limits_path

    def test_it_blinks_the_button_and_stops_at_the_marker(self):
        steps_path, limits_path = self.program()
        lcd = FakeInstrument(chunks=["waiting\r\n", "xaaUy\r\n"])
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
        self.assertIn("xaaUy", run.results[0].response)

    def test_it_never_writes_to_the_port(self):
        """A command mid-stream would spoil the output being watched."""
        steps_path, limits_path = self.program()
        lcd = FakeInstrument(chunks=["xaaUy"])

        run_program_file(steps_path, FakeManager(instruments={"LCD": lcd}),
                         limits_path, prompter=FakePrompter())

        self.assertEqual(lcd.writes, [])
        self.assertEqual(lcd.raw_writes, [])

    def test_the_marker_split_across_reads_is_still_found(self):
        steps_path, limits_path = self.program()
        lcd = FakeInstrument(chunks=["xaa", "", "Uy"])

        run = run_program_file(steps_path, FakeManager(instruments={"LCD": lcd}),
                               limits_path, prompter=FakePrompter())

        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, "xaaUy")

    def test_the_hint_comes_down_when_the_marker_never_comes(self):
        steps_path, limits_path = self.program("xaaUy;0.2")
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


class WaitDeviceTests(unittest.TestCase):
    """WAIT_DEVICE polls the serial port list for a USB id, then connects the device."""

    def manager_with(self, ports=(), connected=False, connect_ok=True):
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


class ScriptingTests(unittest.TestCase):
    """SCRIPTING: a Python file in scripts/ runs on the runner thread."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="sksb_ft_scripts_")
        self.root = Path(self._temp.name)
        self._app_dir = paths.app_dir
        paths.app_dir = lambda: self.root
        (self.root / "scripts").mkdir()

    def tearDown(self):
        paths.app_dir = self._app_dir
        self._temp.cleanup()

    def write_script(self, name, body):
        (self.root / "scripts" / f"{name}.py").write_text(body, encoding="utf-8")

    def run_script(self, command, metadata=None):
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
