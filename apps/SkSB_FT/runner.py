"""Executes a test program step by step.

Ported from BTS (apps/BTS/app/services/test_runner.py). The step handlers are
otherwise the ones BTS runs, so a program that works in the tester behaves the
same here - including the BQ calibration family and the BPS supplies on the CAN
bus, which the PCBA programs are written against.

The runner is plain Python and reports through callbacks; it never touches a
widget, so station.py can marshal those callbacks onto the GUI thread.
"""
from __future__ import annotations

import io
import os
import re
import statistics
import struct
import sys
import threading
import time
from contextlib import redirect_stdout
from datetime import datetime
import re, codecs

import dsp_sn
import expressions as expr
import paths
import usb_ids
from models import StepResult, TestRun, TestStep

# Images a VISUAL_CHECK step may name, in the order they are looked for. A GIF
# loops in the dialog instead of holding its first frame.
VISUAL_CHECK_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".gif")

# The GIF a WAIT_UPS step may loop in a hint while it polls for its field.
WAIT_UPS_GIF_SUFFIXES = (".gif",)

# A SCRIPTING step runs scripts/<name>.py from beside the executable, so a station
# can be given a new script by copying the folder - nothing to rebuild.
SCRIPTS_FOLDER = "scripts"

# A FLASH_IMAGE step runs one TI BQ flash-stream file from this folder beside the
# station, so a program can be given a new firmware image by copying a file.
FLASH_STREAM_FOLDER = "config/flash_stream"

# How long a BQ34110 calibration waits for its BCA/CCA bits to clear before the step
# is failed: a chip that never settles cannot hold the run forever.
FG_CAL_TIMEOUT_SEC = 120.0

# The BUTTON_CHECK hint: two pictures of the button to press, held for these long and
# swapped over and over until the board reports the press. The names are fixed because
# the action is the LCD panel's own test - the pictures live beside its step table.
BUTTON_CHECK_IMAGES = ("press_button_1", "press_button_2")
BUTTON_CHECK_DURATIONS_SEC = (1.0, 0.5)

# SERIAL_QUERY reads one key=value line out of a stream the device keeps printing by
# itself (bat1_vbat=12.60, then the next field, and so on). Every line names its own
# field, so the line is the whole record: what arrives between two groups of fields
# is noise and is skipped, and nothing has to be framed or counted. Whatever the port
# already held is dropped first, so a value printed before the step began is never
# read as this step's reading. CHECK_OUTPUT is the older spelling of the same action,
# kept because a step table may already carry it - both run the handler below.
SERIAL_QUERY_TIMEOUT_SEC = 10.0

# LCD_QUERY reads one field out of the frame the LCD_DATA board keeps printing:
# the VAC_RMS=... line opens a frame and the TIME_DISPLAY=... line closes it, each
# field is one key=value line in between. A frame is read by its two markers rather
# than by a fixed field count, and line endings are normalised, so a panel whose
# firmware prints an extra field, a different line ending or a non-numeric clock
# still frames. A frame still arriving has no closing line yet, so only the last
# frame with both markers is used.
LCD_QUERY_FRAME_START = "VAC_RMS="
LCD_QUERY_FRAME_END = "TIME_DISPLAY="
LCD_QUERY_POLL_INTERVAL_SEC = 0.2
# The board repeats its frame about once a second; a step that cannot get one in this
# long is failed rather than holding the run. "key;0" waits without a limit instead.
LCD_QUERY_TIMEOUT_SEC = 10.0
# Enough for a few frames of a stream that is never cleared, and no more.
LCD_QUERY_BUFFER_LIMIT = 65536

# A WRITE command may carry one of the run's own fields: 'SN:{ProductSerial}' goes
# out as 'SN:123456789'. The names are GET_INFO's, matched the same way.
RUN_PLACEHOLDER_PATTERN = re.compile(r'\{([^{}]+)\}')


class OperatorPrompter:
    """What the runner needs to be able to ask the operator.

    The Run page implements it (ui/prompts.py); every method blocks the runner
    thread until the operator has answered. Kept here so the engine stays free of
    Qt and a test can pass in its own answers.
    """

    def confirm(self, message):
        """True when the operator accepted, False when they cancelled."""
        raise NotImplementedError

    def input_text(self, prompt):
        """The text the operator typed, or None when they cancelled."""
        raise NotImplementedError

    def visual_check(self, image_path, prompt_text=None):
        """True when the operator passed the picture, False when they failed it.

        prompt_text replaces the standard sentence when the step gives one.
        """
        raise NotImplementedError

    def button_check(self, images, durations):
        """Show the button hint; close() on the returned handle takes it down."""
        raise NotImplementedError

    def hint(self, message):
        """Show a one-line hint; close() on the returned handle takes it down."""
        raise NotImplementedError

    def gif_hint(self, gif_path):
        """Loop a GIF while the run waits; close() on the handle takes it down."""
        raise NotImplementedError

    def pause_after_step(self, message):
        """'next', 'continue' (this run only) or 'stop'."""
        raise NotImplementedError


class NoPrompter(OperatorPrompter):
    """Stand-in for a runner with no Run page: a step that asks is a failed step.

    Answering by itself would turn an unattended run into one that quietly passes
    the steps a human was supposed to look at.
    """

    def confirm(self, message):
        """Refuse: there is nobody to answer a CONFIRM step."""
        raise Exception("CONFIRM needs the Run page to ask the operator")

    def input_text(self, prompt):
        """Refuse: there is nobody to type an INPUT answer."""
        raise Exception("INPUT needs the Run page to ask the operator")

    def visual_check(self, image_path, prompt_text=None):
        """Refuse: there is nobody to judge a VISUAL_CHECK picture."""
        raise Exception("VISUAL_CHECK needs the Run page to show the image")

    def button_check(self, images, durations):
        """Refuse: there is no window to show a BUTTON_CHECK hint in."""
        raise Exception("BUTTON_CHECK needs the Run page to show the hint")

    def hint(self, message):
        """Refuse: there is no window to show a WAIT_DEVICE hint in."""
        raise Exception("WAIT_DEVICE needs the Run page to show its hint")

    def gif_hint(self, gif_path):
        """Refuse: there is no window to loop a WAIT_UPS GIF in."""
        raise Exception("WAIT_UPS needs the Run page to show the GIF")

    def pause_after_step(self, message):
        """Never pause: step-through debugging is a Run page feature."""
        return "next"


