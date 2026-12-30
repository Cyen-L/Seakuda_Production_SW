"""Regression tests for the actions ported from BTS for the PCBA programs.

The BQ calibration family, the BQ flash streams and the BPS supplies are the
handlers the two PCBA step tables are written against, so they are checked here
against fake chips and fake buses - no hardware, no Qt, no database.

    env\\Scripts\\python.exe -m unittest discover -s apps/SkSB_FT/tests -t apps/SkSB_FT
"""
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# The fakes and the run helper live with the engine tests; this file reuses them.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import paths  # noqa: E402
from test_engine import (FakeManager, FakeMCP, run_program, run_program_file,  # noqa: E402
                         write_program)
from runner import TestRunner  # noqa: E402


@contextmanager
def no_sleep():
    """Drop the steps' settling delays: a calibration waits seconds on the bench."""
    with mock.patch("time.sleep"):
        yield


class FakeBQ(FakeMCP):
    """A BQ chip reached through the MCP2221, with the extra calls calibration makes."""

    def __init__(self, registers=None, readings=None, cursor=None):
        super().__init__(registers=registers, cursor=cursor)
        # Values handed out by successive reads of one register, so a step that
        # changes the chip's current setting can be simulated.
        self.readings = {key: list(values) for key, values in (readings or {}).items()}
        self.subcommands = []
        self.fallback_writes = []

    def read_register(self, unit, register, length, reg_bytes=1, byte_order='little'):
        queued = self.readings.get((unit, register))
        if queued:
            return queued.pop(0)
        return super().read_register(unit, register, length, reg_bytes, byte_order)

    def write_subcommand(self, unit, subcommand):
        self.subcommands.append((unit, subcommand))
        return True

    def write_register_with_fallback(self, unit, register, data, fallback_unit=0x0B):
        self.fallback_writes.append((unit, register, data))
        return self.write_register(unit, register, data)

    def read_register_with_fallback(self, unit, register, length, fallback_unit=0x0B):
        return self.read_register(unit, register, length)


class FakeBPS:
    """A BPS on a CAN channel: it records the frames and answers what it was told."""

    def __init__(self, answers=None, accepts_writes=True):
        self.answers = dict(answers or {})
        self.accepts_writes = accepts_writes
        self.writes = []
        self.reads = []
        self.opens = 0
        self.closes = 0

    def open(self, channel=None):
        self.opens += 1

    def close(self):
        self.closes += 1

    def write_command(self, cmd_code, value, data_bytes):
        self.writes.append((cmd_code, value, data_bytes))
        return self.accepts_writes

    def read_command(self, cmd_code, data_bytes):
        self.reads.append((cmd_code, data_bytes))
        return self.answers.get(cmd_code)


def bps_manager(bps):
    """A FakeManager exposing one BPS supply under the token BPS-48."""
    return FakeManager(instruments={"BPS-48": bps}, types={"BPS-48": "BPS"})


class BpsStepTests(unittest.TestCase):
    """BPS_WRITE / BPS_READ: CAN frame contents and whether the channel is released."""

    def test_write_switches_the_supply_and_closes_the_channel(self):
        bps = FakeBPS()
        run = run_program(['1,1,BPS-48,BPS_WRITE,"0x0000,1,1",,,STOP,,0,1,On,Switch on'],
                          bps_manager(bps))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(bps.writes, [(0x0000, 1, 1)])
        # The bus is opened for the step and released again, so the other supply on
        # that channel can use it.
        self.assertEqual((bps.opens, bps.closes), (1, 1))

    def test_read_is_judged_by_a_named_limit(self):
        bps = FakeBPS(answers={0x0020: 4800})
        run = run_program(['1,1,BPS-48,BPS_READ,"0x0020,2",Voltage:V,,STOP,Model,0,1,Read,Read'],
                          bps_manager(bps), limits_rows=["Model,4700,4900"])
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].measurement_values, [4800])
        self.assertEqual((bps.opens, bps.closes), (1, 1))

    def test_a_write_the_bus_refuses_fails_the_step(self):
        bps = FakeBPS(accepts_writes=False)
        run = run_program(['1,1,BPS-48,BPS_WRITE,"0x0000,0,1",,,STOP,,0,1,Off,Switch off'],
                          bps_manager(bps))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("BPS write failed", run.results[0].info)

    def test_a_read_with_no_reply_fails_the_step(self):
        bps = FakeBPS()
        run = run_program(['1,1,BPS-48,BPS_READ,"0x0020,2",,,STOP,,0,1,Read,Read'],
                          bps_manager(bps))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("BPS read failed", run.results[0].info)

    def test_the_command_needs_every_field(self):
        run = run_program(['1,1,BPS-48,BPS_WRITE,"0x0000,1",,,STOP,,0,1,On,Switch on'],
                          bps_manager(FakeBPS()))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("BPS_WRITE format", run.results[0].info)


