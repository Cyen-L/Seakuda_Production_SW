"""Executes a test program step by step.

Ported from BTS (apps/BTS/app/services/test_runner.py) and trimmed to the
actions this station's programs use. The step handlers are otherwise the ones
BTS runs, so a program that works in the tester behaves the same here.

The runner is plain Python and reports through callbacks; it never touches a
widget, so station.py can marshal those callbacks onto the GUI thread.
"""
from __future__ import annotations

import io
import os
import re
import struct
import sys
import threading
import time
from contextlib import redirect_stdout
from datetime import datetime
import re, codecs

import expressions as expr
import paths
import usb_ids
from models import StepResult, TestRun, TestStep

# Images a VISUAL_CHECK step may name, in the order they are looked for.
VISUAL_CHECK_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp")

# A SCRIPTING step runs scripts/<name>.py from beside the executable, so a station
# can be given a new script by copying the folder - nothing to rebuild.
SCRIPTS_FOLDER = "scripts"

# The BUTTON_CHECK hint: two pictures of the button to press, held for these long and
# swapped over and over until the board reports the press. The names are fixed because
# the action is the LCD panel's own test - the pictures live beside its step table.
BUTTON_CHECK_IMAGES = ("press_button_1", "press_button_2")
BUTTON_CHECK_DURATIONS_SEC = (1.0, 0.5)

# LCD_QUERY reads one field out of the frame the LCD_DATA board keeps printing:
# "VAC_RMS=... , TIME_DISPLAY=..." starts and ends a frame, each field is one
# key=value line, and a frame has all of its lines. A frame still arriving has the
# right opening and the wrong length - the line count is what tells them apart, so
# only the last whole frame is read.
LCD_QUERY_FRAME_PATTERN = re.compile(r'VAC_RMS=.*?TIME_DISPLAY=\d+', re.DOTALL)
LCD_QUERY_FRAME_LINES = 34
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

    def visual_check(self, image_path):
        """True when the operator passed the picture, False when they failed it."""
        raise NotImplementedError

    def button_check(self, images, durations):
        """Show the button hint; close() on the returned handle takes it down."""
        raise NotImplementedError

    def hint(self, message):
        """Show a one-line hint; close() on the returned handle takes it down."""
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
        raise Exception("CONFIRM needs the Run page to ask the operator")

    def input_text(self, prompt):
        raise Exception("INPUT needs the Run page to ask the operator")

    def visual_check(self, image_path):
        raise Exception("VISUAL_CHECK needs the Run page to show the image")

    def button_check(self, images, durations):
        raise Exception("BUTTON_CHECK needs the Run page to show the hint")

    def hint(self, message):
        raise Exception("WAIT_DEVICE needs the Run page to show its hint")

    def pause_after_step(self, message):
        return "next"