class TestRunner:
    """Runs one TestRun on its own thread: step by step, judging each reply.

    Every reported event (a step's result, progress, the finished run) goes out
    through the callbacks the station passed in; the runner itself owns no window
    and no device, it only borrows the device manager for the length of a step.
    """

    WAIT_POLL_INTERVAL_SEC = 1.0

    # How often the button check looks for new bytes. Short, because it is only asking
    # the driver for what is already buffered - nothing is written to the port.
    READ_POLL_INTERVAL_SEC = 0.05

    # How often the wait-for-device check re-lists the serial ports. Slower than the
    # read poll: this goes out to the OS, not to a buffer that is already there.
    DEVICE_POLL_INTERVAL_SEC = 0.5

    # MCP_READ_DSP throws its first reading away and judges the second one, taken
    # this long after the first.
    MCP_READ_DSP_SETTLE_SEC = 5.0

    # How long the BQ chip may take to finish an OTP subcommand before the step
    # fails. The chip clears the subcommand registers when it is done.
    OTP_SUBCOMMAND_TIMEOUT_SEC = 0.5

    # action -> handler method name (each handler takes step, result, limits)
    ACTION_HANDLERS = {
        "SLEEP": "_run_sleep_step",
        "MCP_READ": "_run_mcp_step",
        "MCP_READ_DSP": "_run_mcp_step",
        "MCP_WRITE": "_run_mcp_step",
        "MCP_WRITE_SUB": "_run_mcp_write_sub_step",
        "READ_UPS": "_run_read_ups_step",
        "WAIT_UPS": "_run_wait_ups_step",
        "READ": "_run_instrument_step",
        "QUERY": "_run_instrument_step",
        "WRITE": "_run_instrument_step",
        "WAIT": "_run_instrument_step",
        "BPS_READ": "_run_bps_read_step",
        "BPS_WRITE": "_run_bps_write_step",
        "CALCULATE": "_run_calculate_step",
        "TO_BYTE": "_run_to_byte_step",
        "PACK_FLOAT": "_run_pack_float_step",
        "COMPARE": "_run_compare_step",
        "GET_INFO": "_run_get_info_step",
        "WRITE_SERIAL": "_run_write_serial_step",
        "READ_SERIAL": "_run_read_serial_step",
        "WRITE_OTP": "_run_write_otp_step",
        "CHECK_CONNECTION": "_run_check_connection_step",
        "CHECK_PF": "_run_check_pf_step",
        "CHECK_SAFETY_A": "_run_check_safety_a_step",
        "FLASH_IMAGE": "_run_flash_image_step",
        "GET_RAW_ADC": "_run_get_raw_adc_step",
        "GET_ADC": "_run_get_adc_step",
        "CAL_BOARD_OFFSET": "_run_cal_board_offset_step",
        "DSP_WRITE_SERIAL": "_run_dsp_write_serial_step",
        "DSP_READ_SERIAL": "_run_dsp_read_serial_step",
        "CAL_CC_OFFSET": "_run_cal_cc_offset_step",
        "CAL_CCC": "_run_cal_ccc_step",
        "CAL_TEMP": "_run_cal_temp_step",
        "CAL_VOL": "_run_cal_vol_step",
        "CAL_CURR": "_run_cal_curr_step",
        "WAIT_DEVICE": "_run_wait_device_step",
        "BUTTON_CHECK": "_run_button_check_step",
        "LCD_QUERY": "_run_lcd_query_step",
        "LCD_QUERY_CAL": "_run_lcd_query_cal_step",
        # The same action under two spellings: the step table may say either.
        "SERIAL_QUERY": "_run_serial_query_step",
        "CHECK_OUTPUT": "_run_serial_query_step",
        "HEX2BYTE": "_run_hex_to_byte_step",
        "TOGGLE": "_run_toggle_step",
        "INPUT": "_run_input_step",
        "CONFIRM": "_run_confirm_step",
        "VISUAL_CHECK": "_run_visual_check_step",
        "SCRIPTING": "_run_scripting_step",
    }

    # BQ76952 (0x08) temperature sensors: the DF register that takes the offset and
    # the RAM register the chip reports the reading in.
    TEMP_SENSORS = {
        "INTTEMP": {"calibration": 0x91CA, "reading": 0x68},
        "TS1": {"calibration": 0x91CE, "reading": 0x70},
        "TS2": {"calibration": 0x91CF, "reading": 0x72},
        "TS3": {"calibration": 0x91D0, "reading": 0x74},
        "ALERT": {"calibration": 0x91CD, "reading": 0x6E},
        "HDQ": {"calibration": 0x91D1, "reading": 0x76},
        "CFETOFF": {"calibration": 0x91CB, "reading": 0x6A},
        "DFETOFF": {"calibration": 0x91CC, "reading": 0x6C},
        "DCHG": {"calibration": 0x91D2, "reading": 0x78},
        "DDSG": {"calibration": 0x91D3, "reading": 0x7A},
    }

    # The pack-level voltage sensors on the same chip, and the CC gain register each
    # one is calibrated through.
    VOLT_SENSORS = {
        "pack": {"ccgain_addr": 0x91A0, "read_addr": 0x46},
        "tos": {"ccgain_addr": 0x91A2, "read_addr": 0x48},
        "ld": {"ccgain_addr": 0x91A4, "read_addr": 0x4A},
    }

    # The BQ34110's (0x55) two temperature channels: the RAM register it reports and
    # the DF register that holds the offset.
    FG_TEMP_SENSORS = {
        "INTTEMP": {"raw_count_reg": 0x7E, "calibration_reg": 0x400D},
        "EXTTEMP": {"raw_count_reg": 0x80, "calibration_reg": 0x400E},
    }

    # Permanent-fail flags: the code a step names, and where the chip reports it.
    PF_BITS = {
        "CUDEP": (0x0B, 7), "SOTF": (0x0B, 6), "SOT": (0x0B, 4), "SOCD": (0x0B, 3),
        "SOCC": (0x0B, 2), "SOV": (0x0B, 1), "SUV": (0x0B, 0),
        "SCDL": (0x0D, 7), "VIMA": (0x0D, 4), "VIMR": (0x0D, 3), "2LVL": (0x0D, 2),
        "DFETF": (0x0D, 1), "CFETF": (0x0D, 0),
        "CMDF": (0x0F, 7), "HWMX": (0x0F, 6), "VSSF": (0x0F, 5), "VREF": (0x0F, 4),
        "LFOF": (0x0F, 3), "IRMF": (0x0F, 2), "DRMF": (0x0F, 1), "OTPF": (0x0F, 0),
        "TOSF": (0x11, 0),
    }

    # Safety-A flags: the code a step names, and its bit in 0x02 (alert) and 0x03
    # (status).
    SAFETY_A_BITS = {"CUV": 2, "COV": 3, "OCC": 4, "OCD1": 5, "OCD2": 6, "SCD": 7}

    def __init__(self, device_manager, log_fn, on_step, on_progress, on_finished,
                 on_wait=None, prompter=None, pause_each_step=False, pause_from_step=1):
        """Store the callbacks and the debug pause settings; no run starts here.

        `on_wait` shows a one-line waiting hint, `prompter` answers the steps that
        ask the operator, and `pause_each_step` / `pause_from_step` are the Run
        page's Debug Mode: pause after every step, or from that step number on.
        """
        self.device_manager = device_manager
        self._log = log_fn
        self._on_step = on_step
        self._on_progress = on_progress
        self._on_finished = on_finished
        self._on_wait = on_wait or (lambda _message: None)
        self._prompter = prompter or NoPrompter()
        # Debug only: stop after every step and wait for the operator. Cleared by
        # "continue" in the pause dialog, for the rest of this run.
        self._pause_each_step = bool(pause_each_step)
        # Debug Mode "From Step": the first step number that pauses after it runs.
        self._pause_from_step = max(1, int(pause_from_step or 1))

        self._active_run = None
        self._limits = {}
        self._abort = threading.Event()
        self._thread_lock = threading.RLock()
        self._worker = None

    # -- lifecycle ------------------------------------------------------

    @property
    def is_running(self) -> bool:
        """True while the runner thread is alive."""
        with self._thread_lock:
            return bool(self._worker and self._worker.is_alive())

    def start(self, test_run: TestRun, limits: dict = None) -> bool:
        """Start `test_run` on a new thread; False when a run is already going."""
        with self._thread_lock:
            if self._worker and self._worker.is_alive():
                self._log("[Runner] Start rejected: a run is already active", "WARNING")
                return False
            self._abort.clear()
            self._active_run = test_run
            self._limits = dict(limits or {})
            test_run.metadata["RunStatus"] = "RUNNING"
            self._worker = threading.Thread(target=self._run_test, args=(test_run,),
                                            name="TestRunner", daemon=True)
            worker = self._worker

        self._log(f"[Runner] Run started: run_id={test_run.run_id}, "
                  f"steps={len(test_run.steps)}", "INFO")
        worker.start()
        return True

    def stop(self, wait: bool = False, timeout: float = 5.0):
        """Ask the run to stop at its next checkpoint; `wait` joins the thread briefly."""
        self._log("[Runner] Stop requested", "WARNING")
        self._abort.set()
        if wait:
            with self._thread_lock:
                worker = self._worker
            if worker and worker.is_alive() and worker is not threading.current_thread():
                worker.join(timeout=timeout)

    def _should_abort(self) -> bool:
        """True once stop() has asked the run to stop."""
        return self._abort.is_set()

    # -- the run --------------------------------------------------------

    def _run_test(self, test_run: TestRun):
        """Runner thread body: execute the main steps, then the FINAL teardown steps.

        Steps with OnFail=FINAL are held back and run in the finally block, so a
        program can always switch its loads off; they never change the verdict.
        """
        limits = dict(self._limits)
        total_steps = sum(1 for step in test_run.steps if step.enabled)
        completed = 0
        main_steps = [s for s in test_run.steps if s.enabled and s.on_fail.upper() != "FINAL"]
        final_steps = [s for s in test_run.steps if s.enabled and s.on_fail.upper() == "FINAL"]

        try:
            self._prepare_mcp_slaves(test_run)

            for step in main_steps:
                if step.required_pass_steps:
                    missing = self._first_unmet_dependency(test_run, step)
                    if missing is not None:
                        step_result = StepResult(
                            step_number=step.step_number, device=step.device,
                            action=step.action, command=step.command, result="FAIL",
                            info=missing, test_item=step.test_item,
                            test_description=step.test_description)
                        self._log(f"[Runner] Step {step.step_number} dependency failed: {missing}",
                                  "WARNING")
                        test_run.results.append(step_result)
                        completed += 1
                        self._report_progress(completed, total_steps)
                        self._on_step(step_result)
                        test_run.overall_result = False
                        if step.on_fail.upper() == "STOP":
                            test_run.metadata["RunStatus"] = "FAIL"
                            break
                        continue

                if self._should_abort():
                    test_run.overall_result = False
                    test_run.metadata["RunStatus"] = "ABORTED"
                    self._log(f"[Runner] Run aborted: run_id={test_run.run_id}", "WARNING")
                    break

                self._log(f"[Runner] Step {step.step_number} started: device={step.device}, "
                          f"action={step.action}, command={step.command}", "INFO")
                step_result = self._execute_step(step, limits)
                completed += 1
                self._report_progress(completed, total_steps)
                test_run.results.append(step_result)
                self._on_step(step_result)
                self._log(f"[Runner] Step {step.step_number} done: result={step_result.result}, "
                          f"info={step_result.info}", "INFO")

                if step_result.result == "FAIL":
                    test_run.overall_result = False
                    if step.on_fail.upper() == "STOP":
                        test_run.metadata["RunStatus"] = "FAIL"
                        break

                # Debug step-through. After the FAIL handling, so a step that already
                # stopped the run is not asked about.
                self._pause_after_step(step_result)

            if test_run.metadata.get("RunStatus") == "RUNNING":
                if self._should_abort():
                    test_run.overall_result = False
                    test_run.metadata["RunStatus"] = "ABORTED"
                else:
                    test_run.metadata["RunStatus"] = "PASS" if test_run.overall_result else "FAIL"
        except Exception as exc:
            test_run.overall_result = False
            if test_run.metadata.get("RunStatus") != "ABORTED":
                test_run.metadata["RunStatus"] = "FAIL"
            self._log(f"[Runner] Run failed: run_id={test_run.run_id}, error={exc}", "ERROR")
        finally:
            try:
                self._run_final_steps(test_run, final_steps, limits, total_steps, completed)
            except Exception as exc:
                self._log(f"[Runner] FINAL steps failed: error={exc}", "WARNING")
            self._cleanup_mcp_slaves()
            status = test_run.metadata.get("RunStatus", "UNKNOWN")
            self._log(f"[Runner] Run finished: run_id={test_run.run_id}, status={status}",
                      "INFO")
            self._active_run = None
            with self._thread_lock:
                self._worker = None
            self._on_finished(test_run)

    @staticmethod
    def _first_unmet_dependency(test_run: TestRun, step: TestStep):
        """Why a dependency step blocks this one, or None when all of them passed."""
        for required in step.required_pass_steps:
            found = next((sr for sr in test_run.results if sr.step_number == required), None)
            if found is None:
                return (f"Dependency step {required} was not executed "
                        "(disabled or skipped)")
            if found.result != "PASS":
                return f"Dependency step {required} did not PASS (result: {found.result})"
        return None

    def _run_final_steps(self, test_run, final_steps, limits, total_steps, completed):
        """Teardown steps always run; a failure only warns and does not fail the run."""
        for step in final_steps:
            self._log(f"[Runner] FINAL step {step.step_number} started: device={step.device}",
                      "INFO")
            try:
                step_result = self._execute_step(step, limits)
                completed += 1
                self._report_progress(completed, total_steps)
                test_run.results.append(step_result)
                self._on_step(step_result)
                if step_result.result == "FAIL":
                    self._log(f"[Runner] FINAL step {step.step_number} failed (ignored): "
                              f"{step_result.info}", "WARNING")
            except Exception as exc:
                self._log(f"[Runner] FINAL step {step.step_number} error (ignored): {exc}",
                          "WARNING")
        return completed

    def _report_progress(self, completed, total):
        """Pass the step counter on to the progress bar."""
        self._on_progress(completed, total)

    # -- one step -------------------------------------------------------

    def _execute_step(self, step: TestStep, limits) -> StepResult:
        """Run one step's handler and return its StepResult, never raising.

        An exception from the handler becomes a FAIL result with the message as its
        info, so one bad step cannot take the run's thread down.
        """
        result = StepResult(
            step_number=step.step_number,
            device=step.device,
            action=step.action.upper(),
            command=step.command or "",
            timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            result="N/A",
            info="",
            test_item=step.test_item,
            test_description=step.test_description,
        )

        try:
            handler_name = self.ACTION_HANDLERS.get(step.action.upper())
            if handler_name is None:
                raise Exception(f"Unsupported action '{step.action}'")
            getattr(self, handler_name)(step, result, limits)

            if step.action.upper() != "SLEEP" and step.delay_sec and step.delay_sec > 0:
                time.sleep(step.delay_sec)

        except Exception as exc:
            result.result = "FAIL"
            result.info = str(exc)
            self._log(f"[Runner] Step {step.step_number} failed: {exc}", "ERROR")

        return result

    def _apply_evaluation(self, result: StepResult, eval_data: dict):
        """Copy a TestStep.evaluate() answer onto the StepResult being built."""
        result.result = eval_data['result']
        result.info = eval_data['info']
        measurements = eval_data.get('measurements', [])
        result.measurement_items = [m.get('item', '') for m in measurements]
        result.measurement_values = [m.get('value') for m in measurements]
        result.measurement_units = [m.get('unit', '') for m in measurements]
        result.lower_limits = [m.get('lower_limit') for m in measurements]
        result.upper_limits = [m.get('higher_limit') for m in measurements]
        result.metadata['all_measurements'] = measurements

    def _evaluate_step(self, step: TestStep, response: str, limits: dict):
        """Evaluate a response with this run's fields already in the criteria."""
        criteria = [self._resolve_run_placeholders(c) for c in step.pass_criteria]
        return step.evaluate(response, limits, criteria)

    # -- MCP slave preload ----------------------------------------------

    def _prepare_mcp_slaves(self, test_run: TestRun):
        """Open every I2C target the program names up front, so a bad address fails early."""
        addresses = []
        for step in test_run.steps:
            if not step.enabled:
                continue
            if step.action.upper() not in ("MCP_READ", "MCP_READ_DSP", "MCP_WRITE",
                                           "WRITE_SERIAL",
                                           "READ_SERIAL", "DSP_WRITE_SERIAL",
                                           "DSP_READ_SERIAL", "WRITE_OTP",
                                           "CHECK_CONNECTION"):
                continue
            address = expr.parse_mcp_device_address(step.device)
            if address is not None:
                addresses.append(address)

        if not addresses:
            return
        if not self.device_manager.mcp.prepare_slaves_from_steps(addresses):
            raise Exception("Failed to prepare MCP slaves from the test steps")

    def _cleanup_mcp_slaves(self):
        """Close the preloaded I2C targets once the run is over."""
        try:
            self.device_manager.mcp.close_all_slaves()
        except Exception as exc:
            self._log(f"[Runner] MCP cleanup failed: {exc}", "ERROR")

    def _mcp_adapter(self):
        """The live MCP2221 service, or an error when the bridge is not connected."""
        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")
        return adapter

    # -- handlers -------------------------------------------------------

    def _run_sleep_step(self, step, result, limits=None):
        """SLEEP: wait the Command's seconds; the step itself always reports N/A."""
        delay = float(step.command or "0")
        time.sleep(delay)
        result.result = "N/A"
        result.info = f"Waited {delay} second(s)"

    def _run_mcp_step(self, step, result, limits):
        """MCP_READ / MCP_READ_DSP / MCP_WRITE: one register exchange with an I2C chip."""
        action = step.action.upper()
        device_name = step.device
        cmd = step.command or ""
        adapter = self._mcp_adapter()

        # Command format:
        #   MCP_READ  -> reg,len[,reg_bytes],reg_byte_order
        #   MCP_READ_DSP is the same command, read twice with a pause in between
        #   MCP_WRITE -> reg,data[,reg_bytes],reg_byte_order
        # with the address in the Device column (MCP:0x08) or, in the legacy
        # form, as a leading cmd field: addr,reg,....
        parts = [p.strip() for p in cmd.split(",") if p.strip()]
        if len(parts) < 3:
            raise Exception(f"Invalid MCP command format: '{cmd}'")

        step_addr = expr.parse_mcp_device_address(device_name)

        has_addr_in_command = False
        if len(parts) in (4, 5):
            try:
                command_addr = int(parts[0], 0)
            except ValueError:
                has_addr_in_command = False
            else:
                if step_addr is not None and command_addr != step_addr:
                    raise Exception(
                        f"MCP address mismatch: Device column={step_addr}, "
                        f"command column={command_addr}")
                has_addr_in_command = True

        if has_addr_in_command:
            addr = int(parts[0], 0)
            value_start_idx = 1
        else:
            if step_addr is None:
                raise Exception("MCP device address not found. Use Device='MCP:0x..' "
                                f"or the legacy command with an address: '{cmd}'")
            addr = step_addr
            value_start_idx = 0

        try:
            reg = int(parts[value_start_idx], 0)
        except ValueError:
            raise Exception(f"Invalid register in MCP command: '{cmd}'")

        expected_lengths = (3, 4) if not has_addr_in_command else (4, 5)
        if len(parts) not in expected_lengths:
            raise Exception(
                f"Invalid {action} format: '{cmd}'. Expected "
                "'<Register Address>,<Length or Data>[,<Register Bytes>],<Register Byte Order>'")

        reg_bytes = 1
        byte_order_index = value_start_idx + 2
        if len(parts) == value_start_idx + 4:
            try:
                reg_bytes = int(parts[value_start_idx + 2], 0)
            except ValueError:
                raise Exception(f"Invalid register bytes in {action} command: '{cmd}'")
            byte_order_index = value_start_idx + 3
        reg_byte_order = expr.normalize_byte_order(parts[byte_order_index],
                                                  field_name="Register Byte Order")

        if action in ("MCP_READ", "MCP_READ_DSP"):
            try:
                length = int(parts[value_start_idx + 1], 0)
            except ValueError:
                raise Exception(f"Invalid {action} length in command: '{cmd}'")
            time.sleep(0.1)
            if action == "MCP_READ_DSP":
                # The first reading is thrown away; only the one taken after the
                # settle time is judged and reported.
                adapter.read_register(addr, reg, length, reg_bytes, reg_byte_order)
                time.sleep(self.MCP_READ_DSP_SETTLE_SEC)
            value = adapter.read_register(addr, reg, length, reg_bytes, reg_byte_order)
            if value is None:
                result.result = "FAIL"
                result.info = (f"MCP read failed: addr={addr}, reg={reg}, len={length}, "
                               f"reg_bytes={reg_bytes}, reg_byte_order={reg_byte_order}")
                return
            result.response = str(value)
            self._apply_evaluation(result, self._evaluate_step(step, result.response, limits))
            return

        # MCP_WRITE
        data_token = parts[value_start_idx + 1]
        reference_match = re.fullmatch(r'\[(\d+)\]', data_token)
        if not reference_match:
            try:
                data_val = int(data_token, 0)
            except ValueError:
                raise Exception(f"Invalid data value in MCP_WRITE: '{cmd}'")
            success = adapter.write_register(addr, reg, data_val, reg_bytes, reg_byte_order)
            result.result = "PASS" if success else "FAIL"
            result.info = (f"MCP write to addr={addr}, reg={reg}: {data_val}, "
                           f"reg_bytes={reg_bytes}, reg_byte_order={reg_byte_order}")
            return

        step_number = int(reference_match.group(1))
        active_run = self._active_run
        try:
            byte_values, source_meta = expr.resolve_byte_payload_reference(active_run, data_token)
        except Exception as byte_exc:
            try:
                numeric_value, measurement = expr.resolve_measurement_reference(active_run, data_token)
            except Exception as numeric_exc:
                raise Exception(
                    f"Referenced step {step_number} is not writable by MCP_WRITE. Expected a "
                    "TO_BYTE/PACK_FLOAT byte payload or exactly one numeric measurement. "
                    f"Byte error: {byte_exc}; Numeric error: {numeric_exc}")

            if not float(numeric_value).is_integer():
                raise Exception(f"Referenced step {step_number} numeric value must be an "
                                f"integer for MCP_WRITE: {numeric_value}")
            data_val = int(numeric_value)
            success = adapter.write_register(addr, reg, data_val, reg_bytes, reg_byte_order)
            result.result = "PASS" if success else "FAIL"
            result.info = (f"MCP write to addr={addr}, reg={reg}: {data_val} "
                           f"(from step [{step_number}]), reg_bytes={reg_bytes}, "
                           f"reg_byte_order={reg_byte_order}")
            result.metadata['mcp_write_source'] = {
                'mode': 'numeric_reference', 'step_number': step_number, 'value': data_val,
                'measurement_item': measurement.get('item', ''),
                'measurement_unit': measurement.get('unit', ''),
            }
            return

        if not byte_values:
            raise Exception(f"Referenced step {step_number} produced no byte payload")

        write_ok = True
        for index, byte_val in enumerate(byte_values):
            if not adapter.write_register(addr, reg + index, int(byte_val), reg_bytes, reg_byte_order):
                write_ok = False
                break

        result.result = "PASS" if write_ok else "FAIL"
        result.info = (f"MCP sequential write to addr={addr}, start_reg={reg}, "
                       f"bytes={byte_values}, reg_bytes={reg_bytes}, "
                       f"reg_byte_order={reg_byte_order}")
        result.metadata['mcp_write_source'] = {
            'mode': 'byte_payload_reference', 'step_number': step_number,
            'byte_values': [int(v) for v in byte_values], 'byte_count': len(byte_values),
            'source_action': source_meta.get('action', ''), 'payload': source_meta,
        }

    def _run_read_ups_step(self, step, result, limits):
        """READ_UPS: read one field out of the UPS binary packet stream."""
        adapter = self._ups_adapter(step)
        value = adapter.read_ups_value((step.command or "").strip(),
                                      should_abort=self._should_abort)
        if value is None:
            if self._should_abort():
                result.result = "N/A"
                result.info = "READ_UPS aborted"
                return
            raise Exception("READ_UPS did not return a value")
        result.response = str(value)
        self._apply_evaluation(result, self._evaluate_step(step, result.response, limits))

    def _run_wait_ups_step(self, step, result, limits):
        """WAIT_UPS: poll one UPS field until its PassCriteria passes or the timeout ends."""
        adapter = self._ups_adapter(step)
        field_name, timeout_sec, gif_name = self._parse_wait_ups_command(step.command or "")
        if not step.pass_criteria or all(not c.strip() for c in step.pass_criteria):
            raise Exception("WAIT_UPS action requires PassCriteria")
        gif_path = (self._find_program_image(gif_name, WAIT_UPS_GIF_SUFFIXES)
                    if gif_name else None)
        self._log(f"[Runner] WAIT_UPS started: step={step.step_number}, field={field_name}, "
                  f"timeout={timeout_sec}s, gif={gif_name or '-'}", "INFO")
        hint = self._prompter.gif_hint(gif_path) if gif_path is not None else None
        try:
            self._run_wait_loop(
                result, step,
                lambda: adapter.read_ups_value(field_name, should_abort=self._should_abort),
                limits, timeout_sec, "WAIT_UPS")
        finally:
            if hint is not None:
                hint.close()

    def _ups_adapter(self, step):
        """The UPS connection, refusing a step that names any other device."""
        resolved = self.device_manager.resolve_step_device_name(step.device)
        if resolved != "UPS":
            raise Exception(f"{step.action.upper()} is only available for Device='UPS'")
        adapter = self.device_manager.get_adapter(resolved)
        if not adapter:
            raise Exception("Device adapter not found for UPS")
        return adapter

    def _run_instrument_step(self, step, result, limits):
        """WRITE / WAIT / QUERY / READ: one text exchange with a serial or VISA device."""
        action = step.action.upper()
        cmd = step.command or ""
        resolved = self.device_manager.resolve_step_device_name(step.device)
        if not resolved:
            raise Exception(f"Unknown device name in step: {step.device}")

        adapter = self.device_manager.get_adapter(resolved)
        if not adapter:
            raise Exception(f"Device adapter not found for {step.device} "
                            f"(resolved to {resolved})")

        if action == "WRITE":
            payload = self._write_byte_payload(cmd)
            if payload is not None:
                adapter.write_bytes(payload)
                result.response = payload.hex().upper()
                result.result = "PASS"
                result.info = (f"Sent {len(payload)} byte(s) to {resolved} from step "
                               f"{cmd.strip()}: {result.response}")
                return
            text = self._resolve_run_placeholders(cmd)
            adapter.write(text)
            result.result = "PASS"
            result.info = f"Command sent: {text}"
            return

        if action == "WAIT":
            query_cmd, timeout_sec = self._parse_wait_command(cmd)
            if not step.pass_criteria or all(not c.strip() for c in step.pass_criteria):
                raise Exception("WAIT action requires PassCriteria")
            self._log(f"[Runner] WAIT started: step={step.step_number}, query={query_cmd}, "
                      f"timeout={timeout_sec}s", "INFO")
            self._run_wait_loop(result, step, lambda: adapter.query(query_cmd), limits,
                                timeout_sec, "WAIT")
            return

        response = adapter.query(cmd) if action == "QUERY" else adapter.read()
        result.response = response
        self._apply_evaluation(result, self._evaluate_step(step, response, limits))

    def _run_calculate_step(self, step, result, limits):
        """CALCULATE: substitute earlier readings into the expression, then evaluate it."""
        expression = (step.command or "").strip()
        if expression.startswith('='):
            expression = expression[1:].strip()
        if not expression:
            raise Exception("CALCULATE requires a math expression")

        substituted, source_measurements = expr.substitute_measurement_references(
            self._active_run, expression)
        normalized = expr.normalize_calculate_expression(substituted)
        try:
            calculated = expr.evaluate_calculate_expression(normalized)
        except ZeroDivisionError:
            raise Exception("CALCULATE division by zero")
        except Exception as exc:
            raise Exception(f"Invalid CALCULATE expression '{expression}': {exc}")

        if not isinstance(calculated, (int, float)):
            raise Exception(f"CALCULATE did not produce a numeric result: '{expression}'")

        measurement_name, measurement_unit = expr.resolve_output_measurement_format(
            step, default_name="Calculated")
        result.response = str(calculated)
        self._apply_evaluation(result, self._evaluate_step(step, result.response, limits))
        prefix = f"CALCULATE {expression} = {calculated}"
        result.info = f"{prefix}; {result.info}" if result.info else prefix
        result.measurement_items = result.measurement_items or [measurement_name]
        result.measurement_units = result.measurement_units or [measurement_unit]
        result.metadata['source_measurements'] = source_measurements

    def _run_to_byte_step(self, step, result, limits=None):
        """TO_BYTE: pack a number into bytes (data,length,byteorder,signed) for WRITE."""
        command = (step.command or "").strip()
        parts = [p.strip() for p in command.split(",") if p.strip()]
        if len(parts) != 4:
            raise Exception(f"Invalid TO_BYTE format: '{command}'. "
                            "Expected 'data,length,byteorder,signed'")

        data_token, length_token, byte_order_token, signed_token = parts
        data_value = expr.parse_to_byte_data_value(self._active_run, data_token)
        try:
            length = int(length_token, 0)
        except ValueError:
            raise Exception(f"Invalid TO_BYTE length: '{length_token}'")
        if length <= 0:
            raise Exception("TO_BYTE length must be > 0")
        byte_order = expr.normalize_byte_order_strict(byte_order_token, field_name="TO_BYTE byteorder")
        signed_value, signed_text = expr.normalize_signed_flag(signed_token)

        try:
            payload = data_value.to_bytes(length, byteorder=byte_order, signed=signed_value)
        except OverflowError as exc:
            raise Exception(f"TO_BYTE overflow: data={data_value}, length={length}, "
                            f"byteorder={byte_order}, signed={signed_text}. {exc}")

        byte_values = [int(b) for b in payload]
        hex_text = payload.hex().upper()
        result.response = hex_text
        result.result = "PASS"
        result.info = (f"TO_BYTE data={data_value}, length={length}, byteorder={byte_order}, "
                       f"signed={signed_text} -> {hex_text}")
        result.metadata['byte_payload'] = {'action': 'TO_BYTE', 'bytes': byte_values,
                                           'hex': hex_text, 'length': int(length)}
        result.metadata['to_byte'] = {
            'source_value': int(data_value), 'length': int(length), 'byteorder': byte_order,
            'signed': bool(signed_value), 'signed_text': signed_text,
            'bytes': byte_values, 'hex': hex_text,
        }

    def _run_hex_to_byte_step(self, step, result, limits=None):
        """Turn a hex string into a byte payload that WRITE can send.

        A frame captured from another device is replayed byte for byte this way - the
        0x00 bytes and the absent terminator are the point. The hex lives in the
        Command column rather than in WRITE's, because a WRITE command like '12' is a
        perfectly good hex byte as well as a decimal control value: nothing here ever
        guesses which one was meant.
        """
        command = (step.command or "").strip()
        if not command:
            raise Exception("HEX2BYTE requires hex bytes in the Command column")

        normalized = self._normalize_hex(command)
        try:
            payload = bytes.fromhex(normalized)
        except ValueError as exc:
            raise Exception(f"Invalid HEX2BYTE data: '{command}'. {exc}")

        if not payload:
            raise Exception("HEX2BYTE produced no bytes")

        byte_values = [int(b) for b in payload]
        hex_text = payload.hex().upper()
        result.response = hex_text
        result.result = "PASS"
        result.info = f"HEX2BYTE {len(byte_values)} byte(s) -> {hex_text}"
        result.metadata['byte_payload'] = {'action': 'HEX2BYTE', 'bytes': byte_values,
                                           'hex': hex_text, 'length': len(byte_values)}

    @staticmethod
    def _normalize_hex(command: str) -> str:
        """Hex as people write it down: spaces, commas and 0x prefixes are all fine."""
        text = re.sub(r'0[xX]', ' ', command)
        text = re.sub(r'[,;:_|]', ' ', text)
        text = re.sub(r'\s+', ' ', text).strip()

        # Fromhex takes an even number of digits; an odd one is a copy/paste slip and
        # worth saying plainly rather than letting it shift every byte after it.
        if len(text.replace(' ', '')) % 2:
            raise Exception(f"HEX2BYTE needs an even number of hex digits, got "
                            f"{len(text.replace(' ', ''))}")
        return text

    def _write_byte_payload(self, command):
        """The bytes a WRITE sends when its command is '[n]', or None for text.

        '[n]' is a reference to a step that produced a byte payload - HEX2BYTE,
        TO_BYTE or PACK_FLOAT - the same way MCP_WRITE reads its data. A command that
        is not a bare reference is sent as text, exactly as before.
        """
        text = (command or "").strip()
        if not re.fullmatch(r'\[\d+\]', text):
            return None
        byte_values, _meta = expr.resolve_byte_payload_reference(self._active_run, text)
        return bytes(byte_values)

    def _run_pack_float_step(self, step, result, limits=None):
        """PACK_FLOAT: struct-pack a float (format,data) into a byte payload for WRITE."""
        command = (step.command or "").strip()
        parts = [p.strip() for p in command.split(",", 1)]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception(f"Invalid PACK_FLOAT format: '{command}'. Expected 'format,data'")
        fmt = expr.normalize_pack_float_format(parts[0])
        data_value = expr.parse_pack_float_data_value(self._active_run, parts[1])

        try:
            packed = struct.pack(fmt, float(data_value))
        except (struct.error, ValueError, OverflowError) as exc:
            raise Exception(f"PACK_FLOAT failed: format={fmt}, data={data_value}. {exc}")

        byte_values = [int(b) for b in packed]
        hex_text = packed.hex().upper()
        result.response = hex_text
        result.result = "PASS"
        result.info = f"PACK_FLOAT format={fmt}, data={float(data_value)} -> {hex_text}"
        result.metadata['byte_payload'] = {'action': 'PACK_FLOAT', 'bytes': byte_values,
                                           'hex': hex_text, 'length': len(byte_values)}
        result.metadata['pack_float'] = {'format': fmt, 'source_value': float(data_value),
                                         'bytes': byte_values, 'hex': hex_text}

    def _run_compare_step(self, step, result, limits=None):
        """COMPARE: judge two earlier measurements against each other, within a tolerance."""
        command = (step.command or "").strip()
        if not command:
            raise Exception("COMPARE requires a comparison expression")
        if re.search(r'[\+\-\*/]', command):
            raise Exception("COMPARE does not allow arithmetic operators. "
                            "Use CALCULATE first for math")
        match = re.fullmatch(r'\s*(\[\d+\])\s*(==|!=|>=|<=|>|<)\s*(\[\d+\])\s*', command)
        if not match:
            raise Exception(f"Invalid COMPARE expression: '{command}'. "
                            "Expected format like [4]<[5]")
        left_ref, operator, right_ref = match.groups()
        left_value, left_measurement = expr.resolve_measurement_reference(self._active_run, left_ref)
        right_value, right_measurement = expr.resolve_measurement_reference(self._active_run, right_ref)
        tolerance = expr.parse_compare_tolerance(step.pass_criteria)

        passed = expr.evaluate_comparison(left_value, right_value, operator, tolerance)
        result.response = f"{left_value}{operator}{right_value}"
        result.result = "PASS" if passed else "FAIL"
        result.info = (f"COMPARE {left_ref}{operator}{right_ref} -> {left_value} {operator} "
                       f"{right_value} (tolerance={tolerance}) {'OK' if passed else 'FAIL'}")
        result.measurement_items = [left_measurement.get('item', left_ref),
                                    right_measurement.get('item', right_ref)]
        result.measurement_values = [left_value, right_value]
        result.measurement_units = [left_measurement.get('unit', ''),
                                    right_measurement.get('unit', '')]
        result.lower_limits = [None, None]
        result.upper_limits = [None, None]
        result.metadata['all_measurements'] = [
            {'item': result.measurement_items[0], 'unit': result.measurement_units[0],
             'value': left_value, 'lower_limit': None, 'higher_limit': None},
            {'item': result.measurement_items[1], 'unit': result.measurement_units[1],
             'value': right_value, 'lower_limit': None, 'higher_limit': None},
        ]
        result.metadata['compare'] = {'left_step': int(left_ref[1:-1]),
                                      'right_step': int(right_ref[1:-1]),
                                      'operator': operator, 'tolerance': tolerance}

    def _run_get_info_step(self, step, result, limits=None):
        """Return a Run-page field (or the program name) as the step's value."""
        field_label = (step.command or "").strip()
        value = self._get_info_value(field_label)
        result.response = value
        result.measurement_items = [field_label]
        result.measurement_values = [value]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": field_label, "unit": "", "value": value,
             "lower_limit": None, "higher_limit": None}
        ]
        if step.pass_criteria and any(c.strip() for c in step.pass_criteria):
            eval_data = self._evaluate_step(step, value, limits)
            result.result = eval_data["result"]
            result.info = eval_data["info"]
        else:
            result.result = "PASS"
            result.info = f"{field_label} = {value}"

    def _get_info_value(self, field_name):
        """The run field a GET_INFO step names, or an error listing the supported names."""
        value = self._lookup_run_field(field_name)
        if value is None:
            raise Exception(
                f"Unknown GET_INFO field: '{field_name}'. Supported: ProductID, WorkOrder, "
                "EmployeeID, ProductSerial, StartingTimestamp, TestStepFile")
        return value

    def _lookup_run_field(self, field_name):
        """A Run-page value by the same names GET_INFO takes, or None if unknown."""
        key = re.sub(r'[^a-z0-9]', '', (field_name or "").strip().lower())
        active_run = self._active_run
        metadata = active_run.metadata if active_run else {}

        metadata_fields = {
            "productid": metadata.get("ProductID", ""),
            "workorder": metadata.get("WorkOrder", ""),
            "employeeid": metadata.get("EmployeeID", ""),
            "productserial": metadata.get("ProductSerial", ""),
            "startingtimestamp": metadata.get("StartingTimestamp", ""),
        }
        if key in metadata_fields:
            return str(metadata_fields[key])
        if key in ("teststepfile", "config", "configfile"):
            return str(metadata.get("TestStepFile", ""))
        return None

    def _resolve_run_placeholders(self, text):
        """Put the run's own fields into a WRITE command: 'SN:{ProductSerial}'.

        The names are the ones GET_INFO takes, matched the same way, so
        '{Product Serial}' works as well as '{ProductSerial}'. A name that resolves
        to nothing - or to an empty field - is left exactly as written: the log then
        shows what the step asked for instead of an empty command going out.
        """
        if not text or '{' not in text:
            return text

        def replace(match):
            """One '{Field}' placeholder: its value, or the text unchanged when unknown."""
            value = self._lookup_run_field(match.group(1))
            return match.group(0) if not value else value

        return RUN_PLACEHOLDER_PATTERN.sub(replace, text)

    def _run_write_serial_step(self, step, result, limits=None):
        """Write a serial number into the BQ chip named by the Device column."""
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("WRITE_SERIAL requires Device='MCP:0x..' to select the target chip")
        adapter = self._mcp_adapter()

        serial = self._resolve_serial_text(step.command)
        if not serial:
            raise Exception("WRITE_SERIAL requires a non-empty serial value")

        # Send subcommand 0x0070 (Write Serial) by putting its low byte in 0x3E of
        # the MAC subcommand block; the chip then takes characters at 0x40+.
        if not adapter.write_register(addr, 0x3E, 0x70):
            raise Exception("WRITE_SERIAL write failed at reg=0x3E")
        if not adapter.write_register(addr, 0x3F, 0x00):
            raise Exception("WRITE_SERIAL write failed at reg=0x3F")
        time.sleep(0.5)

        # The frame ends with 0x60 = inverted checksum (seeded with the subcommand
        # 0x70) and 0x61 = total length (subcommand + data + checksum + length).
        checksum = 0x70
        index = 0
        for index, char in enumerate(serial):
            if not adapter.write_register(addr, 0x40 + index, ord(char)):
                raise Exception(f"WRITE_SERIAL write failed at reg={0x40 + index:#x}")
            checksum += ord(char)

        checksum = (~checksum) & 0xFF
        length = index + 5
        if not adapter.write_register(addr, 0x60, checksum):
            raise Exception("WRITE_SERIAL write failed at reg=0x60")
        if not adapter.write_register(addr, 0x61, length):
            raise Exception("WRITE_SERIAL write failed at reg=0x61")

        result.response = serial
        result.result = "PASS"
        result.info = f"WRITE_SERIAL wrote '{serial}' (length={length}, checksum={checksum:#x})"

    def _resolve_serial_text(self, command: str) -> str:
        """The serial text of a WRITE_SERIAL command: a literal or '[StepNumber]'."""
        text = (command or "").strip()
        match = re.fullmatch(r'\[(\d+)\]', text)
        if not match:
            return text

        step_number = int(match.group(1))
        active_run = self._active_run
        if active_run is None:
            raise Exception("No active run available for WRITE_SERIAL step reference")
        step_result = next((sr for sr in active_run.results if sr.step_number == step_number), None)
        if step_result is None:
            raise Exception(f"Referenced step {step_number} has no result yet")
        if step_result.response is not None and str(step_result.response).strip():
            return str(step_result.response).strip()
        if step_result.measurement_values:
            return str(step_result.measurement_values[0])
        raise Exception(f"Referenced step {step_number} produced no value")

    def _run_read_serial_step(self, step, result, limits=None):
        """Read the serial number from the BQ chip named by the Device column."""
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("READ_SERIAL requires Device='MCP:0x..' to select the target chip")
        adapter = self._mcp_adapter()

        length_text = (step.command or "").strip()
        if length_text:
            try:
                length = int(length_text, 10)
            except ValueError:
                raise Exception(f"READ_SERIAL invalid length: '{length_text}'")
            if not 1 <= length <= 32:
                raise Exception(f"READ_SERIAL length must be between 1 and 32, got {length}")
        else:
            length = 11

        # Same 0x0070 MAC subcommand WRITE_SERIAL uses; the characters then read back
        # from 0x40 onwards, NUL-terminated (the chip pads the rest of the field).
        if not adapter.write_register(addr, 0x3E, 0x70):
            raise Exception("READ_SERIAL write failed at reg=0x3E")
        if not adapter.write_register(addr, 0x3F, 0x00):
            raise Exception("READ_SERIAL write failed at reg=0x3F")
        time.sleep(0.5)

        serial = ''
        for n in range(length):
            value = adapter.read_register(addr, 0x40 + n, 1)
            if value is None:
                raise Exception(f"READ_SERIAL read failed at reg={0x40 + n:#x}")
            char = chr(value)
            if char == '\x00':
                break
            serial += char

        result.response = serial
        result.measurement_items = ["Serial"]
        result.measurement_values = [serial]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": "Serial", "unit": "", "value": serial,
             "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = f"READ_SERIAL read '{serial}'"
        if step.pass_criteria and any(c.strip() for c in step.pass_criteria):
            # The read-back is judged like any other response: '=={ProductSerial}'
            # fails the step when the chip gives back a different serial.
            eval_data = self._evaluate_step(step, serial, limits)
            result.result = eval_data["result"]
            result.info = eval_data["info"]

    def _dsp_address(self, step, action: str) -> int:
        """The DSP address a DSP_*_SERIAL step names; 0x0B is the only one."""
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception(f"{action} requires Device='MCP:0x..' to select the DSP")
        if addr != dsp_sn.DSP_ADDRESS:
            raise Exception(f"{action} writes the DSP at 0x{dsp_sn.DSP_ADDRESS:02X}, "
                            f"not 0x{addr:02X}")
        return addr

    def _run_dsp_write_serial_step(self, step, result, limits=None):
        """Write the serial number into the DSP at 0x0B over the 0xB1 frame.

        The DSP replaces a stored number whether the frame asks for it or not, so
        the step is judged by the read-back and records what it replaced. The 0x1C
        view is reported but not judged: it lags behind the stored number.
        """
        addr = self._dsp_address(step, "DSP_WRITE_SERIAL")
        adapter = self._mcp_adapter()

        serial = self._resolve_serial_text(step.command)
        if not serial:
            raise Exception("DSP_WRITE_SERIAL requires a non-empty serial value")

        serial, replaced, ups = dsp_sn.write_serial(adapter, serial, addr)

        notes = []
        if replaced and replaced != serial:
            notes.append(f"replaced '{replaced}'")
        if ups is None:
            notes.append("0x1C unreadable")
        elif ups != serial[:dsp_sn.UPS_SN_LEN]:
            notes.append(f"0x1C shows '{ups}'")

        result.response = serial
        result.result = "PASS"
        result.info = (f"DSP_WRITE_SERIAL wrote '{serial}' ({len(serial)} characters"
                       f"{'; ' + ', '.join(notes) if notes else ', 0x1C matches'})")

    def _run_dsp_read_serial_step(self, step, result, limits=None):
        """Read the serial number the DSP holds (0xB2 length + 0xC0.. characters)."""
        addr = self._dsp_address(step, "DSP_READ_SERIAL")
        adapter = self._mcp_adapter()

        serial = dsp_sn.read_serial(adapter, addr)
        if serial is None:
            raise Exception("DSP_READ_SERIAL: no serial number is stored in the DSP")

        result.response = serial
        result.measurement_items = ["Serial"]
        result.measurement_values = [serial]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": "Serial", "unit": "", "value": serial,
             "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = f"DSP_READ_SERIAL read '{serial}'"
        if step.pass_criteria and any(c.strip() for c in step.pass_criteria):
            eval_data = self._evaluate_step(step, serial, limits)
            result.result = eval_data["result"]
            result.info = eval_data["info"]

    def _run_write_otp_step(self, step, result, limits=None):
        """Write the BQ chip's OTP through its two OTP subcommands.

        The write check (0x00A0) runs first and fails the step when the board is
        not in a valid OTP state; the write (0x00A1) follows and fails when the
        programming did not complete.
        """
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("WRITE_OTP requires Device='MCP:0x..' to select the target chip")
        adapter = self._mcp_adapter()

        def write_reg(reg, data):
            """Write one byte to the chip, failing the step on a refused write."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"WRITE_OTP write failed at reg={reg:#x}")

        def read_reg(reg):
            """Read one byte from the chip, failing the step on a refused read."""
            value = adapter.read_register(addr, reg, 1)
            if value is None:
                raise Exception(f"WRITE_OTP read failed at reg={reg:#x}")
            return value

        def run_subcommand(command):
            """Send a 16-bit subcommand, wait for the chip to clear it, return (status, fail address)."""
            write_reg(0x3E, command & 0xFF)
            write_reg(0x3F, (command >> 8) & 0xFF)

            # The chip echoes the subcommand in 0x3E/0x3F until it has finished.
            deadline = time.monotonic() + self.OTP_SUBCOMMAND_TIMEOUT_SEC
            while True:
                if (read_reg(0x3E) == (command & 0xFF)
                        and read_reg(0x3F) == ((command >> 8) & 0xFF)):
                    break
                if time.monotonic() >= deadline:
                    raise Exception(
                        f"WRITE_OTP subcommand 0x{command:04X} did not complete in time")
                time.sleep(0.01)

            data_length = read_reg(0x61) - 4
            if data_length < 3:
                raise Exception(f"WRITE_OTP insufficient data returned ({data_length} bytes)")
            status = read_reg(0x40)
            fail_addr = (read_reg(0x42) << 8) | read_reg(0x41)
            return status, fail_addr

        def decode_status(status, fail_addr):
            """(ok, reason texts) from the subcommand's status byte and failure address."""
            ok = bool((status >> 7) & 0x01)
            reasons = []
            if (status >> 5) & 0x01:
                reasons.append("LOCKED")
            if (status >> 4) & 0x01:
                reasons.append("NO_SIG")
            if (status >> 3) & 0x01:
                reasons.append(f"NO_DATA(fail_addr=0x{fail_addr:04X})")
            if (status >> 2) & 0x01:
                reasons.append("HIGH_TEMP")
            if (status >> 1) & 0x01:
                reasons.append("LOW_VOLTAGE")
            if status & 0x01:
                reasons.append("HIGH_VOLTAGE")
            return ok, reasons

        for command, stage in ((0x00A0, "pre-check"), (0x00A1, "write")):
            status, fail_addr = run_subcommand(command)
            ok, reasons = decode_status(status, fail_addr)
            if not ok:
                detail = f" ({', '.join(reasons)})" if reasons else ""
                raise Exception(f"WRITE_OTP {stage} failed: status=0x{status:02X}{detail}")

        result.response = f"0x{status:02X}"
        result.result = "PASS"
        result.info = "WRITE_OTP completed successfully"

    def _run_check_connection_step(self, step, result, limits=None):
        """Report whether the target chip answers: 0 (no) or 1 (yes)."""
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("CHECK_CONNECTION requires Device='MCP:0x..' to select the target chip")
        adapter = self._mcp_adapter()

        connected = adapter.check_connection(addr)
        output = 1 if connected else 0
        result.response = str(output)
        result.measurement_items = [f"0x{addr:02X}"]
        result.measurement_values = [output]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": f"0x{addr:02X}", "unit": "", "value": output,
             "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = f"CHECK_CONNECTION 0x{addr:02X}=" \
                      f"{'CONNECTED' if connected else 'NOT CONNECTED'}"

    # -- the BPS supplies (CAN) ------------------------------------------

    def _run_bps_write_step(self, step, result, limits=None):
        """Switch or set a BPS through a raw CAN command: 'cmd_code,value,data_bytes'."""
        cmd_code, value, data_bytes = self._parse_bps_write_command(step.command)
        adapter = self._bps_adapter(step)
        adapter.open()
        try:
            written = adapter.write_command(cmd_code, value, data_bytes)
        finally:
            adapter.close()
        if not written:
            raise Exception(f"BPS write failed: cmd=0x{cmd_code:04X}")
        result.result = "PASS"
        result.info = (f"BPS write cmd=0x{cmd_code:04X} value={value} "
                       f"bytes={data_bytes}")

    def _run_bps_read_step(self, step, result, limits=None):
        """Read a raw CAN command: 'cmd_code,data_bytes'."""
        cmd_code, data_bytes = self._parse_bps_read_command(step.command)
        adapter = self._bps_adapter(step)
        adapter.open()
        try:
            value = adapter.read_command(cmd_code, data_bytes)
        finally:
            adapter.close()
        if value is None:
            raise Exception(f"BPS read failed: cmd=0x{cmd_code:04X}")
        result.response = str(value)
        self._apply_evaluation(result, self._evaluate_step(step, result.response, limits))

    def _bps_adapter(self, step):
        """The BPS the Device column names.

        The supply is opened for this one step and closed again: two of them share
        a CAN channel, and holding a bus open would keep the other one waiting.
        """
        resolved = self.device_manager.resolve_step_device_name(step.device)
        if not resolved:
            raise Exception(f"Unknown device name in step: {step.device}")
        adapter = self.device_manager.get_adapter(resolved)
        if adapter is None:
            raise Exception(f"BPS adapter not found for {step.device}")
        return adapter

    @staticmethod
    def _parse_bps_write_command(command):
        """BPS_WRITE 'cmd_code,value,data_bytes' (decimal or 0x..) -> (code, value, width)."""
        parts = [part.strip() for part in (command or "").split(",")]
        if len(parts) != 3 or not all(parts):
            raise Exception("BPS_WRITE format: 'cmd_code,value,data_bytes' "
                            "(e.g. '0x0000,1,1')")
        try:
            return int(parts[0], 0), int(parts[1], 0), int(parts[2], 0)
        except ValueError:
            raise Exception(f"Invalid BPS_WRITE command: '{command}'")

    @staticmethod
    def _parse_bps_read_command(command):
        """BPS_READ 'cmd_code,data_bytes' (decimal or 0x..) -> (code, width)."""
        parts = [part.strip() for part in (command or "").split(",")]
        if len(parts) != 2 or not all(parts):
            raise Exception("BPS_READ format: 'cmd_code,data_bytes' (e.g. '0x0000,1')")
        try:
            return int(parts[0], 0), int(parts[1], 0)
        except ValueError:
            raise Exception(f"Invalid BPS_READ command: '{command}'")

    # -- the BQ chips: subcommands, flash streams, flags ------------------

    def _bq_chip(self, step, action):
        """The chip the Device column names, and the MCP adapter that reaches it."""
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception(f"{action} requires Device='MCP:0x..' to select the target chip")
        return addr, self._mcp_adapter()

    @staticmethod
    def _bq_registers(addr, adapter, action):
        """write_reg/read_reg helpers that name the action in every error message."""
        def write_reg(register, data):
            """Write one byte to the chip, naming `action` in the error."""
            if not adapter.write_register(addr, register, data):
                raise Exception(f"{action} write failed at reg={register:#x}")

        def read_reg(register, length, byte_order='little'):
            """Read `length` bytes from the chip, naming `action` in the error."""
            value = adapter.read_register(addr, register, length, byte_order=byte_order)
            if value is None:
                raise Exception(f"{action} read failed at reg={register:#x}")
            return value

        return write_reg, read_reg

    def _run_mcp_write_sub_step(self, step, result, limits=None):
        """Write a 16-bit subcommand to 0x3E (low byte) and 0x3F (high byte) at once."""
        addr, adapter = self._bq_chip(step, "MCP_WRITE_SUB")
        text = (step.command or "").strip()
        try:
            subcommand = int(text, 0)
        except ValueError:
            raise Exception(f"MCP_WRITE_SUB invalid subcommand: '{text}'")
        if not 0 <= subcommand <= 0xFFFF:
            raise Exception(f"MCP_WRITE_SUB subcommand out of range: {subcommand:#x}")
        if not adapter.write_subcommand(addr, subcommand):
            raise Exception(f"MCP_WRITE_SUB write failed: subcommand=0x{subcommand:04X}")

        result.response = f"0x{subcommand:04X}"
        result.result = "PASS"
        result.info = (f"MCP_WRITE_SUB 0x{subcommand:04X} -> "
                       f"0x3E=0x{subcommand & 0xFF:02X}, "
                       f"0x3F=0x{(subcommand >> 8) & 0xFF:02X}")

    def _run_flash_image_step(self, step, result, limits=None):
        """Run one TI BQ flash-stream file's W/C/X commands over I2C.

        The Device column selects the chip (MCP:0x08 BQ76952, MCP:0x55 BQ34110) and
        the Command column is a bare .fs name under config\\flash_stream\\. The I2C
        address each line carries is ignored: the Device column decides which chip
        is written, so one file can serve both. The BQ34110 answers at 0x0B while it
        is in ROM mode, so its writes and compares fall back to that address.
        """
        file_name = (step.command or "").strip()
        if not file_name:
            raise Exception("FLASH_IMAGE requires a file name in the Command column")
        if any(char in file_name for char in '/\\'):
            raise Exception(f"FLASH_IMAGE file name must be a file in "
                            f"{FLASH_STREAM_FOLDER}\\: '{file_name}'")

        addr, adapter = self._bq_chip(step, "FLASH_IMAGE")
        use_fallback = addr == 0x55
        file_path = self._flash_stream_path(file_name)

        total_writes = 0
        with open(file_path, "r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if self._should_abort():
                    raise Exception("FLASH_IMAGE aborted by stop request")

                text = line.strip()
                if not text or text.startswith(";"):
                    continue
                command, _, rest = text.partition(":")
                command = command.strip().upper()
                tokens = rest.split()
                if not tokens:
                    continue

                if command == "W":
                    # tokens[0] is the file's own I2C address, which is not used.
                    register = int(tokens[1], 16)
                    data = [int(token, 16) for token in tokens[2:]]
                    for index, byte in enumerate(data):
                        if use_fallback:
                            written = adapter.write_register_with_fallback(
                                addr, register + index, byte)
                        else:
                            written = adapter.write_register(addr, register + index, byte)
                        if not written:
                            raise Exception(
                                f"FLASH_IMAGE write failed at line {line_number}, "
                                f"reg={register + index:#x}")
                    total_writes += len(data)
                elif command == "C":
                    register = int(tokens[1], 16)
                    for index, expected in enumerate(int(token, 16)
                                                    for token in tokens[2:]):
                        if use_fallback:
                            value = adapter.read_register_with_fallback(
                                addr, register + index, 1)
                        else:
                            value = adapter.read_register(addr, register + index, 1)
                        if value != expected:
                            raise Exception(
                                f"FLASH_IMAGE compare failed at line {line_number}, "
                                f"reg={register + index:#x}: expected {expected:#x}, "
                                f"got {value}")
                elif command == "X":
                    time.sleep(int(tokens[0], 16) / 1000.0)
                else:
                    raise Exception(f"Unknown FLASH_IMAGE command '{command}' "
                                    f"at line {line_number}")

                # The chip needs a moment between lines to digest the last one.
                time.sleep(0.2)

        result.response = str(total_writes)
        result.result = "PASS"
        result.info = (f"FLASH_IMAGE wrote {total_writes} bytes from {file_name} "
                       f"(addr={addr:#x})")

    def _flash_stream_path(self, file_name):
        """The .fs a FLASH_IMAGE step names: beside its step table, else config\\flash_stream\\.

        A program that ships its own image keeps it next to its table, the way its
        pictures are kept; the shared folder is for an image several programs flash.
        """
        candidates = []
        try:
            candidates += self._program_folders()
        except Exception:
            pass
        candidates.append(paths.resolve_app_path(FLASH_STREAM_FOLDER))
        for folder in candidates:
            path = folder / file_name
            if path.is_file():
                return path
        raise Exception(f"Flash stream file not found: {file_name} - looked in "
                        + '; '.join(str(folder) for folder in candidates))

    def _run_check_pf_step(self, step, result, limits=None):
        """Report one BQ permanent-fail flag: 0 (not triggered) or 1 (triggered)."""
        addr, adapter = self._bq_chip(step, "CHECK_PF")
        code = (step.command or "").strip().upper()
        flag = self.PF_BITS.get(code)
        if flag is None:
            raise Exception(f"CHECK_PF unknown code: '{code}'. "
                            f"Supported: {', '.join(sorted(self.PF_BITS))}")

        register, bit = flag
        raw = adapter.read_register(addr, register, 1)
        if raw is None:
            raise Exception(f"CHECK_PF read failed at reg={register:#x}")
        triggered = (raw >> bit) & 0x01

        result.response = str(triggered)
        result.measurement_items = [code]
        result.measurement_values = [triggered]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": code, "unit": "", "value": triggered,
             "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = f"CHECK_PF {code}=" \
                      f"{'TRIGGERED' if triggered else 'OK'} (raw=0x{raw:02X})"
        if step.pass_criteria and any(c.strip() for c in step.pass_criteria):
            # The tables write '==1' to mean "this flag must not be set"; BTS left the
            # criterion unjudged, which would pass a triggered flag.
            eval_data = self._evaluate_step(step, result.response, limits)
            result.result = eval_data["result"]
            result.info = eval_data["info"]

    def _run_check_safety_a_step(self, step, result, limits=None):
        """Report one BQ safety-A flag across 0x02 (alert) and 0x03 (status): 0 or 1."""
        addr, adapter = self._bq_chip(step, "CHECK_SAFETY_A")
        code = (step.command or "").strip().upper()
        bit = self.SAFETY_A_BITS.get(code)
        if bit is None:
            raise Exception(f"CHECK_SAFETY_A unknown code: '{code}'. "
                            f"Supported: {', '.join(sorted(self.SAFETY_A_BITS))}")

        alert = adapter.read_register(addr, 0x02, 1)
        if alert is None:
            raise Exception("CHECK_SAFETY_A read failed at reg=0x02")
        status = adapter.read_register(addr, 0x03, 1)
        if status is None:
            raise Exception("CHECK_SAFETY_A read failed at reg=0x03")
        triggered = 1 if ((alert >> bit) & 0x01) or ((status >> bit) & 0x01) else 0

        result.response = str(triggered)
        result.measurement_items = [code]
        result.measurement_values = [triggered]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": code, "unit": "", "value": triggered,
             "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (f"CHECK_SAFETY_A {code}={'TRIGGERED' if triggered else 'OK'} "
                       f"(alert=0x{alert:02X}, status=0x{status:02X})")
        if step.pass_criteria and any(c.strip() for c in step.pass_criteria):
            eval_data = self._evaluate_step(step, result.response, limits)
            result.result = eval_data["result"]
            result.info = eval_data["info"]

    def _run_get_raw_adc_step(self, step, result, limits=None):
        """Average five raw ADC counts of the chip's current channel."""
        addr, adapter = self._bq_chip(step, "GET_RAW_ADC")
        write_reg, read_reg = self._bq_registers(addr, adapter, "GET_RAW_ADC")

        # Subcommand 0xF081 latches the selected ADC channel's raw count into 0x43
        # (signed 16-bit); the five reads are averaged to smooth the noise, and a
        # count at or above 0x8000 is a negative reading.
        raw_total = 0
        for _ in range(5):
            write_reg(0x3E, 0x81)
            write_reg(0x3F, 0xF0)
            time.sleep(0.5)
            raw = read_reg(0x43, 2)
            if raw >= 0x8000:
                raw -= 0x10000
            raw_total += raw
        avg_raw_adc = raw_total // 5

        result.response = str(avg_raw_adc)
        result.measurement_items = ["AvgRawAdc"]
        result.measurement_values = [avg_raw_adc]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": "AvgRawAdc", "unit": "", "value": avg_raw_adc,
             "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = f"GET_RAW_ADC avg_raw_adc={avg_raw_adc}"

    @staticmethod
    def _parse_get_adc_command(command):
        """'sensor,samples,interval_sec' -> (sensor, samples, interval_sec).

        The last two may be left out and default to 5 samples a second apart.
        """
        parts = [part.strip() for part in (command or "").split(",")]
        if not parts[0] or len(parts) > 3 or any(not part for part in parts):
            raise Exception("GET_ADC format: 'sensor,samples,interval_sec' "
                            "(e.g. 'cell_4,5,1')")
        try:
            samples = int(parts[1]) if len(parts) > 1 else 5
            interval_sec = float(parts[2]) if len(parts) > 2 else 1.0
        except ValueError:
            raise Exception(f"GET_ADC invalid samples/interval in: '{command}'")
        if samples < 1:
            raise Exception(f"GET_ADC requires samples >= 1 (got {samples})")
        if interval_sec < 0:
            raise Exception(f"GET_ADC requires interval_sec >= 0 (got {interval_sec})")
        return parts[0], samples, interval_sec

    def _run_get_adc_step(self, step, result, limits=None):
        """Average the raw ADC of one cell/Pack/TOS/LD sensor on the BQ76952.

        The reading is what a later voltage calibration computes its gain from, so
        it is kept as this step's measurement.
        """
        addr, adapter = self._bq_chip(step, "GET_ADC")
        if addr != 0x08:
            raise Exception("GET_ADC is only available for Device='MCP:0x08'")

        sensor_text, samples, interval_sec = self._parse_get_adc_command(step.command)
        cell_no, pack_sensor = self._resolve_volt_sensor("GET_ADC", sensor_text)
        sensor_name = f"cell_{cell_no}" if cell_no is not None else sensor_text.lower()
        write_reg, read_reg = self._bq_registers(addr, adapter, "GET_ADC")

        if cell_no is not None:
            # Cell: 24-bit ADC, addressed the same way CAL_VOL addresses it.
            write_reg(0x3E, 0x71 + (cell_no - 1) // 4)
            write_reg(0x3F, 0x00)
            read_addr = 0x40 + ((cell_no - 1) % 4) * 8
            read_len, sign_bit, sign_offset = 4, 0x80000000, 0x100000000
        else:
            write_reg(0x3E, 0x81)
            write_reg(0x3F, 0xF0)
            read_addr = pack_sensor["read_addr"]
            read_len, sign_bit, sign_offset = 2, 0x8000, 0x10000
        time.sleep(0.1)

        def read_raw():
            """One reading of the selected sensor, sign-extended from its ADC width."""
            value = read_reg(read_addr, read_len)
            return value - sign_offset if value >= sign_bit else value

        avg_raw_voltage = self._sample_avg_raw_voltage(read_raw, samples, interval_sec)

        result.response = str(avg_raw_voltage)
        result.measurement_items = [sensor_name]
        result.measurement_values = [avg_raw_voltage]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": sensor_name, "unit": "", "value": avg_raw_voltage,
             "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (f"GET_ADC {sensor_name} avg_raw_voltage={avg_raw_voltage:.2f} "
                       f"(samples={samples}, interval={interval_sec}s)")

    # -- BQ calibration --------------------------------------------------

    def _sample_avg_raw_voltage(self, read_raw, samples=5, interval_sec=1.0):
        """Average `samples` raw readings from `read_raw`, `interval_sec` apart."""
        values = []
        for _ in range(samples):
            values.append(read_raw())
            time.sleep(interval_sec)
        return sum(values) / len(values)

    def _resolve_applied_voltage(self, action, voltage_text):
        """An applied voltage in volts: a literal or a '[StepNumber]' reference."""
        text = (voltage_text or "").strip()
        if re.fullmatch(r'\[(\d+)\]', text):
            value, _measurement = expr.resolve_measurement_reference(self._active_run, text)
            return value
        try:
            return float(text)
        except ValueError:
            raise Exception(f"{action} invalid voltage: '{text}'")

    def _resolve_get_adc_average(self, action, adc_text):
        """The raw ADC a prior GET_ADC measured, named by a reference or the latest one."""
        reference = adc_text or self._latest_get_adc_reference(action)
        try:
            value, _measurement = expr.resolve_measurement_reference(self._active_run,
                                                                    reference)
        except Exception as exc:
            raise Exception(f"{action} requires a [StepNumber] reference to a prior "
                            f"GET_ADC: {exc}")
        return float(value)

    def _latest_get_adc_reference(self, action):
        """'[n]' for the newest GET_ADC step already run, for a calibration that omits one."""
        active_run = self._active_run
        if active_run is None:
            raise Exception(f"{action}: no active run available")
        prior = next((result for result in reversed(active_run.results)
                      if (result.action or "").upper() == "GET_ADC"), None)
        if prior is None:
            raise Exception(f"{action}: no prior GET_ADC step in this run")
        return f"[{prior.step_number}]"

    def _resolve_volt_sensor(self, action, sensor_name):
        """A voltage sensor name -> (cell_no, pack_sensor); one of them is always None."""
        name = (sensor_name or "").strip().lower()
        cell_match = re.fullmatch(r'cell_(\d+)', name)
        if cell_match:
            cell_no = int(cell_match.group(1))
            if not 1 <= cell_no <= 16:
                raise Exception(f"{action} cell number out of range: {cell_no}")
            return cell_no, None
        pack_sensor = self.VOLT_SENSORS.get(name)
        if pack_sensor is None:
            raise Exception(f"{action} unknown sensor: '{name}'. "
                            "Supported: cell_1..cell_16, pack, tos, ld")
        return None, pack_sensor

    def _apply_ccgain_calibration(self, action, addr, adapter, sensor_name, cell_no,
                                  pack_sensor, voltage, adc, result, output_adc=False):
        """Compute the CC gain for a cell/Pack/TOS/LD sensor, write it and fill result."""
        if cell_no is not None:
            ccgain_addr = 0x9180 + (cell_no - 1) * 2
            # Cells 15 and 16 keep a fixed gain in the reference implementation.
            cc_gain = 12120 if cell_no in (15, 16) else round(
                (2 ** 24 * voltage * 1000.0) / adc)
        else:
            ccgain_addr = pack_sensor["ccgain_addr"]
            cc_gain = round((2 ** 16 * voltage * 100.0) / adc)

        ccg_low = cc_gain & 0xFF
        ccg_high = (cc_gain >> 8) & 0xFF
        addr_low = ccgain_addr & 0xFF
        addr_high = (ccgain_addr >> 8) & 0xFF
        checksum = (~(ccg_low + ccg_high + addr_low + addr_high)) & 0xFF
        write_reg, _read_reg = self._bq_registers(addr, adapter, action)

        # Enter CONFIG_UPDATE mode.
        write_reg(0x3E, 0x90)
        write_reg(0x3F, 0x00)
        time.sleep(0.5)

        write_reg(0x3E, addr_low)
        write_reg(0x3F, addr_high)
        time.sleep(0.5)
        write_reg(0x40, ccg_low)
        write_reg(0x41, ccg_high)
        write_reg(0x60, checksum)
        write_reg(0x61, 2 + 2 + 2)

        # Exit CONFIG_UPDATE mode.
        write_reg(0x3E, 0x92)
        write_reg(0x3F, 0x00)
        time.sleep(0.5)

        result.response = str(cc_gain)
        result.measurement_items = [sensor_name]
        result.measurement_values = [cc_gain]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": sensor_name, "unit": "", "value": cc_gain,
             "lower_limit": None, "higher_limit": None}
        ]
        if output_adc:
            result.measurement_items.append("Adc")
            result.measurement_values.append(adc)
            result.measurement_units.append("")
            result.lower_limits.append(None)
            result.upper_limits.append(None)
            result.metadata["all_measurements"].append(
                {"item": "Adc", "unit": "", "value": adc,
                 "lower_limit": None, "higher_limit": None})
        result.result = "PASS"
        result.info = (f"{action} {sensor_name} voltage={voltage}V, adc={adc}, "
                       f"cc_gain={cc_gain}")

    def _run_cal_board_offset_step(self, step, result, limits=None):
        """Run the board offset calibration on the chip the Device column names.

        On the BQ76952 (0x08) this is the zero-current ADC calibration; on the
        BQ34110 (0x55) it is subcommand 0x09 followed by a wait for BCA/CCA to clear.
        """
        addr, adapter = self._bq_chip(step, "CAL_BOARD_OFFSET")
        if addr == 0x55:
            self._cal_fg_board_offset(step, result, addr, adapter)
            return
        write_reg, read_reg = self._bq_registers(addr, adapter, "CAL_BOARD_OFFSET")

        # Enter Full Access Mode.
        write_reg(0x3E, 0x14)
        write_reg(0x3F, 0x04)
        time.sleep(0.1)
        write_reg(0x3E, 0x72)
        write_reg(0x3F, 0x36)
        time.sleep(0.5)
        write_reg(0x3E, 0xFF)
        write_reg(0x3F, 0xFF)
        time.sleep(0.1)
        write_reg(0x3E, 0xFF)
        write_reg(0x3F, 0xFF)

        # Read and average five signed 16-bit ADC counts.
        raw_total = 0
        for _ in range(5):
            write_reg(0x3E, 0x81)
            write_reg(0x3F, 0xF0)
            time.sleep(0.5)
            raw = read_reg(0x43, 2)
            if raw >= 0x8000:
                raw -= 0x10000
            raw_total += raw
        raw_avg = raw_total // 5

        # Coulomb Counter Offset Samples live in RAM 0x91C6.
        write_reg(0x3E, 0xC6)
        write_reg(0x3F, 0x91)
        offset_samples = read_reg(0x40, 2)

        board_offset = raw_avg * offset_samples
        data_bytes = board_offset.to_bytes(2, byteorder='little', signed=True)

        # Enter CONFIG_UPDATE mode and write the offset to RAM 0x91C8.
        write_reg(0x3E, 0x90)
        write_reg(0x3F, 0x00)
        time.sleep(0.5)

        write_reg(0x3E, 0xC8)
        write_reg(0x3F, 0x91)
        write_reg(0x40, data_bytes[0])
        write_reg(0x41, data_bytes[1])

        checksum = (~(0x91 + 0xC8 + sum(data_bytes))) & 0xFF
        write_reg(0x60, checksum)
        write_reg(0x61, 2 + len(data_bytes) + 2)

        # Exit CONFIG_UPDATE mode, then disable Sleep mode.
        write_reg(0x3E, 0x92)
        write_reg(0x3F, 0x00)
        time.sleep(0.5)
        write_reg(0x3E, 0x9A)
        write_reg(0x3F, 0x00)

        result.response = str(board_offset)
        result.measurement_items = ["BoardOffset"]
        result.measurement_values = [board_offset]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": "BoardOffset", "unit": "", "value": board_offset,
             "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (f"CAL_BOARD_OFFSET board_offset={board_offset} "
                       f"(raw_adc_avg={raw_avg}, offset_samples={offset_samples})")

    def _cal_fg_board_offset(self, step, result, addr, adapter):
        """BQ34110 board offset: subcommand 0x09, then wait for BCA/CCA."""
        write_reg, _read_reg = self._bq_registers(addr, adapter, "CAL_BOARD_OFFSET")
        write_reg(0x3E, 0x09)
        write_reg(0x3F, 0x00)
        self._wait_fg_cal_clear(
            lambda: adapter.read_register(addr, 0x00, 2, byte_order='big'),
            "CAL_BOARD_OFFSET")

        result.result = "PASS"
        result.info = "CAL_BOARD_OFFSET board offset calibration complete"

    def _wait_fg_cal_clear(self, read_status, action):
        """Wait until BCA (bit 4) and CCA (bit 5) of the 0x00 status word clear.

        `read_status` returns the status word already read in the byte order its
        caller's subcommand uses - 0x00 is big-endian on the BQ34110 here, verified
        on the bench. The wait is bounded, and gives up as soon as the run is asked
        to stop, so a chip that never clears cannot hold the worker forever.
        """
        deadline = time.monotonic() + FG_CAL_TIMEOUT_SEC
        while True:
            if self._should_abort():
                raise Exception(f"{action} aborted while waiting for BCA/CCA to clear")
            status = read_status()
            if status is None:
                raise Exception(f"{action} could not read the 0x00 status word")
            if not (status >> 4) & 0x01 and not (status >> 5) & 0x01:
                return
            if time.monotonic() >= deadline:
                raise Exception(f"{action} timed out waiting for BCA/CCA to clear "
                                f"(0x00=0x{status:04X})")
            time.sleep(0.5)

    def _run_cal_cc_offset_step(self, step, result, limits=None):
        """Run the CC offset calibration on the BQ34110 (0x55)."""
        addr, adapter = self._bq_chip(step, "CAL_CC_OFFSET")
        if addr != 0x55:
            raise Exception("CAL_CC_OFFSET is only available for Device='MCP:0x55'")
        write_reg, _read_reg = self._bq_registers(addr, adapter, "CAL_CC_OFFSET")

        def read_status():
            """The 0x00 status word, retried while the chip is too busy to answer."""
            deadline = time.monotonic() + FG_CAL_TIMEOUT_SEC
            while True:
                if self._should_abort():
                    raise Exception("CAL_CC_OFFSET aborted while reading 0x00")
                value = adapter.read_register(addr, 0x00, 2, byte_order='big')
                if value is not None:
                    return value
                if time.monotonic() >= deadline:
                    raise Exception("CAL_CC_OFFSET timed out reading the 0x00 status word")
                time.sleep(0.5)

        write_reg(0x3E, 0x0A)
        write_reg(0x3F, 0x00)
        self._wait_fg_cal_clear(read_status, "CAL_CC_OFFSET")

        # Save the offset the chip just measured.
        write_reg(0x3E, 0x0B)
        write_reg(0x3F, 0x00)

        result.result = "PASS"
        result.info = "CAL_CC_OFFSET CC offset calibration complete"

    def _run_cal_ccc_step(self, step, result, limits=None):
        """Run the CC gain and capacity gain calibration on the chip (0x08).

        The Command column is a '[StepNumber]' reference to a prior GET_RAW_ADC taken
        at current setting 1; this step reads the counts at setting 2 (1 A) and turns
        the difference into both gains.
        """
        addr, adapter = self._bq_chip(step, "CAL_CCC")
        try:
            avg_raw_adc_1, _measurement = expr.resolve_measurement_reference(
                self._active_run, step.command)
        except Exception as exc:
            raise Exception("CAL_CCC requires a [StepNumber] reference to a prior "
                            f"avg_raw_adc: {exc}")
        write_reg, read_reg = self._bq_registers(addr, adapter, "CAL_CCC")

        # Read and average five counts at current setting 2 (1 A).
        raw_total = 0
        for _ in range(5):
            write_reg(0x3E, 0x81)
            write_reg(0x3F, 0xF0)
            time.sleep(0.5)
            raw = read_reg(0x43, 2)
            if raw >= 0x8000:
                raw -= 0x10000
            raw_total += raw
        avg_raw_adc_2 = raw_total // 5

        adc_counts_diff = avg_raw_adc_2 - avg_raw_adc_1
        if adc_counts_diff == 0:
            raise Exception("CAL_CCC measured no change in ADC counts between the two "
                            "current settings")
        cc_gain = -1000.0 / adc_counts_diff
        cap_gain = cc_gain * 298261.6178

        cc_bytes = struct.pack('<f', cc_gain)
        cap_bytes = struct.pack('<f', cap_gain)

        # Enter CONFIG_UPDATE mode.
        write_reg(0x3E, 0x90)
        write_reg(0x3F, 0x00)
        time.sleep(0.5)

        # CC Gain at RAM 0x91A8, Capacity Gain at RAM 0x91AC.
        for addr_low, addr_high, payload in ((0xA8, 0x91, cc_bytes),
                                             (0xAC, 0x91, cap_bytes)):
            write_reg(0x3E, addr_low)
            write_reg(0x3F, addr_high)
            for index, byte in enumerate(payload):
                write_reg(0x40 + index, byte)
            checksum = (~(addr_low + addr_high + sum(payload))) & 0xFF
            write_reg(0x60, checksum)
            write_reg(0x61, 2 + len(payload) + 2)

        # Exit CONFIG_UPDATE mode, then disable Sleep mode.
        write_reg(0x3E, 0x92)
        write_reg(0x3F, 0x00)
        time.sleep(0.5)
        write_reg(0x3E, 0x9A)
        write_reg(0x3F, 0x00)

        result.response = f"cc_gain={cc_gain:.6f}, cap_gain={cap_gain:.6f}"
        result.measurement_items = ["CCGain", "CapacityGain"]
        result.measurement_values = [cc_gain, cap_gain]
        result.measurement_units = ["", ""]
        result.lower_limits = [None, None]
        result.upper_limits = [None, None]
        result.metadata["all_measurements"] = [
            {"item": "CCGain", "unit": "", "value": cc_gain,
             "lower_limit": None, "higher_limit": None},
            {"item": "CapacityGain", "unit": "", "value": cap_gain,
             "lower_limit": None, "higher_limit": None},
        ]
        result.result = "PASS"
        result.info = (f"CAL_CCC cc_gain={cc_gain:.6f}, cap_gain={cap_gain:.6f} "
                       f"(avg_raw_adc_2={avg_raw_adc_2}, "
                       f"adc_counts_diff={adc_counts_diff})")

    def _run_cal_temp_step(self, step, result, limits=None):
        """Calibrate a temperature sensor: 'sensor,reference_temp'.

        The reference is a Celsius literal or a '[StepNumber]' reference. The sensors
        are TS1/TS2/TS3/IntTemp/ALERT/HDQ/CFETOFF/DFETOFF/DCHG/DDSG on the BQ76952,
        and IntTemp/ExtTemp on the BQ34110.
        """
        addr, adapter = self._bq_chip(step, "CAL_TEMP")
        if addr == 0x55:
            self._cal_fg_temp(step, result, addr, adapter)
            return

        parts = [part.strip() for part in (step.command or "").split(",")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception("CAL_TEMP format: 'sensor,reference_temp' "
                            "(e.g. 'TS3,25.5' or 'TS3,[3]')")

        sensor_name = parts[0]
        sensor = self.TEMP_SENSORS.get(sensor_name.upper())
        if sensor is None:
            raise Exception(f"CAL_TEMP unknown sensor: '{sensor_name}'. Supported: "
                            f"{', '.join(sorted(self.TEMP_SENSORS))}")

        temp_text = parts[1]
        if re.fullmatch(r'\[(\d+)\]', temp_text):
            reference_temp, _measurement = expr.resolve_measurement_reference(
                self._active_run, temp_text)
        else:
            try:
                reference_temp = float(temp_text)
            except ValueError:
                raise Exception(f"CAL_TEMP invalid reference_temp: '{temp_text}'")

        write_reg, read_reg = self._bq_registers(addr, adapter, "CAL_TEMP")

        calibration = sensor["calibration"]
        addr_low = calibration & 0xFF
        addr_high = (calibration >> 8) & 0xFF
        length = 2 + 1 + 2

        # Clear any offset from an earlier calibration before measuring, so the
        # new offset is computed against the uncalibrated reading.
        write_reg(0x3E, addr_low)
        write_reg(0x3F, addr_high)
        time.sleep(0.5)
        write_reg(0x40, 0)
        write_reg(0x60, (~(addr_low + addr_high)) & 0xFF)
        write_reg(0x61, length)
        time.sleep(0.5)

        measured_temp = read_reg(sensor["reading"], 2) / 10 - 273.15
        temp_diff = int(round((reference_temp - measured_temp) * 10))
        checksum = (~(temp_diff + addr_low + addr_high)) & 0xFF

        write_reg(0x3E, addr_low)
        write_reg(0x3F, addr_high)
        time.sleep(0.5)
        write_reg(0x40, temp_diff & 0xFF)
        write_reg(0x60, checksum)
        write_reg(0x61, length)
        time.sleep(1)

        calibrated_temp = read_reg(sensor["reading"], 2) / 10 - 273.15

        result.response = f"{calibrated_temp:.2f}"
        result.measurement_items = [sensor_name]
        result.measurement_values = [calibrated_temp]
        result.measurement_units = ["C"]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": sensor_name, "unit": "C", "value": calibrated_temp,
             "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (f"CAL_TEMP {sensor_name} reference={reference_temp} C, "
                       f"measured={measured_temp:.2f} C, "
                       f"calibrated={calibrated_temp:.2f} C")

    def _cal_fg_temp(self, step, result, addr, adapter):
        """BQ34110 temperature calibration for IntTemp/ExtTemp."""
        parts = [part.strip() for part in (step.command or "").split(",")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception("CAL_TEMP format: 'sensor,reference_temp' "
                            "(e.g. 'IntTemp,25.5')")

        sensor_name = parts[0]
        sensor = self.FG_TEMP_SENSORS.get(sensor_name.upper())
        if sensor is None:
            raise Exception(f"CAL_TEMP unknown sensor: '{sensor_name}'. Supported: "
                            f"{', '.join(sorted(self.FG_TEMP_SENSORS))}")

        temp_text = parts[1]
        if re.fullmatch(r'\[(\d+)\]', temp_text):
            actual_temp, _measurement = expr.resolve_measurement_reference(
                self._active_run, temp_text)
        else:
            try:
                actual_temp = float(temp_text)
            except ValueError:
                raise Exception(f"CAL_TEMP invalid reference_temp: '{temp_text}'")

        write_reg, read_reg = self._bq_registers(addr, adapter, "CAL_TEMP")

        measured_list = []
        for _ in range(5):
            measured_list.append((read_reg(sensor["raw_count_reg"], 2) - 2731.5) / 10.0)
            time.sleep(0.5)
        measured = sum(measured_list) / len(measured_list)

        temp_offset = round((actual_temp - measured) * 10) & 0xFF
        calibration_reg = sensor["calibration_reg"]
        cal_low = calibration_reg & 0xFF
        cal_high = (calibration_reg >> 8) & 0xFF
        checksum = (~(temp_offset + cal_low + cal_high)) & 0xFF

        write_reg(0x3E, cal_low)
        write_reg(0x3F, cal_high)
        time.sleep(0.5)
        write_reg(0x40, temp_offset)
        write_reg(0x60, checksum)
        write_reg(0x61, 0x05)
        time.sleep(0.5)

        result.response = f"{measured:.2f}"
        result.measurement_items = [sensor_name]
        result.measurement_values = [measured]
        result.measurement_units = ["C"]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": sensor_name, "unit": "C", "value": measured,
             "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (f"CAL_TEMP {sensor_name} actual={actual_temp} C, "
                       f"measured={measured:.2f} C")

    def _run_cal_vol_step(self, step, result, limits=None):
        """Calibrate a voltage on the chip the Device column names.

        On the BQ34110 (0x55) this calibrates the voltage divider and the command is
        the applied voltage in volts. On the BQ76952 (0x08) it calibrates one
        cell/Pack/TOS/LD sensor: 'sensor,voltage_v'.
        """
        addr, adapter = self._bq_chip(step, "CAL_VOL")
        if addr not in (0x08, 0x55):
            raise Exception("CAL_VOL is only available for Device='MCP:0x08' "
                            "or 'MCP:0x55'")
        if addr == 0x55:
            self._cal_fg_voltage_divider(step, result, addr, adapter)
            return

        parts = [part.strip() for part in (step.command or "").split(",")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception("CAL_VOL format on MCP:0x08: 'sensor,voltage_v' "
                            "(e.g. 'cell_1,3.0' or 'pack,48.0')")
        sensor_name = parts[0].lower()
        voltage = self._resolve_applied_voltage("CAL_VOL", parts[1])
        cell_no, pack_sensor = self._resolve_volt_sensor("CAL_VOL", sensor_name)
        write_reg, read_reg = self._bq_registers(addr, adapter, "CAL_VOL")

        if cell_no is not None:
            # Cell: 24-bit ADC, voltage in mV. The five samples are taken again while
            # they scatter by more than 2% - a gain computed from a moving reading is
            # worse than none.
            read_addr = 0x40 + ((cell_no - 1) % 4) * 8
            write_reg(0x3E, 0x71 + (cell_no - 1) // 4)
            write_reg(0x3F, 0x00)
            time.sleep(0.1)
            samples = []
            while not samples:
                if self._should_abort():
                    raise Exception("CAL_VOL aborted while sampling the cell ADC")
                samples = [read_reg(read_addr, 4) for _ in range(5)]
                mean = statistics.mean(samples)
                if mean and 100 * statistics.pstdev(samples) / mean > 0.02:
                    samples = []
            adc = sum(samples) // len(samples)
            if adc >= 0x80000000:
                adc -= 0x100000000
        else:
            # Pack/TOS/LD: 16-bit ADC.
            write_reg(0x3E, 0x81)
            write_reg(0x3F, 0xF0)
            time.sleep(0.1)
            adc = read_reg(pack_sensor["read_addr"], 2)
            if adc >= 0x8000:
                adc -= 0x10000

        self._apply_ccgain_calibration("CAL_VOL", addr, adapter, sensor_name, cell_no,
                                       pack_sensor, voltage, adc, result, output_adc=True)

    def _cal_fg_voltage_divider(self, step, result, addr, adapter):
        """Calibrate the BQ34110 voltage divider; the command is the applied voltage."""
        voltage_applied = 1000 * self._resolve_applied_voltage("CAL_VOL", step.command)
        write_reg, read_reg = self._bq_registers(addr, adapter, "CAL_VOL")

        avg_raw_voltage = self._sample_avg_raw_voltage(lambda: read_reg(0x7C, 2))

        # The divider currently in DF 0x4010.
        write_reg(0x3E, 0x10)
        write_reg(0x3F, 0x40)
        current_divider = read_reg(0x40, 2, byte_order='big')

        new_divider = int((current_divider * voltage_applied) / avg_raw_voltage)
        low = new_divider & 0xFF
        high = (new_divider >> 8) & 0xFF
        write_reg(0x3E, 0x10)
        write_reg(0x3F, 0x40)
        time.sleep(0.5)
        write_reg(0x40, high)
        write_reg(0x41, low)
        checksum = (~((low + high + 0x10 + 0x40) & 0xFF)) & 0xFF
        write_reg(0x60, checksum)
        write_reg(0x61, 0x06)

        result.response = str(new_divider)
        result.measurement_items = ["VoltageDivider"]
        result.measurement_values = [new_divider]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": "VoltageDivider", "unit": "", "value": new_divider,
             "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (f"CAL_VOL new_voltage_divider={new_divider} "
                       f"(avg_raw_voltage={avg_raw_voltage:.2f})")

    @staticmethod
    def _float_to_bq34110_f4(value):
        """Convert a float to the BQ34110's proprietary F4 format (four bytes)."""
        if value == 0:
            return [0x00, 0x00, 0x00, 0x00]
        number = float(value)
        sign = 0
        if number < 0:
            sign = 1
            number = -number

        scaled = number * (1 + 2 ** -25)
        exponent = 0
        if scaled < 0.5:
            while scaled < 0.5:
                scaled *= 2
                exponent -= 1
        elif scaled >= 1.0:
            while scaled >= 1.0:
                scaled /= 2
                exponent += 1
        exponent = max(-128, min(127, exponent))

        scaled *= 2 ** 8
        byte2 = int(scaled)
        scaled = 256 * (scaled - byte2)
        byte1 = int(scaled)
        scaled = 256 * (scaled - byte1)
        byte0 = int(scaled)

        byte2 &= 0x7F
        if sign:
            byte2 |= 0x80
        return [exponent + 128, byte2, byte1, byte0]

    def _run_cal_curr_step(self, step, result, limits=None):
        """Calibrate the CC gain and CC delta on the BQ34110 (0x55).

        The command is the applied current in amperes, or a '[StepNumber]' reference.
        """
        addr, adapter = self._bq_chip(step, "CAL_CURR")
        if addr != 0x55:
            raise Exception("CAL_CURR is only available for Device='MCP:0x55'")

        current_text = (step.command or "").strip()
        if re.fullmatch(r'\[(\d+)\]', current_text):
            applied_current, _measurement = expr.resolve_measurement_reference(
                self._active_run, current_text)
        else:
            try:
                applied_current = float(current_text)
            except ValueError:
                raise Exception(f"CAL_CURR invalid applied current: '{current_text}'")

        write_reg, read_reg = self._bq_registers(addr, adapter, "CAL_CURR")

        def read_df_int16(address):
            """A big-endian signed 16-bit data-flash word at `address`."""
            write_reg(0x3E, address & 0xFF)
            write_reg(0x3F, (address >> 8) & 0xFF)
            value = read_reg(0x40, 2, byte_order='big')
            return value - 0x10000 if value >= 0x8000 else value

        def read_df_int8(address):
            """A signed 8-bit data-flash byte at `address`."""
            write_reg(0x3E, address & 0xFF)
            write_reg(0x3F, (address >> 8) & 0xFF)
            value = read_reg(0x40, 1)
            return value - 0x100 if value >= 0x80 else value

        def write_df_block(address, data_bytes):
            """Write a block to data flash with the checksum and length trailer the chip wants."""
            addr_low = address & 0xFF
            addr_high = (address >> 8) & 0xFF
            write_reg(0x3E, addr_low)
            write_reg(0x3F, addr_high)
            for index, byte in enumerate(data_bytes):
                write_reg(0x40 + index, byte)
            checksum = (~((addr_low + addr_high + sum(data_bytes)) & 0xFF)) & 0xFF
            write_reg(0x60, checksum)
            write_reg(0x61, 0x08)
            time.sleep(0.1)

        # Average five signed 16-bit current samples.
        samples = []
        for _ in range(5):
            raw = read_reg(0x7A, 2)
            samples.append(raw - 0x10000 if raw >= 0x8000 else raw)
            time.sleep(1)
        avg_raw_current = sum(samples) / len(samples)

        cc_offset = read_df_int16(0x4008)
        board_offset = read_df_int8(0x400C) / 1000.0

        compensated_raw = avg_raw_current - (cc_offset + board_offset) / 16
        if compensated_raw != 0:
            cc_gain = applied_current / compensated_raw
        else:
            cc_gain = applied_current / avg_raw_current
        cc_delta = cc_gain * 1193046.0

        write_df_block(0x4000, self._float_to_bq34110_f4(cc_gain))
        write_df_block(0x4004, self._float_to_bq34110_f4(cc_delta))

        result.response = f"cc_gain={cc_gain:.6f}, cc_delta={cc_delta:.6f}"
        result.measurement_items = ["CCGain", "CCDelta"]
        result.measurement_values = [cc_gain, cc_delta]
        result.measurement_units = ["", ""]
        result.lower_limits = [None, None]
        result.upper_limits = [None, None]
        result.metadata["all_measurements"] = [
            {"item": "CCGain", "unit": "", "value": cc_gain,
             "lower_limit": None, "higher_limit": None},
            {"item": "CCDelta", "unit": "", "value": cc_delta,
             "lower_limit": None, "higher_limit": None},
        ]
        result.result = "PASS"
        result.info = (f"CAL_CURR cc_gain={cc_gain:.6f}, cc_delta={cc_delta:.6f}")

    # -- waiting for a device to be plugged in ---------------------------

    def _run_wait_device_step(self, step, result, limits=None):
        """Wait until a serial device with these USB ids is there, and connect it.

        A step that waits for the operator to plug a board in cannot lean on the
        station's own health-check scan: that scan is paused while a run is in
        progress. The ports are only listed, never opened to ask who they are - a
        board that is still starting must not be sent anything.

        The Device column is optional: empty means the step only waits and reports
        the port it found, which is what a plain "is the board plugged in" gate
        needs. Naming a device also connects it, so later steps can use it.
        """
        message, vid, pid, timeout_sec = self._parse_wait_device_command(step.command)
        pattern = f"{'*' if vid is None else vid}:{'*' if pid is None else pid}"
        token = (step.device or "").strip()
        started = time.time()
        last_error = ""

        hint = self._prompter.hint(message) if message else None
        try:
            while True:
                if self._should_abort():
                    raise Exception("WAIT_DEVICE aborted by stop request")

                if token and self.device_manager.is_connected(token):
                    result.response = token
                    result.result = "PASS"
                    result.info = f"WAIT_DEVICE {pattern}: {token} is already connected"
                    return

                port = self.device_manager.find_port_by_vid_pid(vid, pid)
                if port:
                    if not token:
                        result.response = port
                        result.result = "PASS"
                        result.info = f"WAIT_DEVICE {pattern} found on {port}"
                        return
                    if self.device_manager.connect_named_device(token, port):
                        result.response = port
                        result.result = "PASS"
                        result.info = (f"WAIT_DEVICE {pattern} found on {port}, "
                                       f"connected as {token}")
                        return
                    last_error = f"could not open {port}"

                if timeout_sec > 0 and time.time() - started >= timeout_sec:
                    detail = f" ({last_error})" if last_error else ""
                    raise Exception(f"WAIT_DEVICE timeout after {timeout_sec}s: no "
                                    f"serial device {pattern}{detail}")
                time.sleep(self.DEVICE_POLL_INTERVAL_SEC)
        finally:
            if hint is not None:
                hint.close()

    @classmethod
    def _parse_wait_device_command(cls, command):
        """'[message|]vid:pid[;timeout_sec]' - the hint is optional.

        The message is separated with '|', or with ',' when the value is quoted in the
        step table - a bare comma there is a CSV column separator, so '|' is the
        spelling that needs no quotes. The target has exactly one colon, and either
        half of the ids may be left empty: an empty half is "any", so ':24577' waits
        for that product id on any adapter and '1027:' for that vendor id whatever it
        reports. Ids are read as written (1027 decimal, 0x0403 hex), and as hex when
        the written form only parses that way.
        """
        text = (command or "").strip()
        if not text:
            raise Exception("WAIT_DEVICE requires '<vid>:<pid>' in the Command column")

        message, target = cls._split_wait_device_message(text)

        timeout_sec = 0.0
        for separator in (";", ","):
            head, found, tail = target.rpartition(separator)
            if not found or not head.strip() or not tail.strip():
                continue
            try:
                timeout_sec = float(tail.strip())
            except ValueError:
                continue
            if timeout_sec < 0:
                raise Exception(f"WAIT_DEVICE timeout must be >= 0, "
                                f"got '{tail.strip()}'")
            target = head.strip()
            break

        if target.count(":") != 1:
            raise Exception(f"WAIT_DEVICE expects exactly one ':' in '<vid>:<pid>', "
                            f"got '{command}'")
        vid_text, _, pid_text = target.partition(":")
        vid, pid = cls._usb_ids(vid_text.strip(), pid_text.strip(), command)
        return message, vid, pid, timeout_sec

    @staticmethod
    def _split_wait_device_message(text):
        """The hint, or None, and the '<vid>:<pid>' the rest of the command is."""
        head, found, tail = text.rpartition("|")
        if found and tail.strip():
            return (head.strip() or None), tail.strip()

        # A comma only separates a message when what follows is the target itself:
        # '1027:24577,5' is an id pair with a timeout, not a message about one.
        head, found, tail = text.rpartition(",")
        if found and ":" in tail:
            return (head.strip() or None), tail.strip()

        return None, text

    @staticmethod
    def _usb_ids(vid_text, pid_text, command):
        """The pair, with None for an empty half; see usb_ids.py for the base rule."""
        try:
            return usb_ids.parse_pair(vid_text, pid_text)
        except ValueError:
            raise Exception(f"WAIT_DEVICE ids must be numbers, got '{command}'")

    # -- the button check ------------------------------------------------

    def _run_button_check_step(self, step, result, limits=None):
        """Blink the button the operator must press, and wait for the board to agree.

        The picture is the instruction; the answer comes from the device, which prints
        a marker once the button has been pressed. Nothing is written to the port - a
        command in that stream would spoil the output being watched - and the hint
        comes down however the wait ends.
        """
        resolved = self.device_manager.resolve_step_device_name(step.device)
        if not resolved:
            raise Exception(f"Unknown device name in step: {step.device}")
        adapter = self.device_manager.get_adapter(resolved)
        if not adapter:
            raise Exception(f"Device adapter not found for {step.device} "
                            f"(resolved to {resolved})")

        marker, timeout_sec = self._parse_marker_command(step.command)
        images = self._button_check_images()

        hint = self._prompter.button_check(images, BUTTON_CHECK_DURATIONS_SEC)
        try:
            received = self._collect_until_marker(adapter, marker, timeout_sec)
        finally:
            if hint is not None:
                hint.close()

        result.response = received
        result.result = "PASS"
        result.info = (f"BUTTON_CHECK received {len(received)} char(s) until "
                       f"'{marker}': {self._preview(received)}")

    def _collect_until_marker(self, adapter, marker, timeout_sec):
        """Read the stream until the marker shows up; never writes to the port."""
        # What the port already holds is dropped first: output printed before this
        # check began - an earlier press, a previous run's leftovers - would otherwise
        # be read as this press, and its marker would pass the step at once.
        adapter.reset_input_buffer()

        started = time.time()
        received = ""

        while True:
            # Stop has to work here too: a marker that never comes would otherwise
            # hold the run until the process is killed.
            if self._should_abort():
                raise Exception("BUTTON_CHECK aborted by stop request")

            chunk = adapter.read_available()
            if chunk:
                received += chunk
                if codecs.decode(re.sub(r'x([0-9a-fA-F]{2})', r'\\x\1', marker), 'unicode_escape') in received:
                    return received

            if timeout_sec > 0 and time.time() - started >= timeout_sec:
                raise Exception(
                    f"BUTTON_CHECK timeout after {timeout_sec}s: '{marker}' did not "
                    f"arrive (received {len(received)} char(s))")
            time.sleep(self.READ_POLL_INTERVAL_SEC)

    def _button_check_images(self):
        """The two hint pictures, resolved beside the program (None when one is missing)."""
        return [self._find_program_image(name) for name in BUTTON_CHECK_IMAGES]

    @staticmethod
    def _parse_marker_command(command):
        """'marker', 'marker;timeout_sec' or 'marker,timeout_sec'.

        The marker may itself contain commas, and a comma in the Command column is a
        CSV separator - so the semicolon is the spelling that needs no quotes.
        """
        text = (command or "").strip()
        if not text:
            raise Exception("BUTTON_CHECK requires a marker in the Command column")

        for separator in (";", ","):
            head, found, tail = text.rpartition(separator)
            if not found or not head.strip() or not tail.strip():
                continue
            try:
                timeout_sec = float(tail.strip())
            except ValueError:
                continue
            if timeout_sec < 0:
                raise Exception(f"BUTTON_CHECK timeout must be >= 0, "
                                f"got '{tail.strip()}'")
            return head.strip(), timeout_sec

        return text, 0.0

    @staticmethod
    def _preview(text, limit=200):
        """A short version of what arrived, for the log line; ft_detail keeps it all."""
        text = text.replace("\r\n", " | ").replace("\r", " | ").replace("\n", " | ")
        return text if len(text) <= limit else text[:limit] + "..."

    # -- a device that keeps printing key=value lines --------------------

    def _run_serial_query_step(self, step, result, limits):
        """Read one key=value line out of the stream the device prints by itself.

        The device repeats its fields on its own, so nothing is written to the port -
        the same rule LCD_QUERY follows. The value becomes the step's response, so
        PassCriteria judges it exactly like a QUERY reading does.
        """
        action = (step.action or "SERIAL_QUERY").upper()
        key, timeout_sec = self._parse_serial_query_command(step.command, action)

        resolved = self.device_manager.resolve_step_device_name(step.device)
        if not resolved:
            raise Exception(f"Unknown device name in step: {step.device}")
        adapter = self.device_manager.get_adapter(resolved)
        if not adapter:
            raise Exception(f"Device adapter not found for {step.device} "
                            f"(resolved to {resolved})")
        if not callable(getattr(adapter, "read", None)):
            raise Exception(f"{action} reads a stream; {step.device} "
                            f"(resolved to {resolved}) cannot be read as one")

        self._log(f"[Runner] {action} started: step={step.step_number}, key={key}, "
                  f"timeout={timeout_sec:g}s", "INFO")
        value = self._read_serial_value(adapter, key, timeout_sec, action=action)
        result.response = value
        self._apply_evaluation(result, self._evaluate_step(step, value, limits))
        if not step.response_format:
            # Nothing named the measurement, so name it after the field that was read.
            result.measurement_items = [key]
            result.measurement_units = ['']
        prefix = f"{action} {key}={value}"
        result.info = f"{prefix}; {result.info}" if result.info else prefix

    def _read_serial_value(self, adapter, key, timeout_sec, action="SERIAL_QUERY"):
        """The next value of `key` printed after this call, skipping noise lines.

        The buffer is dropped first: a value printed before the step began answers a
        question the step did not ask - the relay was still in its old state when the
        device printed it.
        """
        adapter.reset_input_buffer()
        started = time.time()
        seen = []

        while True:
            if self._should_abort():
                raise Exception(f"{action} aborted by stop request")

            line = (adapter.read() or "").strip()
            name, found, value = line.partition('=')
            name = name.strip()
            if found and name:
                if name == key:
                    return value.strip()
                if name not in seen:
                    seen.append(name)

            if timeout_sec > 0 and time.time() - started >= timeout_sec:
                fields = ', '.join(seen) if seen else "(none)"
                raise Exception(f"{action} timeout after {timeout_sec:g}s: no '{key}' "
                                f"line arrived; fields seen: {fields}")

    # -- the LCD data channel -------------------------------------------

    def _run_lcd_query_step(self, step, result, limits):
        """Read one field out of the frame the LCD_DATA board prints.

        The board repeats its frame on its own, so nothing is written to the port -
        the same rule BUTTON_CHECK follows. The field's value becomes the step's
        response, so PassCriteria judges it exactly like a QUERY reading does.
        """
        key, timeout_sec = self._parse_lcd_query_command(step.command)

        resolved = self.device_manager.resolve_step_device_name(step.device)
        if not resolved:
            raise Exception(f"Unknown device name in step: {step.device}")
        device_type = self.device_manager.type_of(step.device)
        if device_type and device_type != "LCD_DATA":
            raise Exception(f"LCD_QUERY reads the LCD_DATA board, not {device_type} "
                            f"({step.device})")
        adapter = self.device_manager.get_adapter(resolved)
        if not adapter:
            raise Exception(f"Device adapter not found for {step.device} "
                            f"(resolved to {resolved})")

        self._log(f"[Runner] LCD_QUERY started: step={step.step_number}, key={key}, "
                  f"timeout={timeout_sec:g}s", "INFO")
        frame = self._read_lcd_frame(adapter, timeout_sec)
        values = self._lcd_frame_values(frame)
        if key not in values:
            raise Exception(f"LCD_QUERY: the frame carries no '{key}'; its fields are "
                            f"{', '.join(sorted(values))}")

        value = values[key]
        result.response = value
        self._apply_evaluation(result, self._evaluate_step(step, value, limits))
        if not step.response_format:
            # Nothing named the measurement, so name it after the field that was read.
            result.measurement_items = [key]
            result.measurement_units = ['']
        prefix = f"LCD_QUERY {key}={value}"
        result.info = f"{prefix}; {result.info}" if result.info else prefix

    def _read_lcd_frame(self, adapter, timeout_sec, action="LCD_QUERY"):
        """The last whole frame the board has sent, waiting until one arrives.

        The stream is only read: the board prints a frame about once a second, and a
        command in that stream would spoil what is being read.
        """
        started = time.time()
        received = ""

        while True:
            if self._should_abort():
                raise Exception(f"{action} aborted by stop request")

            chunk = adapter.read_available()
            if chunk:
                received = (received + chunk)[-LCD_QUERY_BUFFER_LIMIT:]
                frame = self._last_whole_lcd_frame(received)
                if frame:
                    return frame

            if timeout_sec > 0 and time.time() - started >= timeout_sec:
                fields = ', '.join(self._lcd_fields_seen(received)) or "(none)"
                raise Exception(
                    f"{action} timeout after {timeout_sec:g}s: no whole LCD frame "
                    f"arrived (received {len(received)} char(s); "
                    f"fields seen: {fields})")
            time.sleep(LCD_QUERY_POLL_INTERVAL_SEC)

    @staticmethod
    def _lcd_lines(text):
        """The stream as lines, whichever of CRLF, LF or CR the panel prints."""
        normalized = (text or "").replace('\r\n', '\n').replace('\r', '\n')
        return normalized.split('\n')

    @classmethod
    def _last_whole_lcd_frame(cls, text):
        """The last whole frame in the stream, or '' when none has closed yet.

        Older panel firmware marks a frame with the VAC_RMS= opening line and the
        TIME_DISPLAY= closing line. Newer firmware repeats a block of key=value
        lines with no marker at all, so a field name coming round a second time is
        what closes the block before it - the first line of the next frame. Both
        shapes yield complete frames with every field present.
        """
        lines = cls._lcd_lines(text)

        marked = []
        current = None
        for line in lines:
            if line.startswith(LCD_QUERY_FRAME_START):
                current = [line]
            elif current is not None:
                current.append(line)
                if line.startswith(LCD_QUERY_FRAME_END):
                    marked.append('\n'.join(current))
                    current = None
        if marked:
            return marked[-1]

        cycles = []
        current = []
        keys = set()
        for line in lines:
            key, found, _value = line.partition('=')
            key = key.strip()
            if not found or not key:
                continue
            if key in keys:
                cycles.append('\n'.join(current))
                current = [line]
                keys = {key}
            else:
                current.append(line)
                keys.add(key)
        return cycles[-1] if cycles else ''

    @classmethod
    def _lcd_fields_seen(cls, text):
        """The field names in what arrived so far, in order and once each."""
        seen = []
        for line in cls._lcd_lines(text):
            name, found, _value = line.partition('=')
            name = name.strip()
            if found and name and name not in seen:
                seen.append(name)
        return seen

    @classmethod
    def _lcd_frame_values(cls, frame):
        """One frame as {key: value}; a line that is not key=value is refused."""
        values = {}
        for line in cls._lcd_lines(frame):
            key, found, value = line.partition('=')
            if not found:
                raise Exception(f"LCD_QUERY: '{line}' is not a key=value line")
            values[key.strip()] = value.strip()
        return values

    @classmethod
    def _parse_lcd_query_command(cls, command):
        """'key' or 'key;timeout_sec', timed out after LCD_QUERY_TIMEOUT_SEC by default."""
        return cls._parse_key_timeout_command(command, "LCD_QUERY",
                                              LCD_QUERY_TIMEOUT_SEC)

    @classmethod
    def _parse_serial_query_command(cls, command, action="SERIAL_QUERY"):
        """'key' or 'key;timeout_sec', timed out after SERIAL_QUERY_TIMEOUT_SEC by default."""
        return cls._parse_key_timeout_command(command, action,
                                              SERIAL_QUERY_TIMEOUT_SEC)

    @staticmethod
    def _parse_key_timeout_command(command, action, default_timeout):
        """'key' or 'key;timeout_sec' - the semicolon needs no CSV quoting."""
        text = (command or "").strip()
        if not text:
            raise Exception(f"{action} requires a key in the Command column")

        key, found, tail = text.rpartition(";")
        if not found or not key.strip() or not tail.strip():
            return text, default_timeout
        try:
            timeout_sec = float(tail.strip())
        except ValueError:
            raise Exception(f"{action} timeout must be a number of seconds, "
                            f"got '{tail.strip()}'")
        if timeout_sec < 0:
            raise Exception(f"{action} timeout must be >= 0")
        return key.strip(), timeout_sec

    # -- the LCD data channel, averaged over frames ----------------------

    def _run_lcd_query_cal_step(self, step, result, limits):
        """Average one field over several frames, with the tails dropped as outliers.

        The board repeats its frame on its own, so this only reads - the same rule
        LCD_QUERY follows. The average becomes the step's response, so PassCriteria
        judges it exactly like a single reading does.
        """
        key, samples, interval_sec, outlier = self._parse_lcd_query_cal_command(
            step.command)

        resolved = self.device_manager.resolve_step_device_name(step.device)
        if not resolved:
            raise Exception(f"Unknown device name in step: {step.device}")
        device_type = self.device_manager.type_of(step.device)
        if device_type and device_type != "LCD_DATA":
            raise Exception(f"LCD_QUERY_CAL reads the LCD_DATA board, not {device_type} "
                            f"({step.device})")
        adapter = self.device_manager.get_adapter(resolved)
        if not adapter:
            raise Exception(f"Device adapter not found for {step.device} "
                            f"(resolved to {resolved})")

        self._log(f"[Runner] LCD_QUERY_CAL started: step={step.step_number}, key={key}, "
                  f"samples={samples}, interval={interval_sec:g}s, "
                  f"outlier={outlier:g}", "INFO")
        readings = self._lcd_calibration_samples(adapter, key, samples, interval_sec)
        average, dropped = self._trimmed_average(readings, outlier)
        # Six significant digits: enough for a measurement, and it keeps an averaged
        # float from printing 1.2339999999999998 into the result.
        value = f"{average:.6g}"

        # The samples themselves, not only their mean: a board that drifts, or one wild
        # frame, is invisible in an average. The Log page keeps this line, so a reading
        # can be traced back to the frames it came from.
        samples_text = ', '.join(f'{reading:.6g}' for reading in readings)
        self._log(f"[Runner] LCD_QUERY_CAL {key} samples=[{samples_text}] "
                  f"average={value}, dropped {dropped} from each end", "INFO")

        result.response = value
        self._apply_evaluation(result, self._evaluate_step(step, value, limits))
        if not step.response_format:
            result.measurement_items = [key]
            result.measurement_units = ['']
        prefix = (f"LCD_QUERY_CAL {key}={value} ({len(readings)} samples, "
                  f"{dropped} dropped from each end) samples=[{samples_text}]")
        result.info = f"{prefix}; {result.info}" if result.info else prefix

    def _lcd_calibration_samples(self, adapter, key, samples, interval_sec):
        """One reading per fresh frame, `interval_sec` apart."""
        readings = []
        for index in range(samples):
            if index:
                self._wait_between_lcd_samples(interval_sec)
            frame = self._read_lcd_frame(adapter, LCD_QUERY_TIMEOUT_SEC,
                                         action="LCD_QUERY_CAL")
            values = self._lcd_frame_values(frame)
            if key not in values:
                raise Exception(f"LCD_QUERY_CAL: the frame carries no '{key}'; its fields "
                                f"are {', '.join(sorted(values))}")
            try:
                readings.append(float(values[key]))
            except ValueError:
                raise Exception(f"LCD_QUERY_CAL: '{key}' is not a number in the frame: "
                                f"'{values[key]}'")
        return readings

    def _wait_between_lcd_samples(self, seconds):
        """Sleep between samples, but keep Stop working while it waits."""
        deadline = time.time() + seconds
        while True:
            if self._should_abort():
                raise Exception("LCD_QUERY_CAL aborted by stop request")
            remaining = deadline - time.time()
            if remaining <= 0:
                return
            time.sleep(min(remaining, LCD_QUERY_POLL_INTERVAL_SEC))

    @staticmethod
    def _trimmed_average(readings, outlier):
        """Mean of the middle, with `outlier` of the samples cut off each end.

        Any share above zero drops at least one sample from each end - 0.05 of ten
        samples is half a sample, and rounding it away would leave the outliers in
        place. Above that the share is taken from the count.
        """
        ordered = sorted(readings)
        cut = max(1, int(len(ordered) * outlier)) if outlier > 0 else 0
        if cut * 2 >= len(ordered):
            raise Exception(f"LCD_QUERY_CAL: outlier {outlier:g} would drop every "
                            f"sample ({len(ordered)} taken)")
        kept = ordered[cut:len(ordered) - cut]
        return sum(kept) / len(kept), cut

    @staticmethod
    def _parse_lcd_query_cal_command(command):
        """'key,samples,interval,outlier' - the cell needs quotes, a comma is the CSV one."""
        parts = [part.strip() for part in (command or "").split(",")]
        if len(parts) != 4 or not all(parts):
            raise Exception("LCD_QUERY_CAL requires 'key,samples,interval,outlier' in "
                            "the Command column")
        key, samples_text, interval_text, outlier_text = parts

        try:
            samples = int(samples_text)
        except ValueError:
            raise Exception(f"LCD_QUERY_CAL samples must be a whole number, "
                            f"got '{samples_text}'")
        if samples < 1:
            raise Exception("LCD_QUERY_CAL samples must be at least 1")

        try:
            interval_sec = float(interval_text)
        except ValueError:
            raise Exception(f"LCD_QUERY_CAL interval must be a number of seconds, "
                            f"got '{interval_text}'")
        if interval_sec < 0:
            raise Exception("LCD_QUERY_CAL interval must be >= 0")

        try:
            outlier = float(outlier_text)
        except ValueError:
            raise Exception(f"LCD_QUERY_CAL outlier must be a number, "
                            f"got '{outlier_text}'")
        if not 0 <= outlier < 0.5:
            raise Exception("LCD_QUERY_CAL outlier must be >= 0 and < 0.5")
        return key, samples, interval_sec, outlier

    # -- relay box ------------------------------------------------------

    def _run_toggle_step(self, step, result, limits=None):
        """Switch one relay channel, or all of them, on the board the step names."""
        resolved = self.device_manager.resolve_step_device_name(step.device)
        if not resolved or "RLB" not in resolved.upper():
            raise Exception("TOGGLE is only available for Device='RLB'")
        adapter = self.device_manager.get_adapter(resolved)
        if adapter is None:
            raise Exception("Relay box is not connected")

        channel, on = self._parse_toggle_command(step.command)
        # The USB HID board is opened per step: two handles on one board interfere.
        lazy = getattr(adapter, "lazy_per_step", False)
        if lazy:
            adapter.open()
        try:
            if channel == "all":
                adapter.set_all(on)
                result.response = "all"
                result.info = f"All relays {'on' if on else 'off'}"
            else:
                adapter.set_channel(channel, on)
                state = adapter.read_channel(channel)
                # A board that reports its real relay state must agree with the command.
                if getattr(adapter, "verify_readback", False) and bool(state) != bool(on):
                    raise Exception(f"Relay channel {channel} did not switch "
                                    f"{'on' if on else 'off'} (read back {state})")
                result.response = str(state)
                result.info = f"Relay channel {channel} {'on' if on else 'off'}, state={state}"
            result.result = "PASS"
        finally:
            if lazy:
                adapter.close()

    @staticmethod
    def _parse_toggle_command(command: str):
        """Parse 'channel,ON|OFF', where channel is 1..8 or 'all'."""
        parts = [p.strip() for p in (command or "").split(",")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception(f"Invalid TOGGLE format: '{command}'. Expected 'channel,ON', "
                            "'channel,OFF', 'all,ON', or 'all,OFF'")

        channel_text = parts[0]
        if channel_text.lower() == "all":
            channel = "all"
        else:
            try:
                channel = int(channel_text)
            except ValueError:
                raise Exception(f"Invalid TOGGLE channel: '{parts[0]}'. Expected an "
                                "integer channel number or 'all'")

        state_text = parts[1].upper()
        if state_text == "ON":
            return channel, True
        if state_text == "OFF":
            return channel, False
        raise Exception(f"Invalid TOGGLE state: '{parts[1]}'. Expected ON or OFF")

    # -- steps that wait for the operator ---------------------------------

    def _run_confirm_step(self, step, result, limits=None):
        """Show a message and take the operator's OK (PASS) or Cancel (FAIL)."""
        message = self._resolve_step_references(step.command or "").strip()
        if not message:
            raise Exception("CONFIRM requires a message in the Command column")

        confirmed = self._prompter.confirm(message)
        result.response = "CONFIRMED" if confirmed else "CANCELLED"
        if confirmed:
            result.result = "PASS"
            result.info = "Operator confirmed"
        else:
            result.result = "FAIL"
            result.info = "Operator cancelled"

    def _run_input_step(self, step, result, limits=None):
        """Take a value the operator types and judge it like a measurement."""
        prompt_text = (step.command or "").strip() or "Input"
        raw = self._prompter.input_text(prompt_text)
        if raw is None:
            raise Exception("INPUT cancelled by operator")

        raw = raw.strip()
        result.response = raw
        self._apply_evaluation(result, self._evaluate_step(step, raw, limits))

    @staticmethod
    def _parse_visual_check_command(command: str):
        """Split 'image[,prompt text]' - the text is the rest of the Command."""
        image_name, _, prompt_text = (command or "").partition(",")
        return image_name.strip(), prompt_text.strip() or None

    def _run_visual_check_step(self, step, result, limits=None):
        """Show the picture the Command names and take the operator's verdict."""
        image_name, prompt_text = self._parse_visual_check_command(step.command)
        if not image_name:
            raise Exception("VISUAL_CHECK requires an image name in the Command column")

        image_path = self._find_program_image(image_name)
        passed = self._prompter.visual_check(image_path, prompt_text=prompt_text)
        result.response = image_path.name
        result.metadata['visual_check'] = {'image': str(image_path),
                                           'passed': bool(passed)}
        if passed:
            result.result = "PASS"
            result.info = f"Operator passed {image_path.name}"
        else:
            result.result = "FAIL"
            result.info = f"Operator failed {image_path.name}"

    def _run_scripting_step(self, step, result, limits=None):
        """Run scripts/<name>.py in-process, so it can use this station's devices.

        Ported from BTS. The script sees the connected adapters as `device_manager`,
        the run's own `metadata` (ProductSerial, ...), its arguments as `args` (and
        sys.argv), and writes to the Log page with `log(msg)`. Whatever it prints is
        the step's response; sys.exit(0) is PASS and any other exit code is FAIL.

        It runs on the runner thread and cannot be interrupted: a script that never
        returns holds the run, and Stop is only acted on once it does.
        """
        name, args = self._parse_scripting_command(step.command)
        script_path = paths.app_dir() / SCRIPTS_FOLDER / f"{name}.py"
        if not script_path.is_file():
            raise Exception(f"script not found: {script_path}")

        try:
            compiled = compile(script_path.read_text(encoding="utf-8"),
                               str(script_path), "exec")
        except OSError as exc:
            raise Exception(f"script {script_path.name} could not be read: {exc}")

        active_run = self._active_run
        namespace = {
            "__name__": "__main__",
            "__file__": str(script_path),
            "args": args,
            "metadata": active_run.metadata if active_run else {},
            "device_manager": self.device_manager,
            "log": lambda message: self._log(f"[Script:{name}] {message}", "INFO"),
        }

        self._log(f"[Runner] Running script {script_path.name} args={args}", "INFO")
        output = io.StringIO()
        saved_argv = sys.argv
        sys.argv = [str(script_path), *args]
        try:
            with redirect_stdout(output):
                exec(compiled, namespace)
            exit_code = 0
        except SystemExit as exc:
            code = exc.code
            exit_code = code if isinstance(code, int) else (0 if code is None else 1)
        except Exception as exc:
            raise Exception(f"script {script_path.name} raised: {exc}")
        finally:
            sys.argv = saved_argv

        result.response = output.getvalue().strip()
        if exit_code == 0:
            result.result = "PASS"
            result.info = f"Script {name} completed (exit 0)"
        else:
            result.result = "FAIL"
            result.info = f"Script {name} failed (exit {exit_code})"

    @staticmethod
    def _parse_scripting_command(command):
        """Parse 'scriptname,arg1,arg2' - the script name maps to scripts/<name>.py."""
        parts = [part.strip() for part in (command or "").split(",")]
        if not parts or not parts[0]:
            raise Exception("SCRIPTING requires a script name in the Command column")
        if any(char in parts[0] for char in '/\\'):
            raise Exception(f"SCRIPTING script name must be a file in {SCRIPTS_FOLDER}\\: "
                            f"'{parts[0]}'")
        return parts[0], parts[1:]

    def _find_program_image(self, image_name, suffixes=VISUAL_CHECK_SUFFIXES):
        """A picture that belongs to the program, looked up beside its step table.

        A model folder keeps the table and its pictures together, so
        test_step/functional/902051/ holds test_step.csv, red.png, press_button_1.png.
        A table that sits on its own still gets a folder of its own, named after it
        (test_step/functional/905021.csv -> test_step/functional/905021/).

        The name is given without the extension, so a picture can be replaced by a
        .jpg without editing the table.
        """
        folders = self._program_folders()
        names = [image_name]
        if not os.path.splitext(image_name)[1]:
            names += [image_name + suffix for suffix in suffixes]

        for folder in folders:
            for name in names:
                path = folder / name
                if path.is_file():
                    return path

        searched = '; '.join(f"{folder} ({', '.join(names)})" for folder in folders)
        raise Exception(f"image not found - looked for {searched}")

    def _program_folders(self):
        """Folders a program's own files (pictures, flash streams) are looked in, nearest first.

        The step table's own folder, then a folder named after the table (the model
        folder layout of test_step/<type>/<model>/).
        """
        active_run = self._active_run
        program = str((active_run.metadata.get("TestStepFile") if active_run else "")
                      or "").strip()
        if not program:
            raise Exception("needs the step table name to find its pictures")
        steps_path = paths.resolve_app_path(program)
        return [steps_path.parent, steps_path.parent / steps_path.stem]

    def _resolve_step_references(self, text):
        """Put earlier measurements into a CONFIRM message: '[4]' -> its value.

        A reference that does not resolve is left as written, so the operator still
        sees what the step meant instead of an error they can do nothing about.
        """

        def replace(match):
            """One '[n]' or '[n:m]' reference: its value, or the text left as written."""
            try:
                value, _measurement = expr.resolve_measurement_reference(
                    self._active_run, match.group(0))
            except Exception:
                return match.group(0)
            return str(value)

        return re.sub(r'\[\d+(?::\d+)?\]', replace, text)

    def _pause_after_step(self, step_result):
        """Debug only: hold the run after a step until the operator says to go on."""
        if not self._pause_each_step:
            return
        if step_result.step_number < self._pause_from_step:
            return
        message = (f"Step {step_result.step_number} finished: {step_result.result}."
                   + (f"\n{step_result.test_item}" if step_result.test_item else ""))
        action = self._prompter.pause_after_step(message)
        if action == "continue":
            self._pause_each_step = False
            self._log("[Runner] Debug step-through off for the rest of this run", "INFO")
        elif action == "stop":
            self._log("[Runner] Run stopped from the debug pause", "WARNING")
            self._abort.set()

    # -- wait loop ------------------------------------------------------

    def _parse_wait_ups_command(self, command: str):
        """Parse WAIT_UPS command syntax: field,timeout_sec[,gif_name]."""
        parts = [part.strip() for part in (command or "").split(",")]
        if len(parts) == 2:
            gif_name = ""
        elif len(parts) == 3 and parts[2]:
            gif_name = parts[2]
        else:
            raise Exception("Invalid WAIT_UPS command format. Expected "
                            "'field,timeout_sec[,gif_name]'")
        field_name, timeout_sec = self._parse_wait_command(",".join(parts[:2]))
        return field_name, timeout_sec, gif_name

    def _parse_wait_command(self, command: str):
        """Parse WAIT command syntax: query_cmd,timeout_sec."""
        if not command:
            raise Exception("Invalid WAIT command format. Expected 'query_cmd,timeout_sec'")
        parts = command.rsplit(",", 1)
        if len(parts) != 2:
            raise Exception("Invalid WAIT command format. Expected 'query_cmd,timeout_sec'")
        query_cmd, timeout_text = parts[0].strip(), parts[1].strip()
        if not query_cmd or not timeout_text:
            raise Exception("Invalid WAIT command format. query_cmd and timeout_sec are both needed")
        try:
            timeout_sec = float(timeout_text)
        except ValueError:
            raise Exception(f"Invalid WAIT timeout value: '{timeout_text}'. Expected seconds")
        if timeout_sec < 0:
            raise Exception(f"Invalid WAIT timeout value: '{timeout_text}'. Must be >= 0")
        return query_cmd, timeout_sec

    def _run_wait_loop(self, result, step, read_response, limits, timeout_sec, action_name):
        """Poll the instrument until PassCriteria is met or the timeout elapses."""
        start_time = time.time()
        last_response = ""
        last_eval = None
        criteria = ", ".join(c.strip() for c in step.pass_criteria if c.strip())
        try:
            while True:
                if self._should_abort():
                    raise Exception(f"{action_name} aborted by stop request")

                response = read_response()
                response = "" if response is None else str(response).strip()
                last_response = response
                result.response = response
                self._on_wait(f"{action_name} waiting for {criteria} - "
                              f"current value: {response or '(no response yet)'}")

                eval_data = self._evaluate_step(step, response, limits)
                last_eval = eval_data
                if eval_data.get('result') == 'PASS':
                    self._apply_evaluation(result, eval_data)
                    result.info = f"{action_name} matched by PassCriteria: response={response}"
                    return

                elapsed = time.time() - start_time
                if timeout_sec > 0 and elapsed >= timeout_sec:
                    if last_eval is not None:
                        self._apply_evaluation(result, last_eval)
                    result.result = "FAIL"
                    result.info = (f"{action_name} timeout after {timeout_sec}s: "
                                   f"last_response={last_response}")
                    self._log(f"[Runner] {action_name} timeout: timeout={timeout_sec}s, "
                              f"last_response={last_response}", "ERROR")
                    return

                time.sleep(self.WAIT_POLL_INTERVAL_SEC)
        finally:
            self._on_wait("")