class FlashImageTests(unittest.TestCase):
    """FLASH_IMAGE reads its .fs files from config/flash_stream beside the exe."""

    def setUp(self):
        # A throwaway app_dir holding config/flash_stream, so nothing real is read.
        self.app_dir = Path(tempfile.mkdtemp(prefix="sksb_ft_app_"))
        self.folder = self.app_dir / "config" / "flash_stream"
        self.folder.mkdir(parents=True)
        patcher = mock.patch.object(paths, "app_dir", return_value=self.app_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def flash(self, name, text, registers=None):
        """Write `text` to a .fs file in the flash folder and run FLASH_IMAGE on it."""
        (self.folder / name).write_text(text, encoding="utf-8")
        manager = FakeManager(mcp=FakeBQ(registers=registers))
        return run_program([f'1,1,MCP:0x08,FLASH_IMAGE,{name},,,STOP,,0,1,Flash,Flash'],
                           manager)

    def test_writes_and_compares_every_byte_of_the_file(self):
        run = self.flash("chip.fs", "W: 08 40 11 22\nC: 08 40 11 22\nX: 0001\n")
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, "2")
        self.assertEqual(run.results[0].measurement_values, [])

    def test_a_byte_that_does_not_read_back_fails_with_its_line(self):
        run = self.flash("chip.fs", "W: 08 40 11\nC: 08 40 12\n")
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("compare failed at line 2", run.results[0].info)

    def test_an_unknown_command_is_refused(self):
        run = self.flash("chip.fs", "Z: 08 40 11\n")
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("Unknown FLASH_IMAGE command", run.results[0].info)

    def test_a_file_that_is_not_there_fails_and_names_the_folder(self):
        manager = FakeManager(mcp=FakeBQ())
        run = run_program(['1,1,MCP:0x08,FLASH_IMAGE,missing.fs,,,STOP,,0,1,Flash,Flash'],
                          manager)
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("Flash stream file not found", run.results[0].info)

    def test_the_name_may_not_point_outside_the_folder(self):
        manager = FakeManager(mcp=FakeBQ())
        run = run_program(['1,1,MCP:0x08,FLASH_IMAGE,"sub/chip.fs",,,STOP,,0,1,Flash,Flash'],
                          manager)
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("must be a file in", run.results[0].info)

    def test_an_image_beside_the_step_table_is_found(self):
        """A program that ships its own image keeps it next to its table."""
        steps_path, limits_path = write_program(
            ['1,1,MCP:0x08,FLASH_IMAGE,own.fs,,,STOP,,0,1,Flash,Flash'])
        Path(steps_path).with_name("own.fs").write_text("W: 08 40 11\n", encoding="utf-8")
        run = run_program_file(steps_path, FakeManager(mcp=FakeBQ()), limits_path)
        self.assertEqual(run.results[0].result, "PASS")

    def test_the_rom_fallback_carries_the_bq34110(self):
        (self.folder / "fg.fs").write_text("W: 0B 40 11\n", encoding="utf-8")
        mcp = FakeBQ()
        run = run_program(['1,1,MCP:0x55,FLASH_IMAGE,fg.fs,,,STOP,,0,1,Flash,Flash'],
                          FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(mcp.fallback_writes, [(0x55, 0x40, 0x11)])


class BqFlagTests(unittest.TestCase):
    """CHECK_PF / CHECK_SAFETY_x and MCP_WRITE_SUB against a fake BQ via the MCP."""

    def test_a_permanent_fail_flag_reads_its_own_bit(self):
        manager = FakeManager(mcp=FakeBQ(registers={(0x08, 0x0B): 0x01}))
        run = run_program(['1,1,MCP:0x08,CHECK_PF,SUV,,,STOP,==1,0,1,SUV,Check'],
                          manager)
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].measurement_values, [1])

    def test_a_flag_that_is_not_triggered_fails_an_expectation_of_one(self):
        manager = FakeManager(mcp=FakeBQ(registers={(0x08, 0x0B): 0x00}))
        run = run_program(['1,1,MCP:0x08,CHECK_PF,SUV,,,STOP,==1,0,1,SUV,Check'],
                          manager)
        self.assertEqual(run.results[0].result, "FAIL")

    def test_an_unknown_flag_names_the_ones_it_knows(self):
        manager = FakeManager(mcp=FakeBQ())
        run = run_program(['1,1,MCP:0x08,CHECK_PF,NOPE,,,STOP,,0,1,Flag,Check'],
                          manager)
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("Supported:", run.results[0].info)

    def test_a_safety_flag_is_taken_from_alert_or_status(self):
        manager = FakeManager(mcp=FakeBQ(registers={(0x08, 0x03): 0x04}))
        run = run_program(['1,1,MCP:0x08,CHECK_SAFETY_A,CUV,,,STOP,==1,0,1,CUV,Check'],
                          manager)
        self.assertEqual(run.results[0].result, "PASS")

    def test_a_subcommand_is_written_in_one_transaction(self):
        mcp = FakeBQ()
        run = run_program(['1,1,MCP:0x08,MCP_WRITE_SUB,0x0090,,,STOP,,0,1,Config,Enter'],
                          FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(mcp.subcommands, [(0x08, 0x0090)])

    def test_a_subcommand_out_of_range_is_refused(self):
        manager = FakeManager(mcp=FakeBQ())
        run = run_program(['1,1,MCP:0x08,MCP_WRITE_SUB,0x10000,,,STOP,,0,1,Config,Enter'],
                          manager)
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("out of range", run.results[0].info)


class CalibrationTests(unittest.TestCase):
    """The BQ calibration action family: what it writes and when it refuses to."""

    def test_board_offset_is_the_adc_average_times_the_offset_samples(self):
        mcp = FakeBQ(registers={(0x08, 0x43): 100, (0x08, 0x40): 2})
        with no_sleep():
            run = run_program(['1,1,MCP:0x08,CAL_BOARD_OFFSET,,,,STOP,,0,1,Offset,Run'],
                              FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(run.results[0].response, "200")
        # 200 as two little-endian signed bytes.
        self.assertEqual(mcp.registers[(0x08, 0x40)], 0xC8)
        self.assertEqual(mcp.registers[(0x08, 0x41)], 0x00)

    def test_cc_offset_waits_for_bca_and_cca_then_saves(self):
        mcp = FakeBQ(registers={(0x55, 0x00): 0x0000})
        with no_sleep():
            run = run_program(['1,1,MCP:0x55,CAL_CC_OFFSET,,,,STOP,,0,1,Offset,Run'],
                              FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(mcp.registers[(0x55, 0x3E)], 0x0B)

    def test_cc_offset_fails_when_the_chip_never_clears_its_flags(self):
        mcp = FakeBQ(registers={(0x55, 0x00): 0x0030})
        with no_sleep(), mock.patch("runner.FG_CAL_TIMEOUT_SEC", -1):
            run = run_program(['1,1,MCP:0x55,CAL_CC_OFFSET,,,,STOP,,0,1,Offset,Run'],
                              FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("BCA/CCA", run.results[0].info)

    def test_ccc_turns_the_adc_difference_into_both_gains(self):
        # GET_RAW_ADC averages the first five counts, CAL_CCC the next five.
        mcp = FakeBQ(readings={(0x08, 0x43): [100] * 5 + [200] * 5})
        with no_sleep():
            run = run_program([
                '1,1,MCP:0x08,GET_RAW_ADC,,,,STOP,,0,1,Adc,Read',
                '2,1,MCP:0x08,CAL_CCC,[1],,,STOP,,0,1,Gain,Calibrate',
            ], FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].measurement_values, [100])
        self.assertEqual(run.results[1].result, "PASS")
        cc_gain, cap_gain = run.results[1].measurement_values
        self.assertAlmostEqual(cc_gain, -1000.0 / 100)
        self.assertAlmostEqual(cap_gain, cc_gain * 298261.6178)

    def test_ccc_refuses_a_run_where_the_counts_do_not_move(self):
        mcp = FakeBQ(readings={(0x08, 0x43): [100] * 10})
        with no_sleep():
            run = run_program([
                '1,1,MCP:0x08,GET_RAW_ADC,,,,STOP,,0,1,Adc,Read',
                '2,1,MCP:0x08,CAL_CCC,[1],,,STOP,,0,1,Gain,Calibrate',
            ], FakeManager(mcp=mcp))
        self.assertEqual(run.results[1].result, "FAIL")
        self.assertIn("no change in ADC counts", run.results[1].info)

    def test_temperature_writes_the_offset_the_reference_asks_for(self):
        # TS3 reports 2982 -> 25.05 C; a 25.45 C reference is 4 counts of offset.
        mcp = FakeBQ(registers={(0x08, 0x74): 2982})
        with no_sleep():
            run = run_program(['1,1,MCP:0x08,CAL_TEMP,"TS3,25.45",,,STOP,,0,1,TS3,Calibrate'],
                              FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].result, "PASS")
        self.assertEqual(mcp.registers[(0x08, 0x40)], 4)
        self.assertEqual(mcp.registers[(0x08, 0x60)],
                         (~(4 + 0xD0 + 0x91)) & 0xFF)

    def test_temperature_clears_the_old_offset_before_measuring(self):
        # The chip may still carry the offset of an earlier calibration, so the
        # step writes 0 first and computes the new offset from that reading.
        cursor = []
        mcp = FakeBQ(registers={(0x08, 0x74): 2982}, cursor=cursor)
        with no_sleep():
            run = run_program(['1,1,MCP:0x08,CAL_TEMP,"TS3,25.45",,,STOP,,0,1,TS3,Calibrate'],
                              FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].result, "PASS")
        offsets = [data for _unit, register, data in cursor if register == 0x40]
        self.assertEqual(offsets, [0, 4])
        # Each write carries the checksum of the offset it is writing.
        checksums = [data for _unit, register, data in cursor if register == 0x60]
        self.assertEqual(checksums, [(~(0xD0 + 0x91)) & 0xFF,
                                     (~(4 + 0xD0 + 0x91)) & 0xFF])

    def test_temperature_takes_a_reference_from_an_earlier_step(self):
        mcp = FakeBQ(registers={(0x08, 0x74): 2982})
        with no_sleep():
            run = run_program([
                '1,1,MCP:0x08,CAL_TEMP,"TS3,25.45",,,RUN,,0,1,TS3,Calibrate',
                '2,1,MCP:0x08,CAL_TEMP,"TS1,[1]",,,STOP,,0,1,TS1,Calibrate',
            ], FakeManager(mcp=mcp))
        self.assertEqual(run.results[1].result, "PASS")
        # Step 1 reported the calibrated 25.05 C; step 2 uses that as its reference.
        self.assertIn("reference=25.05", run.results[1].info)

    def test_an_unknown_sensor_lists_the_ones_it_knows(self):
        manager = FakeManager(mcp=FakeBQ())
        run = run_program(['1,1,MCP:0x08,CAL_TEMP,"NOPE,25",,,STOP,,0,1,None,Calibrate'],
                          manager)
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("Supported:", run.results[0].info)

    def test_a_cell_voltage_calibration_computes_the_gain_it_writes(self):
        mcp = FakeBQ(registers={(0x08, 0x40): 0x1000})
        with no_sleep():
            run = run_program(['1,1,MCP:0x08,CAL_VOL,"cell_1,3.0",,,STOP,,0,1,Cell 1,Calibrate'],
                              FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].result, "PASS")
        # 2**24 * 3.0 V * 1000 / 4096 counts
        self.assertEqual(run.results[0].measurement_values, [12288000, 4096])
        # Config mode was entered and left again.
        self.assertEqual(mcp.registers[(0x08, 0x3E)], 0x92)

    def test_a_pack_voltage_calibration_uses_its_own_gain_register(self):
        mcp = FakeBQ(registers={(0x08, 0x46): 24000})
        with no_sleep():
            run = run_program(['1,1,MCP:0x08,CAL_VOL,"pack,48.0",,,STOP,,0,1,Pack,Calibrate'],
                              FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].result, "PASS")
        cc_gain = round(2 ** 16 * 48.0 * 100.0 / 24000)
        self.assertEqual(run.results[0].measurement_values, [cc_gain, 24000])
        # ccgain_addr 0x91A0: the checksum covers both address bytes and the gain.
        self.assertEqual(mcp.registers[(0x08, 0x60)],
                         (~((cc_gain & 0xFF) + (cc_gain >> 8) + 0xA0 + 0x91)) & 0xFF)

    def test_a_sensor_the_calibration_does_not_know_is_refused(self):
        manager = FakeManager(mcp=FakeBQ())
        run = run_program(['1,1,MCP:0x08,CAL_VOL,"cell_17,3.0",,,STOP,,0,1,Cell,Calibrate'],
                          manager)
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("out of range", run.results[0].info)

    def test_a_fuel_gauge_voltage_calibration_needs_the_applied_voltage_only(self):
        mcp = FakeBQ(registers={(0x55, 0x7C): 1000, (0x55, 0x40): 0x2000})
        with no_sleep():
            run = run_program(['1,1,MCP:0x55,CAL_VOL,12.0,,,STOP,,0,1,Divider,Calibrate'],
                              FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].result, "PASS")
        # 0x2000 * 12000 mV / 1000 counts
        self.assertEqual(run.results[0].response, str(int(0x2000 * 12000 / 1000)))

    def test_a_current_calibration_writes_both_gains(self):
        # 0x7A holds the current reading; the DF offsets it compensates for read 0.
        mcp = FakeBQ(registers={(0x55, 0x7A): 1000})
        with no_sleep():
            run = run_program(['1,1,MCP:0x55,CAL_CURR,1.0,,,STOP,,0,1,CC,Calibrate'],
                              FakeManager(mcp=mcp))
        self.assertEqual(run.results[0].result, "PASS")
        cc_gain, cc_delta = run.results[0].measurement_values
        self.assertAlmostEqual(cc_gain, 1.0 / 1000)
        self.assertAlmostEqual(cc_delta, cc_gain * 1193046.0)
        # Two float blocks of four bytes: the length byte of the last one is written last.
        self.assertEqual(mcp.registers[(0x55, 0x61)], 0x08)
        self.assertEqual(mcp.registers[(0x55, 0x43)],
                         TestRunner._float_to_bq34110_f4(cc_delta)[3])

    def test_a_gain_is_converted_to_the_four_byte_f4_format(self):
        self.assertEqual(TestRunner._float_to_bq34110_f4(0), [0x00, 0x00, 0x00, 0x00])
        # 1.0 is exponent 1, stored with the +128 bias, and a zero mantissa.
        self.assertEqual(TestRunner._float_to_bq34110_f4(1.0), [0x81, 0x00, 0x00, 0x00])

    def test_a_current_calibration_is_refused_on_another_chip(self):
        manager = FakeManager(mcp=FakeBQ())
        run = run_program(['1,1,MCP:0x08,CAL_CURR,1.0,,,STOP,,0,1,CC,Calibrate'],
                          manager)
        self.assertEqual(run.results[0].result, "FAIL")
        self.assertIn("only available for Device='MCP:0x55'", run.results[0].info)


if __name__ == "__main__":
    unittest.main()