class TestRunner:
    WAIT_POLL_INTERVAL_SEC = 1.0

    # How often the button check looks for new bytes. Short, because it is only asking
    # the driver for what is already buffered - nothing is written to the port.
    READ_POLL_INTERVAL_SEC = 0.05

    # How often the wait-for-device check re-lists the serial ports. Slower than the
    # read poll: this goes out to the OS, not to a buffer that is already there.
    DEVICE_POLL_INTERVAL_SEC = 0.5

    # How long the BQ chip may take to finish an OTP subcommand before the step
    # fails. The chip clears the subcommand registers when it is done.
    OTP_SUBCOMMAND_TIMEOUT_SEC = 0.5

    # action -> handler method name (each handler takes step, result, limits)
    ACTION_HANDLERS = {
        "SLEEP": "_run_sleep_step",
        "MCP_READ": "_run_mcp_step",
        "MCP_WRITE": "_run_mcp_step",
        "READ_UPS": "_run_read_ups_step",
        "WAIT_UPS": "_run_wait_ups_step",
        "READ": "_run_instrument_step",
        "QUERY": "_run_instrument_step",
        "WRITE": "_run_instrument_step",
        "WAIT": "_run_instrument_step",
        "CALCULATE": "_run_calculate_step",
        "TO_BYTE": "_run_to_byte_step",
        "PACK_FLOAT": "_run_pack_float_step",
        "COMPARE": "_run_compare_step",
        "GET_INFO": "_run_get_info_step",
        "WRITE_SERIAL": "_run_write_serial_step",
        "READ_SERIAL": "_run_read_serial_step",
        "WRITE_OTP": "_run_write_otp_step",
        "CHECK_CONNECTION": "_run_check_connection_step",
        "WAIT_DEVICE": "_run_wait_device_step",
        "BUTTON_CHECK": "_run_button_check_step",
        "LCD_QUERY": "_run_lcd_query_step",
        "LCD_QUERY_CAL": "_run_lcd_query_cal_step",
        "HEX2BYTE": "_run_hex_to_byte_step",
        "TOGGLE": "_run_toggle_step",
        "INPUT": "_run_input_step",
        "CONFIRM": "_run_confirm_step",
        "VISUAL_CHECK": "_run_visual_check_step",
        "SCRIPTING": "_run_scripting_step",
    }

    def __init__(self, device_manager, log_fn, on_step, on_progress, on_finished,
                 on_wait=None, prompter=None, pause_each_step=False):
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

        self._active_run = None
        self._limits = {}
        self._abort = threading.Event()
        self._thread_lock = threading.RLock()
        self._worker = None

    # -- lifecycle ------------------------------------------------------

    @property
    def is_running(self) -> bool:
        with self._thread_lock:
            return bool(self._worker and self._worker.is_alive())

    def start(self, test_run: TestRun, limits: dict = None) -> bool:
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
        self._log("[Runner] Stop requested", "WARNING")
        self._abort.set()
        if wait:
            with self._thread_lock:
                worker = self._worker
            if worker and worker.is_alive() and worker is not threading.current_thread():
                worker.join(timeout=timeout)

    def _should_abort(self) -> bool:
        return self._abort.is_set()

    # -- the run --------------------------------------------------------

    def _run_test(self, test_run: TestRun):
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
        self._on_progress(completed, total)

    # -- one step -------------------------------------------------------

    def _execute_step(self, step: TestStep, limits) -> StepResult:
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
        addresses = []
        for step in test_run.steps:
            if not step.enabled:
                continue
            if step.action.upper() not in ("MCP_READ", "MCP_WRITE", "WRITE_SERIAL",
                                           "READ_SERIAL", "WRITE_OTP",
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
        try:
            self.device_manager.mcp.close_all_slaves()
        except Exception as exc:
            self._log(f"[Runner] MCP cleanup failed: {exc}", "ERROR")

    def _mcp_adapter(self):
        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")
        return adapter

    # -- handlers -------------------------------------------------------

    def _run_sleep_step(self, step, result, limits=None):
        delay = float(step.command or "0")
        time.sleep(delay)
        result.result = "N/A"
        result.info = f"Waited {delay} second(s)"

    def _run_mcp_step(self, step, result, limits):
        action = step.action.upper()
        device_name = step.device
        cmd = step.command or ""
        adapter = self._mcp_adapter()

        # Command format:
        #   MCP_READ  -> reg,len[,reg_bytes],reg_byte_order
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

        if action == "MCP_READ":
            try:
                length = int(parts[value_start_idx + 1], 0)
            except ValueError:
                raise Exception(f"Invalid MCP_READ length in command: '{cmd}'")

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
        adapter = self._ups_adapter(step)
        field_name, timeout_sec = self._parse_wait_command(step.command or "")
        if not step.pass_criteria or all(not c.strip() for c in step.pass_criteria):
            raise Exception("WAIT_UPS action requires PassCriteria")
        self._log(f"[Runner] WAIT_UPS started: step={step.step_number}, field={field_name}, "
                  f"timeout={timeout_sec}s", "INFO")
        self._run_wait_loop(
            result, step,
            lambda: adapter.read_ups_value(field_name, should_abort=self._should_abort),
            limits, timeout_sec, "WAIT_UPS")

    def _ups_adapter(self, step):
        resolved = self.device_manager.resolve_step_device_name(step.device)
        if resolved != "UPS":
            raise Exception(f"{step.action.upper()} is only available for Device='UPS'")
        adapter = self.device_manager.get_adapter(resolved)
        if not adapter:
            raise Exception("Device adapter not found for UPS")
        return adapter

    def _run_instrument_step(self, step, result, limits):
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

        if not adapter.write_register(addr, 0x3E, 0x70):
            raise Exception("WRITE_SERIAL write failed at reg=0x3E")
        if not adapter.write_register(addr, 0x3F, 0x00):
            raise Exception("WRITE_SERIAL write failed at reg=0x3F")
        time.sleep(0.5)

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
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"WRITE_OTP write failed at reg={reg:#x}")

        def read_reg(reg):
            value = adapter.read_register(addr, reg, 1)
            if value is None:
                raise Exception(f"WRITE_OTP read failed at reg={reg:#x}")
            return value

        def run_subcommand(command):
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
                raise Exception(
                    f"{action} timeout after {timeout_sec:g}s: no whole "
                    f"{LCD_QUERY_FRAME_LINES}-line frame arrived "
                    f"(received {len(received)} char(s))")
            time.sleep(LCD_QUERY_POLL_INTERVAL_SEC)

    @staticmethod
    def _last_whole_lcd_frame(text):
        """The last frame that arrived complete, or '' - a partial one is skipped."""
        whole = [segment for segment in LCD_QUERY_FRAME_PATTERN.findall(text)
                 if len(segment.split('\r\n')) == LCD_QUERY_FRAME_LINES]
        return whole[-1] if whole else ''

    @staticmethod
    def _lcd_frame_values(frame):
        """One frame as {key: value}; a line that is not key=value is refused."""
        values = {}
        for line in frame.split('\r\n'):
            key, found, value = line.partition('=')
            if not found:
                raise Exception(f"LCD_QUERY: '{line}' is not a key=value line")
            values[key.strip()] = value.strip()
        return values

    @staticmethod
    def _parse_lcd_query_command(command):
        """'key' or 'key;timeout_sec' - the semicolon needs no CSV quoting."""
        text = (command or "").strip()
        if not text:
            raise Exception("LCD_QUERY requires a key in the Command column")

        key, found, tail = text.rpartition(";")
        if not found or not key.strip() or not tail.strip():
            return text, LCD_QUERY_TIMEOUT_SEC
        try:
            timeout_sec = float(tail.strip())
        except ValueError:
            raise Exception(f"LCD_QUERY timeout must be a number of seconds, "
                            f"got '{tail.strip()}'")
        if timeout_sec < 0:
            raise Exception("LCD_QUERY timeout must be >= 0")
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

    def _run_visual_check_step(self, step, result, limits=None):
        """Show the picture the Command names and take the operator's verdict."""
        image_name = (step.command or "").strip()
        if not image_name:
            raise Exception("VISUAL_CHECK requires an image name in the Command column")

        image_path = self._find_program_image(image_name)
        passed = self._prompter.visual_check(image_path)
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

    def _find_program_image(self, image_name):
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
            names += [image_name + suffix for suffix in VISUAL_CHECK_SUFFIXES]

        for folder in folders:
            for name in names:
                path = folder / name
                if path.is_file():
                    return path

        searched = '; '.join(f"{folder} ({', '.join(names)})" for folder in folders)
        raise Exception(f"image not found - looked for {searched}")

    def _program_folders(self):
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
