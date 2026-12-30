# ./app/services/test_runner.py
'''Asynchronously execute test sequences, manage test threads, and publish step result events.'''

# Import libraries
import io
import os
import statistics
import sys
import threading
import time
from contextlib import redirect_stdout
from datetime import datetime
import re
import struct
import subprocess
import numpy as np

# Import modules
from app.state import AppState
from app.events import EventBus
from app.services.device_manager import DeviceManager
from app.services.history_service import HistoryService
from app.services import expression_evaluator as expr
from app.services import dsp_sn
from domain.test_run import TestRun
from domain.test_step import TestStep
from domain.step_result import StepResult
from domain.limit import Limit

class TestRunnerService:
    """Execute the enabled test steps on a background worker thread and record results."""

    WAIT_POLL_INTERVAL_SEC = 1.0

    # MCP_READ_DSP throws its first reading away and judges the second one, taken
    # this long after the first: a DSP that has just started answers 0x0000 once.
    MCP_READ_DSP_SETTLE_SEC = 5.0

    # action -> handler method name (each handler takes step, result, limits)
    ACTION_HANDLERS = {
        "SLEEP": "_run_sleep_step",
        "MCP_READ": "_run_mcp_step",
        "MCP_READ_DSP": "_run_mcp_step",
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
        "TOGGLE": "_run_toggle_step",
        "SCRIPTING": "_run_scripting_step",
        "INPUT": "_run_input_step",
        "FLASH_IMAGE": "_run_flash_image_step",
        "CONFIRM": "_run_confirm_step",
        "BPS_WRITE": "_run_bps_write_step",
        "BPS_READ": "_run_bps_read_step",
        "GET_INFO": "_run_get_info_step",
        "WRITE_SERIAL": "_run_write_serial_step",
        "READ_SERIAL": "_run_read_serial_step",
        "CAL_BOARD_OFFSET": "_run_cal_board_offset_step",
        "GET_RAW_ADC": "_run_get_raw_adc_step",
        "GET_ADC": "_run_get_adc_step",
        "CAL_CCC": "_run_cal_ccc_step",
        "CAL_TEMP": "_run_cal_temp_step",
        "WRITE_OTP": "_run_write_otp_step",
        "CAL_CC_OFFSET": "_run_cal_cc_offset_step",
        "CAL_VOL": "_run_cal_vol_step",
        "CAL_VOL_NOADC": "_run_cal_vol_noadc_step",
        "CAL_CURR": "_run_cal_curr_step",
        "CHECK_PF": "_run_check_pf_step",
        "MCP_WRITE_SUB": "_run_mcp_write_sub_step",
        "CHECK_SAFETY_A": "_run_check_safety_a_step",
        "FLASH_DSP": "_run_flash_dsp_step",
        "CHECK_CONNECTION": "_run_check_connection_step",
        "SET_GPIO": "_run_set_gpio_step",
        "ACC_MEASURE": "_run_acc_mea_step",
        # Ported from FT: a captured frame, and the DSP serial number the UPS reads.
        "HEX2BYTE": "_run_hex_to_byte_step",
        "DSP_WRITE_SERIAL": "_run_dsp_write_serial_step",
        "DSP_READ_SERIAL": "_run_dsp_read_serial_step",
    }

    _TEMP_SENSORS = {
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

    _VOLT_SENSORS = {
        "pack": {"ccgain_addr": 0x91A0, "read_addr": 0x46},
        "tos": {"ccgain_addr": 0x91A2, "read_addr": 0x48},
        "ld": {"ccgain_addr": 0x91A4, "read_addr": 0x4A},
    }

    _FG_TEMP_SENSORS = {
        "INTTEMP": {"raw_count_reg": 0x7E, "calibration_reg": 0x400D},
        "EXTTEMP": {"raw_count_reg": 0x80, "calibration_reg": 0x400E},
    }

    _PF_BITS = {
        "CUDEP": (0x0B, 7),
        "SOTF": (0x0B, 6),
        "SOT": (0x0B, 4),
        "SOCD": (0x0B, 3),
        "SOCC": (0x0B, 2),
        "SOV": (0x0B, 1),
        "SUV": (0x0B, 0),
        "SCDL": (0x0D, 7),
        "VIMA": (0x0D, 4),
        "VIMR": (0x0D, 3),
        "2LVL": (0x0D, 2),
        "DFETF": (0x0D, 1),
        "CFETF": (0x0D, 0),
        "CMDF": (0x0F, 7),
        "HWMX": (0x0F, 6),
        "VSSF": (0x0F, 5),
        "VREF": (0x0F, 4),
        "LFOF": (0x0F, 3),
        "IRMF": (0x0F, 2),
        "DRMF": (0x0F, 1),
        "OTPF": (0x0F, 0),
        "TOSF": (0x11, 0),
    }

    _SAFETY_A_BITS = {
        "CUV": 2,
        "COV": 3,
        "OCC": 4,
        "OCD1": 5,
        "OCD2": 6,
        "SCD": 7,
    }

    def __init__(self, state: AppState, event_bus: EventBus, device_manager: DeviceManager, history_service: HistoryService, scripts_dir: str = "", ui_invoke=None):
        """Wire the runner to its services; ui_invoke posts callbacks to the UI thread."""
        self.state = state
        self.event_bus = event_bus
        self.device_manager = device_manager
        self.history_service = history_service
        self.scripts_dir = scripts_dir
        self._ui_invoke = ui_invoke
        self._thread_lock = threading.RLock()
        self._worker_thread: threading.Thread | None = None
    
    def start(self, test_run: TestRun):
        """Start the background worker for a run; returns False if a run is already active."""
        # Start a single background worker for the current test run.
        with self._thread_lock:
            if self.state.is_run_active() or (self._worker_thread and self._worker_thread.is_alive()):
                self.event_bus.emit(EventBus.LOG_MESSAGE, "[TestRunnerService] Start rejected: reason=run_active", "WARNING", popup=True)
                return False

        self.state.start_run(test_run)
        test_run.metadata["RunStatus"] = "RUNNING"
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] Run started: run_id={test_run.run_id}, total_steps={len(test_run.steps)}", "INFO")
        self.event_bus.emit(EventBus.TEST_STARTED, test_run)
        worker = threading.Thread(target=self._run_test, args=(test_run,), daemon=True)
        with self._thread_lock:
            self._worker_thread = worker
        worker.start()
        return True
    
    def stop(self, wait: bool = False, timeout: float = 5.0):
        """Request a cooperative abort of the current run and optionally wait for the worker."""
        # Request cooperative stop; worker checks abort flag between steps.
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] Stop requested: wait={wait}, timeout={timeout}", "WARNING")
        self.state.request_run_abort()
        if wait:
            with self._thread_lock:
                worker = self._worker_thread
            if worker and worker.is_alive() and worker is not threading.current_thread():
                worker.join(timeout=timeout)
    
    def _run_test(self, test_run: TestRun):
        """Worker body: run main steps, then FINAL steps, save history and emit completion.

        Steps whose OnFail is FINAL run after the main loop regardless of outcome;
        a failing required_pass_steps dependency marks the dependent step FAIL
        without executing it.
        """
        # Execute all enabled steps and publish step/test lifecycle events.
        limits = self.state.get_limits_copy()
        total_enabled_steps = sum(1 for step in test_run.steps if step.enabled)
        completed_steps = 0
        main_steps = [step for step in test_run.steps if step.enabled and step.on_fail.upper() != "FINAL"]
        final_steps = [step for step in test_run.steps if step.enabled and step.on_fail.upper() == "FINAL"]
        try:
            self._prepare_mcp_slaves(test_run)

            for step in main_steps:
                if not step.enabled:
                    continue

                if step.required_pass_steps:
                    skip = False
                    for req_step in step.required_pass_steps:
                        found = next((sr for sr in test_run.results if sr.step_number == req_step), None)
                        if found is None or found.result != "PASS":
                            skip = True
                            break
                    if skip:
                        skip_reason = (
                            f"Dependency step {req_step} was not executed (disabled or skipped)"
                            if found is None
                            else f"Dependency step {req_step} did not PASS (result: {found.result})"
                        )
                        step_result = StepResult(
                            step_number=step.step_number,
                            device=step.device,
                            action=step.action,
                            command=step.command,
                            result="FAIL",
                            info=skip_reason,
                            test_item=step.test_item,
                            test_description=step.test_description
                        )
                        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] Step dependency failed: step={step.step_number}, reason={skip_reason}", "WARNING")
                        test_run.results.append(step_result)
                        completed_steps += 1
                        self.state.increment_run_progress(completed_steps, total_enabled_steps)
                        self.event_bus.emit(EventBus.TEST_STEP_COMPLETED, step_result)
                        test_run.overall_result = False
                        if step.on_fail.upper() == "STOP":
                            test_run.metadata["RunStatus"] = "FAIL"
                            break
                        continue

                if self.state.should_abort_run():
                    test_run.overall_result = False
                    test_run.metadata["RunStatus"] = "ABORTED"
                    self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] Run aborted: run_id={test_run.run_id}", "WARNING")
                    break

                self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] Step started: step={step.step_number}, device={step.device}, action={step.action}, command={step.command}", "INFO")
                
                step_result = self._execute_step(step, limits)
                completed_steps += 1
                self.state.increment_run_progress(completed_steps, total_enabled_steps)
                test_run.results.append(step_result)
                self.event_bus.emit(EventBus.TEST_STEP_COMPLETED, step_result)
                self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] Step completed: step={step.step_number}, result={step_result.result}, info={step_result.info}", "INFO")

                if self.state.run.debug:
                    self._pause_after_step(step_result)

                if step_result.result == "FAIL":
                    test_run.overall_result = False

                if step_result.result == "FAIL" and step.on_fail.upper() == "STOP":
                    test_run.metadata["RunStatus"] = "FAIL"
                    break

            if test_run.metadata.get("RunStatus") == "RUNNING":
                if self.state.should_abort_run():
                    test_run.overall_result = False
                    test_run.metadata["RunStatus"] = "ABORTED"
                    self.event_bus.emit(
                        EventBus.LOG_MESSAGE,
                        f"[TestRunnerService] Run aborted: run_id={test_run.run_id}",
                        "WARNING",
                    )
                else:
                    test_run.metadata["RunStatus"] = "PASS" if test_run.overall_result else "FAIL"
        except Exception as exc:
            test_run.overall_result = False
            if test_run.metadata.get("RunStatus") != "ABORTED":
                test_run.metadata["RunStatus"] = "FAIL"
            self.event_bus.emit(
                EventBus.LOG_MESSAGE,
                f"[TestRunnerService] Run failed: run_id={test_run.run_id}, error={exc}",
                "ERROR",
            )
        finally:
            try:
                completed_steps = self._run_final_steps(test_run, final_steps, limits, completed_steps, total_enabled_steps)
            except Exception as exc:
                self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] FINAL steps failed: run_id={test_run.run_id}, error={exc}", "WARNING")
            try:
                self.history_service.save(test_run)
            except Exception as exc:
                self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] History save failed: run_id={test_run.run_id}, error={exc}", "ERROR", popup=True)
            try:
                self._cleanup_mcp_slaves()
            except Exception as exc:
                self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] MCP cleanup failed: run_id={test_run.run_id}, error={exc}", "ERROR")
            run_status = test_run.metadata.get("RunStatus", "UNKNOWN")
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] Run finished: run_id={test_run.run_id}, status={run_status}, completed_steps={completed_steps}/{total_enabled_steps}", "INFO")
            self.state.finish_run()
            with self._thread_lock:
                self._worker_thread = None
            self.event_bus.emit(EventBus.TEST_COMPLETED, test_run)

    def _run_final_steps(self, test_run, final_steps, limits, completed_steps, total_enabled_steps):
        """Run FINAL (teardown) steps regardless of the test outcome.

        Each FINAL step executes even if a previous one fails; a FAIL only logs a
        WARNING and does not affect the run result.
        """
        for step in final_steps:
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] FINAL step started: step={step.step_number}, device={step.device}, action={step.action}, command={step.command}", "INFO")
            try:
                step_result = self._execute_step(step, limits)
                completed_steps += 1
                self.state.increment_run_progress(completed_steps, total_enabled_steps)
                test_run.results.append(step_result)
                self.event_bus.emit(EventBus.TEST_STEP_COMPLETED, step_result)
                if step_result.result == "FAIL":
                    self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] FINAL step failed (ignored): step={step.step_number}, info={step_result.info}", "WARNING")
                else:
                    self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] FINAL step completed: step={step.step_number}, result={step_result.result}", "INFO")
            except Exception as exc:
                self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] FINAL step error (ignored): step={step.step_number}, error={exc}", "WARNING")
        return completed_steps

    def _prepare_mcp_slaves(self, test_run: TestRun):
        """Pre-create MCP slave handles from test-step Device column values."""
        mcp_steps = [
            step for step in test_run.steps
            if step.enabled and step.action.upper() in ("MCP_READ", "MCP_WRITE", "WRITE_SERIAL", "READ_SERIAL", "CAL_BOARD_OFFSET", "GET_RAW_ADC", "GET_ADC", "CAL_CCC", "CAL_TEMP", "CAL_VOL_NOADC", "WRITE_OTP", "CAL_CC_OFFSET", "CAL_VOL", "CAL_CURR", "CHECK_PF", "MCP_WRITE_SUB", "CHECK_SAFETY_A", "CHECK_CONNECTION")
        ]
        if not mcp_steps:
            return

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        prepare_fn = getattr(adapter, "prepare_slaves_from_steps", None)
        if not callable(prepare_fn):
            self.event_bus.emit(EventBus.LOG_MESSAGE, "[TestRunnerService] MCP preload skipped: adapter does not implement prepare_slaves_from_steps", "WARNING")
            return

        if not prepare_fn(mcp_steps):
            raise Exception("Failed to prepare MCP slaves from test steps")

    def _cleanup_mcp_slaves(self):
        """Close MCP slave handles after test run completion."""
        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            return

        close_fn = getattr(adapter, "close_all_slaves", None)
        if callable(close_fn):
            close_fn()

    def _execute_step(self, step: TestStep, limits: dict[str, Limit]) -> StepResult:
        """Execute one test step and return a StepResult."""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        action = step.action.upper()
        device_name = step.device
        cmd = step.command or ""

        # Initialize the result object.
        result = StepResult(
            step_number=step.step_number,
            device=device_name,
            action=action,
            command=cmd,
            timestamp=timestamp,
            result="N/A",
            info="",
            test_item=step.test_item,
            test_description=step.test_description
        )

        try:
            # Action dispatch via the registry.
            handler_name = self.ACTION_HANDLERS.get(action)
            if handler_name is None:
                raise Exception(f"Unsupported action '{action}'")
            getattr(self, handler_name)(step, result, limits)

            # Optional post-step delay for pacing instrument transitions.
            if action != "SLEEP" and step.delay_sec and step.delay_sec > 0:
                time.sleep(step.delay_sec)

        except Exception as e:
            result.result = "FAIL"
            result.info = str(e)
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] Step failed: step={step.step_number}, error={e}", "ERROR")

        return result

    def _run_sleep_step(self, step: TestStep, result: StepResult, limits=None):
        """Pause for the number of seconds given in the Command column."""
        delay = float(step.command or "0")
        time.sleep(delay)
        result.result = "N/A"
        result.info = f"Waited {delay} second(s)"

    def _run_mcp_step(self, step: TestStep, result: StepResult, limits):
        """Handle MCP_READ / MCP_READ_DSP / MCP_WRITE steps.

        Accepts the current command form (reg,value,byte_order with the target
        address in Device='MCP:0x..') and the legacy form that carries the
        address as the first command token. MCP_WRITE can write a literal value,
        a single numeric step reference, or a byte-payload reference (one
        register per byte, starting at reg).
        """
        action = step.action.upper()
        device_name = step.device
        cmd = step.command or ""

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        # Command format (backward-compatible):
        # New: MCP_READ  -> reg,len,reg_byte_order (device holds MCP:0x..)
        # New: MCP_WRITE -> reg,data,reg_byte_order (device holds MCP:0x..)
        # Old: MCP_READ  -> addr,reg,len,reg_byte_order
        # Old: MCP_WRITE -> addr,reg,data,reg_byte_order
        # Both formats optionally support reg_bytes before reg_byte_order.
        parts = [p.strip() for p in cmd.split(",") if p.strip()]
        if len(parts) < 3:
            raise Exception(f"Invalid MCP command format: '{cmd}'")

        step_addr = expr.parse_mcp_device_address(device_name)

        has_addr_in_command = False
        if len(parts) in (4, 5):
            try:
                command_addr = int(parts[0], 0)
                if step_addr is None:
                    has_addr_in_command = True
                else:
                    if command_addr != step_addr:
                        raise Exception(
                            f"MCP address mismatch: Device column={step_addr}, command column={command_addr}"
                        )
                    has_addr_in_command = True
            except ValueError:
                has_addr_in_command = False

        if has_addr_in_command:
            try:
                addr = int(parts[0], 0)
            except ValueError:
                raise Exception(f"Invalid device address in MCP command: '{cmd}'")
            value_start_idx = 1
        else:
            if step_addr is None:
                raise Exception(
                    f"MCP device address not found. Use Device='MCP:0x..' or legacy command with address: '{cmd}'"
                )
            addr = step_addr
            value_start_idx = 0

        try:
            reg = int(parts[value_start_idx], 0)
        except ValueError:
            raise Exception(f"Invalid register in MCP command: '{cmd}'")

        if action in ("MCP_READ", "MCP_READ_DSP"):
            expected_lengths = (3, 4) if not has_addr_in_command else (4, 5)
            if len(parts) not in expected_lengths:
                raise Exception(
                    f"Invalid {action} format: '{cmd}'. "
                    "Expected '<Register Address>,<Length>,<Register Byte Order>' (or legacy format with Device Address)"
                )
            try:
                length = int(parts[value_start_idx + 1], 0)
            except ValueError:
                raise Exception(f"Invalid {action} length in command: '{cmd}'")

            reg_bytes = 1
            byte_order_index = value_start_idx + 2
            if len(parts) == (value_start_idx + 4):
                try:
                    reg_bytes = int(parts[value_start_idx + 2], 0)
                except ValueError:
                    raise Exception(f"Invalid register bytes in MCP_READ command: '{cmd}'")
                byte_order_index = value_start_idx + 3
            reg_byte_order = expr.normalize_byte_order(parts[byte_order_index], field_name="Register Byte Order")

            if action == "MCP_READ_DSP":
                # The first reading is thrown away; only the one taken after the
                # settle time is judged and reported. A DSP that has just started
                # answers 0x0000 once.
                adapter.read_register(addr, reg, length, reg_bytes, reg_byte_order)
                time.sleep(self.MCP_READ_DSP_SETTLE_SEC)

            val = adapter.read_register(addr, reg, length, reg_bytes, reg_byte_order)
            if val is None:
                result.result = "FAIL"
                result.info = (
                    f"MCP read failed: addr={addr}, reg={reg}, len={length}, "
                    f"reg_bytes={reg_bytes}, reg_byte_order={reg_byte_order}"
                )
            else:
                response = str(val)
                result.response = response
                eval_data = step.evaluate(response, limits)
                self._apply_evaluation(result, eval_data)

        else:  # MCP_WRITE
            expected_lengths = (3, 4) if not has_addr_in_command else (4, 5)
            if len(parts) not in expected_lengths:
                raise Exception(
                    f"Invalid MCP_WRITE format: '{cmd}'. "
                    "Expected '<Register Address>,<Data to be written>,<Register Byte Order>' (or legacy format with Device Address)"
                )
            data_token = parts[value_start_idx + 1]

            reg_bytes = 1
            byte_order_index = value_start_idx + 2
            if len(parts) == (value_start_idx + 4):
                try:
                    reg_bytes = int(parts[value_start_idx + 2], 0)
                except ValueError:
                    raise Exception(f"Invalid register bytes in MCP_WRITE: '{cmd}'")
                byte_order_index = value_start_idx + 3
            reg_byte_order = expr.normalize_byte_order(parts[byte_order_index], field_name="Register Byte Order")

            reference_match = re.fullmatch(r'\[(\d+)\]', data_token)
            if reference_match:
                step_number = int(reference_match.group(1))
                try:
                    byte_values, source_meta = expr.resolve_byte_payload_reference(self.state, data_token)
                except Exception as byte_exc:
                    try:
                        numeric_value, measurement = expr.resolve_measurement_reference(self.state, data_token)
                    except Exception as numeric_exc:
                        raise Exception(
                            f"Referenced step {step_number} is not writable by MCP_WRITE. "
                            "Expected TO_BYTE/PACK_FLOAT byte payload or exactly one numeric measurement. "
                            f"Byte resolution error: {byte_exc}; Numeric resolution error: {numeric_exc}"
                        )

                    if not float(numeric_value).is_integer():
                        raise Exception(
                            f"Referenced step {step_number} numeric value must be an integer for MCP_WRITE: {numeric_value}"
                        )

                    data_val = int(numeric_value)
                    success = adapter.write_register(addr, reg, data_val, reg_bytes, reg_byte_order)
                    result.result = "PASS" if success else "FAIL"
                    result.info = (
                        f"MCP write to addr={addr}, reg={reg}: {data_val} (from step [{step_number}]), "
                        f"reg_bytes={reg_bytes}, reg_byte_order={reg_byte_order}"
                    )
                    result.metadata['mcp_write_source'] = {
                        'mode': 'numeric_reference',
                        'step_number': step_number,
                        'value': data_val,
                        'measurement_item': measurement.get('item', ''),
                        'measurement_unit': measurement.get('unit', ''),
                    }
                else:
                    if not byte_values:
                        raise Exception(f"Referenced step {step_number} produced no byte payload")

                    write_ok = True
                    for idx, byte_val in enumerate(byte_values):
                        ok = adapter.write_register(addr, reg + idx, int(byte_val), reg_bytes, reg_byte_order)
                        if not ok:
                            write_ok = False
                            break

                    result.result = "PASS" if write_ok else "FAIL"
                    result.info = (
                        f"MCP sequential write to addr={addr}, start_reg={reg}, bytes={byte_values}, "
                        f"reg_bytes={reg_bytes}, reg_byte_order={reg_byte_order}"
                    )
                    result.metadata['mcp_write_source'] = {
                        'mode': 'byte_payload_reference',
                        'step_number': step_number,
                        'byte_values': [int(v) for v in byte_values],
                        'byte_count': len(byte_values),
                        'source_action': source_meta.get('action', ''),
                        'payload': source_meta,
                    }
            else:
                try:
                    data_val = int(data_token, 0)
                except ValueError:
                    raise Exception(f"Invalid data value in MCP_WRITE: '{cmd}'")

                success = adapter.write_register(addr, reg, data_val, reg_bytes, reg_byte_order)
                result.result = "PASS" if success else "FAIL"
                result.info = (
                    f"MCP write to addr={addr}, reg={reg}: {data_val}, "
                    f"reg_bytes={reg_bytes}, reg_byte_order={reg_byte_order}"
                )

    def _run_mcp_write_sub_step(self, step: TestStep, result: StepResult, limits=None):
        """Write a 16-bit subcommand to ManufacturerAccessControl (0x3E/0x3F).

        Command is a 4-digit hex value; the low byte goes to 0x3E and the high
        byte to 0x3F (e.g. 0x0090 -> 0x3E=0x90, 0x3F=0x00).
        """
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("MCP_WRITE_SUB requires Device='MCP:0x..' to select the target chip")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        cmd_text = (step.command or "").strip()
        try:
            sub = int(cmd_text, 0)
        except ValueError:
            raise Exception(f"MCP_WRITE_SUB invalid subcommand: '{cmd_text}'")

        if not 0 <= sub <= 0xFFFF:
            raise Exception(f"MCP_WRITE_SUB subcommand out of range: {sub:#x}")

        if not adapter.write_subcommand(addr, sub):
            raise Exception(f"MCP_WRITE_SUB write failed: subcommand=0x{sub:04X}")

        result.response = f"0x{sub:04X}"
        result.result = "PASS"
        result.info = f"MCP_WRITE_SUB 0x{sub:04X} -> 0x3E=0x{sub & 0xFF:02X}, 0x3F=0x{(sub >> 8) & 0xFF:02X}"
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] MCP_WRITE_SUB 0x{sub:04X}", "INFO")

    def _run_read_ups_step(self, step: TestStep, result: StepResult, limits):
        """Read one field from the UPS over its serial protocol and evaluate PassCriteria."""
        resolved_device_name = self.device_manager.resolve_step_device_name(step.device)
        if resolved_device_name != "UPS":
            raise Exception("READ_UPS is only available for Device='UPS'")

        adapter = self.device_manager.get_adapter(resolved_device_name)
        if not adapter:
            raise Exception("Device adapter not found for UPS")

        value = adapter.read_ups_value((step.command or "").strip(), should_abort=self.state.should_abort_run)
        if value is None:
            if self.state.should_abort_run():
                result.result = "N/A"
                result.info = "READ_UPS aborted"
            else:
                raise Exception("READ_UPS did not return a value")
        else:
            result.response = str(value)
            eval_data = step.evaluate(result.response, limits)
            self._apply_evaluation(result, eval_data)

    def _run_wait_ups_step(self, step: TestStep, result: StepResult, limits):
        """Poll a UPS field until PassCriteria passes or the command timeout expires."""
        resolved_device_name = self.device_manager.resolve_step_device_name(step.device)
        if resolved_device_name != "UPS":
            raise Exception("WAIT_UPS is only available for Device='UPS'")

        adapter = self.device_manager.get_adapter(resolved_device_name)
        if not adapter:
            raise Exception("Device adapter not found for UPS")

        field_name, timeout_sec = self._parse_wait_command(step.command or "")
        if not step.pass_criteria or all(not c.strip() for c in step.pass_criteria):
            raise Exception("WAIT_UPS action requires PassCriteria")
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] WAIT_UPS started: step={step.step_number}, field={field_name}, timeout={timeout_sec}s, poll={self.WAIT_POLL_INTERVAL_SEC}s", "INFO")
        self._run_wait_loop(
            result,
            step,
            lambda: adapter.read_ups_value(field_name, should_abort=self.state.should_abort_run),
            limits,
            timeout_sec,
            "WAIT_UPS",
        )
    def _run_acc_mea_step(self, step: TestStep, result: StepResult, limits):
        """Query an instrument repeatedly until the relative standard deviation meets diff%.

        Each round collects n fresh samples; the round mean is then evaluated
        against PassCriteria and reported together with the RSD.
        """
        device_name = step.device
        cmd = step.command or ""

        resolved_device_name = self.device_manager.resolve_step_device_name(device_name)
        if not resolved_device_name:
            raise Exception(f"Unknown device name in step: {device_name}")

        adapter = self.device_manager.get_adapter(resolved_device_name)
        if not adapter:
            raise Exception(f"Device adapter not found for {device_name} (resolved to {resolved_device_name})")

        query_cmd, n, diff, timeout_sec = self._parse_acc_measure_command(cmd)
        if n < 2:
            raise Exception(f"ACC_MEASURE requires n >= 2 (got {n})")

        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] ACC_MEASURE started: step={step.step_number}, query={query_cmd}, n={n}, diff={diff}%, timeout={timeout_sec}s", "INFO")

        start = time.time()
        samples = []
        mean = 0.0
        rsd = 0.0
        timed_out = False
        while True:
            # One round: collect n fresh samples (an out-of-tolerance round is discarded).
            samples = []
            for _ in range(n):
                if self.state.should_abort_run():
                    raise Exception("ACC_MEASURE aborted by stop request")
                samples.append(self._parse_measure_value(adapter.query(query_cmd)))

            mean = statistics.mean(samples)
            stdev = statistics.stdev(samples)
            rsd = (stdev * 100 / mean) if mean else 0.0
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] ACC_MEASURE round: mean={mean:.6g}, rsd={rsd:.4f}%, diff={diff}%", "INFO")

            if rsd <= diff:
                break
            if time.time() - start >= timeout_sec:
                timed_out = True
                break

        result.response = str(mean)
        eval_data = step.evaluate(str(mean), limits)
        self._apply_evaluation(result, eval_data)
        extra = f"rsd={rsd:.4f}% (diff={diff}%)"
        if timed_out:
            extra += ", timed out"
        result.info = f"{result.info}; ACC_MEASURE n={n}, mean={mean:.6g}, {extra}"

    @staticmethod
    def _parse_acc_measure_command(command):
        """Parse 'query,n,diff,time' -> (query_cmd, n, diff, timeout_sec)."""
        parts = [p.strip() for p in (command or "").split(",")]
        if len(parts) < 4 or any(not p for p in parts):
            raise Exception("ACC_MEASURE format: 'query,n,diff,time' (e.g. 'MEAS:VOLT?,5,0.5,10')")
        try:
            n = int(parts[-3])
            diff = float(parts[-2])
            timeout_sec = float(parts[-1])
        except ValueError:
            raise Exception(f"ACC_MEASURE invalid n/diff/time in: '{command}'")
        query_cmd = ",".join(parts[:-3])
        return query_cmd, n, diff, timeout_sec

    @staticmethod
    def _parse_measure_value(response):
        """Extract the first numeric token from a query response."""
        text = (response or "").strip()
        first = text.split(",")[0].strip() if text else ""
        try:
            return float(first)
        except ValueError:
            raise Exception(f"ACC_MEASURE non-numeric response: '{response}'")

    def _run_instrument_step(self, step: TestStep, result: StepResult, limits):
        """Handle READ / QUERY / WRITE / WAIT against a serial or VISA instrument.

        WRITE sends a byte payload when the command is a '[n]' reference to a
        prior byte-producing step, otherwise the literal text. WAIT polls the
        query until PassCriteria matches or times out.
        """
        action = step.action.upper()
        device_name = step.device
        cmd = step.command or ""

        resolved_device_name = self.device_manager.resolve_step_device_name(device_name)
        if not resolved_device_name:
            raise Exception(f"Unknown device name in step: {device_name}")

        adapter = self.device_manager.get_adapter(resolved_device_name)
        if not adapter:
            raise Exception(f"Device adapter not found for {device_name} (resolved to {resolved_device_name})")
        if action == "WRITE":
            payload = self._write_byte_payload(cmd)
            if payload is None:
                adapter.write(cmd)
                result.info = f"Command sent: {cmd}"
            else:
                if not adapter.write_bytes(payload):
                    raise Exception(f"WRITE could not send {len(payload)} byte(s)")
                result.info = f"Sent {len(payload)} byte(s): {payload.hex().upper()}"
            result.result = "PASS"
        elif action == "WAIT":
            query_cmd, timeout_sec = self._parse_wait_command(cmd)
            if not step.pass_criteria or all(not c.strip() for c in step.pass_criteria):
                raise Exception("WAIT action requires PassCriteria")
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] WAIT started: step={step.step_number}, query={query_cmd}, timeout={timeout_sec}s, poll={self.WAIT_POLL_INTERVAL_SEC}s", "INFO")
            self._run_wait_loop(result, step, lambda: adapter.query(query_cmd), limits, timeout_sec, "WAIT")
        else:
            if action == "QUERY":
                response = adapter.query(cmd)
            else:  # READ
                response = adapter.read()
            result.response = response
            # Evaluate response with step-specific criteria.
            eval_data = step.evaluate(response, limits)
            self._apply_evaluation(result, eval_data)

    def _apply_evaluation(self, result: StepResult, eval_data: dict):
        """Copy a step.evaluate() verdict, info and measurements onto the StepResult."""
        result.result = eval_data['result']
        result.info = eval_data['info']
        measurements = eval_data.get('measurements', [])
        if measurements:
            result.measurement_items = [m.get('item', '') for m in measurements]
            result.measurement_values = [m.get('value') for m in measurements]
            result.measurement_units = [m.get('unit', '') for m in measurements]
            result.lower_limits = [m.get('lower_limit') for m in measurements]
            result.upper_limits = [m.get('higher_limit') for m in measurements]
            # Preserve full measurement payload for downstream reporting.
            result.metadata['all_measurements'] = measurements
        else:
            result.measurement_items = []
            result.measurement_values = []
            result.measurement_units = []
            result.lower_limits = []
            result.upper_limits = []
            result.metadata['all_measurements'] = []

    def _run_calculate_step(self, step: TestStep, result: StepResult, limits: dict[str, Limit]):
        """Evaluate a CALCULATE expression after substituting [step] measurement references."""
        expression = (step.command or "").strip()
        if not expression:
            raise Exception("CALCULATE requires a math expression")
        if expression.startswith('='):
            expression = expression[1:].strip()
        if not expression:
            raise Exception("CALCULATE requires a math expression after '='")

        substituted_expression, source_measurements = expr.substitute_measurement_references(self.state, expression)
        normalized_expression = expr.normalize_calculate_expression(substituted_expression)

        try:
            calculated_value = expr.evaluate_calculate_expression(normalized_expression)
        except ZeroDivisionError:
            raise Exception("CALCULATE division by zero")
        except Exception as exc:
            raise Exception(f"Invalid CALCULATE expression '{expression}': {exc}")

        if not isinstance(calculated_value, (int, float)):
            raise Exception(f"CALCULATE did not produce a numeric result: '{expression}'")

        measurement_name, measurement_unit = expr.resolve_output_measurement_format(step, default_name="Calculated")
        result.response = str(calculated_value)
        eval_data = step.evaluate(result.response, limits)
        self._apply_evaluation(result, eval_data)
        result.info = f"CALCULATE {expression} = {calculated_value}; {result.info}" if result.info else f"CALCULATE {expression} = {calculated_value}"
        result.measurement_items = result.measurement_items or [measurement_name]
        result.measurement_units = result.measurement_units or [measurement_unit]
        result.metadata['source_measurements'] = source_measurements

    def _run_to_byte_step(self, step: TestStep, result: StepResult, limits=None):
        """Encode an integer into a byte payload ('data,length,byteorder,signed') for WRITE."""
        command = (step.command or "").strip()
        if not command:
            raise Exception("TO_BYTE requires command format 'data,length,byteorder,signed'")

        parts = [p.strip() for p in command.split(",") if p.strip()]
        if len(parts) != 4:
            raise Exception(
                f"Invalid TO_BYTE format: '{command}'. Expected 'data,length,byteorder,signed'"
            )

        data_token, length_token, byte_order_token, signed_token = parts
        data_value = expr.parse_to_byte_data_value(self.state, data_token)

        try:
            length = int(length_token, 0)
        except ValueError:
            raise Exception(f"Invalid TO_BYTE length: '{length_token}'")
        if length <= 0:
            raise Exception("TO_BYTE length must be > 0")

        byte_order = expr.normalize_byte_order_strict(byte_order_token, field_name="TO_BYTE byteorder")
        signed_value, signed_normalized = expr.normalize_signed_flag(signed_token)

        try:
            byte_payload = data_value.to_bytes(length, byteorder=byte_order, signed=signed_value)
        except OverflowError as exc:
            raise Exception(
                f"TO_BYTE overflow: data={data_value}, length={length}, byteorder={byte_order}, signed={signed_normalized}. {exc}"
            )

        byte_values = [int(b) for b in byte_payload]
        hex_text = byte_payload.hex().upper()

        result.response = hex_text
        result.result = "PASS"
        result.info = (
            f"TO_BYTE data={data_value}, length={length}, byteorder={byte_order}, signed={signed_normalized} -> {hex_text}"
        )
        result.metadata['byte_payload'] = {
            'action': 'TO_BYTE',
            'bytes': byte_values,
            'hex': hex_text,
            'length': int(length),
        }
        result.metadata['to_byte'] = {
            'source_value': int(data_value),
            'length': int(length),
            'byteorder': byte_order,
            'signed': bool(signed_value),
            'signed_text': signed_normalized,
            'bytes': byte_values,
            'hex': hex_text,
        }

    def _run_pack_float_step(self, step: TestStep, result: StepResult, limits=None):
        """Pack a float into IEEE bytes ('format,data') using struct format f/<f/>f/=f/!f."""
        command = (step.command or "").strip()
        if not command:
            raise Exception("PACK_FLOAT requires command format 'format,data'")

        parts = [p.strip() for p in command.split(",", 1)]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception(f"Invalid PACK_FLOAT format: '{command}'. Expected 'format,data'")

        fmt_token, data_token = parts
        fmt = expr.normalize_pack_float_format(fmt_token)
        data_value = expr.parse_pack_float_data_value(self.state, data_token)

        try:
            packed = struct.pack(fmt, float(data_value))
        except (struct.error, ValueError, OverflowError) as exc:
            raise Exception(f"PACK_FLOAT failed: format={fmt}, data={data_value}. {exc}")

        byte_values = [int(b) for b in packed]
        hex_text = packed.hex().upper()

        result.response = hex_text
        result.result = "PASS"
        result.info = f"PACK_FLOAT format={fmt}, data={float(data_value)} -> {hex_text}"
        result.metadata['byte_payload'] = {
            'action': 'PACK_FLOAT',
            'bytes': byte_values,
            'hex': hex_text,
            'length': len(byte_values),
        }
        result.metadata['pack_float'] = {
            'format': fmt,
            'source_value': float(data_value),
            'bytes': byte_values,
            'hex': hex_text,
        }

    def _run_compare_step(self, step: TestStep, result: StepResult, limits=None):
        """Compare two prior measurements ('[left]op[right]') with an optional tolerance."""
        command = (step.command or "").strip()
        if not command:
            raise Exception("COMPARE requires a comparison expression")

        if re.search(r'[\+\-\*/]', command):
            raise Exception("COMPARE does not allow arithmetic operators. Use CALCULATE first for math")

        compare_match = re.fullmatch(r'\s*(\[\d+\])\s*(==|!=|>=|<=|>|<)\s*(\[\d+\])\s*', command)
        if not compare_match:
            raise Exception(f"Invalid COMPARE expression: '{command}'. Expected format like [4]<[5]")

        left_ref, operator, right_ref = compare_match.groups()
        left_value, left_measurement = expr.resolve_measurement_reference(self.state, left_ref)
        right_value, right_measurement = expr.resolve_measurement_reference(self.state, right_ref)
        tolerance = expr.parse_compare_tolerance(step.pass_criteria)

        passed = expr.evaluate_comparison(left_value, right_value, operator, tolerance)

        result.response = f"{left_value}{operator}{right_value}"
        result.result = "PASS" if passed else "FAIL"
        result.info = (
            f"COMPARE {left_ref}{operator}{right_ref} -> {left_value} {operator} {right_value} "
            f"(tolerance={tolerance}) {'OK' if passed else 'FAIL'}"
        )
        result.measurement_items = [left_measurement.get('item', left_ref), right_measurement.get('item', right_ref)]
        result.measurement_values = [left_value, right_value]
        result.measurement_units = [left_measurement.get('unit', ''), right_measurement.get('unit', '')]
        result.lower_limits = [None, None]
        result.upper_limits = [None, None]
        result.metadata['all_measurements'] = [
            {
                'item': result.measurement_items[0],
                'unit': result.measurement_units[0],
                'value': left_value,
                'lower_limit': None,
                'higher_limit': None,
            },
            {
                'item': result.measurement_items[1],
                'unit': result.measurement_units[1],
                'value': right_value,
                'lower_limit': None,
                'higher_limit': None,
            },
        ]
        result.metadata['compare'] = {
            'left_step': int(left_ref[1:-1]),
            'right_step': int(right_ref[1:-1]),
            'operator': operator,
            'tolerance': tolerance,
        }

    def _run_toggle_step(self, step: TestStep, result: StepResult, limits=None):
        """Switch one relay channel or all channels on a RelayBox ('channel,ON/OFF' or 'all,ON/OFF')."""
        resolved_device_name = self.device_manager.resolve_step_device_name(step.device)
        if "RLB" not in resolved_device_name:
            raise Exception("TOGGLE is only available for Device='RLB'")

        adapter = self.device_manager.get_adapter(resolved_device_name)
        if not adapter:
            raise Exception("RelayBox is not connected")

        channel, on = self._parse_toggle_command(step.command)

        # Some relay adapters (USB HID) must be opened per step to avoid
        # multiple instances interfering with each other.
        lazy = getattr(adapter, "lazy_per_step", False)
        if lazy:
            adapter.open()
        try:
            if channel == "all":
                adapter.set_all(on)
                result.response = "all"
                result.result = "PASS"
                result.info = f"RelayBox all relays {'opened' if on else 'closed'}"
                self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] RelayBox all relays {'opened' if on else 'closed'}", "INFO")
            else:
                adapter.set_channel(channel, on)
                state = adapter.read_channel(channel)
                # Adapters whose board reports its real relay state (the USB HID
                # board) must agree with the command; others only record it.
                if getattr(adapter, "verify_readback", False) and bool(state) != bool(on):
                    raise Exception(
                        f"RelayBox channel {channel} did not switch {'on' if on else 'off'} (read back {state})"
                    )
                result.response = str(state)
                result.result = "PASS"
                result.info = f"RelayBox channel {channel} {'opened' if on else 'closed'}, state={state}"
                self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] RelayBox channel {channel} state={state}", "INFO")
        finally:
            if lazy:
                adapter.close()

    def _run_scripting_step(self, step: TestStep, result: StepResult, limits=None):
        """Execute scripts/<name>.py in-process with access to device_manager, state and args."""
        script_name, args = self._parse_scripting_command(step.command)
        script_path = os.path.join(self.scripts_dir, f"{script_name}.py")
        if not os.path.isfile(script_path):
            raise Exception(f"Script not found: {script_name}.py")

        with open(script_path, "r", encoding="utf-8") as f:
            code = f.read()

        # Run the script in-process so it can access the app's connected adapters.
        namespace = {
            "__name__": "__main__",
            "__file__": script_path,
            "args": args,
            "device_manager": self.device_manager,
            "state": self.state,
            "log": lambda msg: self.event_bus.emit(EventBus.LOG_MESSAGE, f"[Script:{script_name}] {msg}", "INFO"),
        }

        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] Running script: {script_name} args={args}", "INFO")

        buf = io.StringIO()
        saved_argv = sys.argv
        sys.argv = [script_path, *args]
        try:
            with redirect_stdout(buf):
                exec(compile(code, script_path, "exec"), namespace)
            exit_code = 0
        except SystemExit as e:
            exit_code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        except Exception as exc:
            raise Exception(f"Script {script_name} raised: {exc}")
        finally:
            sys.argv = saved_argv

        result.response = buf.getvalue().strip()
        if exit_code == 0:
            result.result = "PASS"
            result.info = f"Script {script_name} completed (exit 0)"
        else:
            result.result = "FAIL"
            result.info = f"Script {script_name} failed (exit {exit_code})"

    def _run_flash_dsp_step(self, step: TestStep, result: StepResult, limits=None):
        """Run the DSP flash tool (config/dsp_flash/dslite.bat) and capture its output.

        The subprocess stdout/stderr is streamed to the log; the step passes only
        when the output contains 'Success' (the final uppercase marker).
        """
        base = os.path.dirname(self.scripts_dir) if self.scripts_dir else os.getcwd()
        dsp_dir = os.path.join(base, "config", "dsp_flash")
        bat_path = os.path.join(dsp_dir, "dslite.bat")
        if not os.path.isfile(bat_path):
            raise Exception(f"FLASH_DSP dslite.bat not found: {bat_path}")

        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] FLASH_DSP starting: {bat_path}", "INFO")

        proc = subprocess.Popen(
            ["cmd", "/c", bat_path],
            cwd=dsp_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

        output_lines = []
        for line in proc.stdout:
            text = line.rstrip()
            if text:
                output_lines.append(text)
                self.event_bus.emit(EventBus.LOG_MESSAGE, f"[FLASH_DSP] {text}", "INFO")
        proc.wait()

        full_output = "\n".join(output_lines)
        if "Success" not in full_output:
            raise Exception(f"FLASH_DSP failed: 'Success' not found in output (exit code={proc.returncode})")

        result.response = full_output
        result.result = "PASS"
        result.info = "FLASH_DSP flash completed successfully"
        self.event_bus.emit(EventBus.LOG_MESSAGE, "[TestRunnerService] FLASH_DSP success", "INFO")

    def _run_input_step(self, step: TestStep, result: StepResult, limits=None):
        """Prompt the operator for a numeric value and store it as a measurement."""
        prompt_text = (step.command or "Input").strip()
        raw = self._prompt_input(prompt_text)
        if raw is None:
            raise Exception("INPUT cancelled by operator")

        result.response = raw
        eval_data = step.evaluate(raw, limits)
        self._apply_evaluation(result, eval_data)

    def _run_flash_image_step(self, step: TestStep, result: StepResult, limits=None):
        """Execute a BQ flash-stream file's W/C/X commands.

        The target chip is selected by the Device column (MCP:0x08 for BQ76952,
        MCP:0x55 for BQ34110). The Command column holds the bare .fs file name,
        looked up under config/flash_stream/.

        File format (TI BQ flash stream, all numeric tokens are hexadecimal):
            ; comment
            W: <i2c_addr> <reg> <data bytes...>   write bytes starting at reg
            C: <i2c_addr> <reg> <data bytes...>   read back and compare
            X: <delay_ms>                          delay in milliseconds

        The per-line i2c_addr token is ignored; the chip address comes from the
        Device column. A fixed 0.2 s pause is inserted between processed lines.
        """
        file_name = (step.command or "").strip()
        if not file_name:
            raise Exception("FLASH_IMAGE requires a file name")

        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("FLASH_IMAGE requires Device='MCP:0x..' to select the target chip")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        use_fallback = addr == 0x55

        base = os.path.dirname(self.scripts_dir) if self.scripts_dir else os.getcwd()
        file_path = os.path.join(base, "config", "flash_stream", file_name)

        if not os.path.isfile(file_path):
            raise Exception(f"Flash stream file not found: {file_path}")

        total_writes = 0
        with open(file_path, "r", encoding="utf-8") as f:
            for lineno, line in enumerate(f, start=1):
                text = line.strip()
                if not text or text.startswith(";"):
                    continue
                cmd, _, rest = text.partition(":")
                cmd = cmd.strip().upper()
                tokens = rest.split()
                if not tokens:
                    continue

                if cmd == "W":
                    # tokens[0] is the per-line i2c_addr; ignored in favor of Device addr.
                    reg = int(tokens[1], 16)
                    data = [int(t, 16) for t in tokens[2:]]
                    for i, byte in enumerate(data):
                        if self.state.should_abort_run():
                            raise Exception("FLASH_IMAGE aborted by stop request")
                        if use_fallback:
                            ok = adapter.write_register_with_fallback(addr, reg + i, byte)
                        else:
                            ok = adapter.write_register(addr, reg + i, byte)
                        if not ok:
                            raise Exception(f"FLASH_IMAGE write failed at line {lineno}, reg={reg + i:#x}")
                    total_writes += len(data)
                elif cmd == "C":
                    reg = int(tokens[1], 16)
                    data = [int(t, 16) for t in tokens[2:]]
                    for i, expected in enumerate(data):
                        if use_fallback:
                            val = adapter.read_register_with_fallback(addr, reg + i, 1)
                        else:
                            val = adapter.read_register(addr, reg + i, 1)
                        if val != expected:
                            raise Exception(f"FLASH_IMAGE compare failed at line {lineno}, reg={reg + i:#x}: expected {expected:#x}, got {val}")
                elif cmd == "X":
                    delay_ms = int(tokens[0], 16)
                    time.sleep(delay_ms / 1000.0)
                else:
                    raise Exception(f"Unknown FLASH_IMAGE command '{cmd}' at line {lineno}")

                time.sleep(0.2)

        result.response = str(total_writes)
        result.result = "PASS"
        result.info = f"FLASH_IMAGE wrote {total_writes} bytes from {file_name} (addr={addr:#x})"
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] FLASH_IMAGE wrote {total_writes} bytes to addr={addr:#x}", "INFO")

    def _prompt_input(self, prompt_text: str):
        """Show a modal input dialog on the UI thread and block until it closes."""
        if self._ui_invoke is None:
            raise Exception("INPUT requires a UI invoke callback")

        holder = {}
        done = threading.Event()

        def _show():
            """Run the Tk dialog on the UI thread and record its result or error."""
            try:
                from tkinter import simpledialog
                holder["value"] = simpledialog.askstring("Test Step Input", prompt_text)
            except Exception as exc:
                holder["error"] = exc
            finally:
                done.set()

        self._ui_invoke(_show)
        done.wait()
        if holder.get("error"):
            raise Exception(f"INPUT dialog failed: {holder['error']}")
        return holder.get("value")

    def _run_confirm_step(self, step: TestStep, result: StepResult, limits=None):
        """Show a message (with optional [step] references) and ask the operator to confirm."""
        message = self._substitute_confirm_references(step.command or "")
        ok = self._prompt_confirm(message)
        if ok:
            result.result = "PASS"
            result.info = "Operator confirmed"
        else:
            result.result = "FAIL"
            result.info = "Operator cancelled"

    def _substitute_confirm_references(self, message: str) -> str:
        """Replace [step] references in a CONFIRM message with their values; unresolvable refs stay as-is."""
        def replace(match):
            """Resolve one [step] / [step:index] token for display, falling back to the raw text."""
            ref = match.group(0)
            try:
                value, _ = expr.resolve_measurement_reference(self.state, ref)
                return str(value)
            except Exception:
                return ref
        return re.sub(r'\[\d+(?::\d+)?\]', replace, message)

    def _prompt_confirm(self, message: str):
        """Show a confirm dialog on the UI thread and block until it closes."""
        if self._ui_invoke is None:
            raise Exception("CONFIRM requires a UI invoke callback")

        holder = {}
        done = threading.Event()

        def _show():
            """Run the Tk dialog on the UI thread and record its result or error."""
            try:
                from tkinter import messagebox
                holder["value"] = messagebox.askokcancel("Test Step Confirm", message)
            except Exception as exc:
                holder["error"] = exc
            finally:
                done.set()

        self._ui_invoke(_show)
        done.wait()
        if holder.get("error"):
            raise Exception(f"CONFIRM dialog failed: {holder['error']}")
        return holder.get("value")

    def _pause_after_step(self, step_result: StepResult):
        """In debug mode, pause after each step from the configured start step on.

        Next keeps debugging, Stop aborts the run and Exit Debug Mode turns the
        pausing off so the run finishes normally.
        """
        if self._ui_invoke is None:
            return  # no UI callback (e.g. unit tests) — skip the pause
        if step_result.step_number < self.state.run.debug_start_step:
            return

        message = f"Step {step_result.step_number} completed (result={step_result.result})."
        action = self._prompt_debug_action(message)

        if action == "stop":
            self.state.request_run_abort()
        elif action == "exit":
            self.state.set_run_debug(False)

    def _prompt_debug_action(self, message: str) -> str:
        """Show the Debug Pause dialog on the UI thread and block until it closes."""
        holder = {}
        done = threading.Event()

        def _show():
            """Run the Tk dialog on the UI thread and record its result or error."""
            try:
                from ui.widgets.debug_pause_dialog import DebugPauseDialog
                holder["value"] = DebugPauseDialog(message).result
            except Exception as exc:
                holder["error"] = exc
            finally:
                done.set()

        self._ui_invoke(_show)
        done.wait()
        if holder.get("error"):
            raise Exception(f"Debug dialog failed: {holder['error']}")
        return holder.get("value") or "next"

    def _run_bps_write_step(self, step: TestStep, result: StepResult, limits=None):
        """Open the BPS on its CAN channel, send one write command, then close it."""
        cmd_code, value, data_bytes = self._parse_bps_write_command(step.command)
        adapter = self._get_bps_adapter(step.device)
        adapter.open()
        try:
            written = adapter.write_command(cmd_code, value, data_bytes)
        finally:
            adapter.close()
        if not written:
            raise Exception(f"BPS write failed: cmd=0x{cmd_code:04X}")
        result.result = "PASS"
        result.info = f"BPS write cmd=0x{cmd_code:04X} value={value} bytes={data_bytes}"

    def _run_bps_read_step(self, step: TestStep, result: StepResult, limits=None):
        """Open the BPS on its CAN channel, read one command value, then close it."""
        cmd_code, data_bytes = self._parse_bps_read_command(step.command)
        adapter = self._get_bps_adapter(step.device)
        adapter.open()
        try:
            value = adapter.read_command(cmd_code, data_bytes)
        finally:
            adapter.close()
        if value is None:
            raise Exception(f"BPS read failed: cmd=0x{cmd_code:04X}")
        result.response = str(value)
        eval_data = step.evaluate(str(value), limits)
        self._apply_evaluation(result, eval_data)

    def _run_get_info_step(self, step: TestStep, result: StepResult, limits=None):
        """Return a Run-tab metadata field or the loaded Test Step File name."""
        value = self._get_info_value(step.command)
        field_label = (step.command or "").strip()
        result.response = value

        # Store the value as a measurement so it shows in the Run table.
        result.measurement_items = [field_label]
        result.measurement_values = [value]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": field_label, "unit": "", "value": value, "lower_limit": None, "higher_limit": None}
        ]

        if step.pass_criteria and any(c.strip() for c in step.pass_criteria):
            eval_data = step.evaluate(value, limits)
            result.result = eval_data["result"]
            result.info = eval_data["info"]
        else:
            result.result = "PASS"
            result.info = f"{step.command} = {value}"

    def _get_info_value(self, field_name):
        """Return a run metadata field (ProductID, WorkOrder, ...) or the loaded config name."""
        key = re.sub(r'[^a-z0-9]', '', (field_name or "").strip().lower())
        with self.state.locked():
            current_run = self.state.run.current_run
            config_name = self.state.config.current_config_name

        metadata = current_run.metadata if current_run else {}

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
            return config_name or ""

        raise Exception(
            f"Unknown GET_INFO field: '{field_name}'. "
            "Supported: ProductID, WorkOrder, EmployeeID, ProductSerial, StartingTimestamp, TestStepFile"
        )

    def _run_write_serial_step(self, step: TestStep, result: StepResult, limits=None):
        """Write a serial number to the BQ chip selected by the Device column.

        Command is either a literal serial text or a '[StepNumber]' reference to
        a prior step whose value (text or numeric) supplies the serial.
        """
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("WRITE_SERIAL requires Device='MCP:0x..' to select the target chip")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        serial = self._resolve_serial_text(step.command)
        if not serial:
            raise Exception("WRITE_SERIAL requires a non-empty serial value")

        if not adapter.write_register(addr, 0x3E, 0x70):
            raise Exception("WRITE_SERIAL write failed at reg=0x3E")
        if not adapter.write_register(addr, 0x3F, 0x00):
            raise Exception("WRITE_SERIAL write failed at reg=0x3F")
        time.sleep(0.5)

        checksum = 0x70
        for idx, char in enumerate(serial):
            if not adapter.write_register(addr, 0x40 + idx, ord(char)):
                raise Exception(f"WRITE_SERIAL write failed at reg={0x40 + idx:#x}")
            checksum += ord(char)

        checksum = (~checksum) & 0xFF
        length = idx + 5
        if not adapter.write_register(addr, 0x60, checksum):
            raise Exception("WRITE_SERIAL write failed at reg=0x60")
        if not adapter.write_register(addr, 0x61, length):
            raise Exception("WRITE_SERIAL write failed at reg=0x61")

        result.response = serial
        result.result = "PASS"
        result.info = f"WRITE_SERIAL wrote '{serial}' (length={length}, checksum={checksum:#x})"
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] WRITE_SERIAL wrote '{serial}' to addr={addr:#x}", "INFO")

    def _run_read_serial_step(self, step: TestStep, result: StepResult, limits=None):
        """Read the serial number from the BQ chip selected by the Device column.

        The Command column optionally holds the number of bytes to read; when
        empty it defaults to 11 bytes (registers 0x40..0x4A).
        """
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("READ_SERIAL requires Device='MCP:0x..' to select the target chip")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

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

        serial_num = ''
        for n in range(length):
            val = adapter.read_register(addr, 0x40 + n, 1)
            if val is None:
                raise Exception(f"READ_SERIAL read failed at reg={0x40 + n:#x}")
            input = chr(val)
            if input == '\x00':
                break
            serial_num += input

        result.response = serial_num
        result.measurement_items = ["Serial"]
        result.measurement_values = [serial_num]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": "Serial", "unit": "", "value": serial_num, "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = f"READ_SERIAL read '{serial_num}'"
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] READ_SERIAL read '{serial_num}' from addr={addr:#x}", "INFO")

    def _run_cal_board_offset_step(self, step: TestStep, result: StepResult, limits=None):
        """Run board offset calibration on the BQ chip selected by Device.

        For MCP:0x08 (BQ76952) this runs the zero-current ADC calibration; for
        MCP:0x55 (BQ34110) it sends the Board Offset subcommand (0x09) and waits
        for BCA/CCA to clear.
        """
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("CAL_BOARD_OFFSET requires Device='MCP:0x..' to select the target chip")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        if addr == 0x55:
            self._cal_fg_board_offset(step, result, addr, adapter)
            return

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"CAL_BOARD_OFFSET write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int) -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = adapter.read_register(addr, reg, length)
            if val is None:
                raise Exception(f"CAL_BOARD_OFFSET read failed at reg={reg:#x}")
            return val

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

        # Read and average 5 ADC counts (16-bit signed).
        raw_adc_total = 0
        for _ in range(5):
            write_reg(0x3E, 0x81)
            write_reg(0x3F, 0xF0)
            time.sleep(0.5)
            raw = read_reg(0x43, 2)
            if raw >= 0x8000:
                raw -= 0x10000
            raw_adc_total += raw
        raw_adc_avg = raw_adc_total // 5

        # Read Coulomb Counter Offset Samples from RAM 0x91C6.
        write_reg(0x3E, 0xC6)
        write_reg(0x3F, 0x91)
        offset_samples = read_reg(0x40, 2)

        # Calculate Board Offset and convert to 2 signed little-endian bytes.
        board_offset = raw_adc_avg * offset_samples
        data_bytes = board_offset.to_bytes(2, byteorder='little', signed=True)

        # Enter CONFIG_UPDATE mode.
        write_reg(0x3E, 0x90)
        write_reg(0x3F, 0x00)
        time.sleep(0.5)

        # Write Board Offset to RAM 0x91C8.
        write_reg(0x3E, 0xC8)
        write_reg(0x3F, 0x91)
        write_reg(0x40, data_bytes[0])
        write_reg(0x41, data_bytes[1])

        # Compute checksum and length, then write them.
        checksum_sum = 0x91 + 0xC8 + sum(data_bytes)
        checksum = (~checksum_sum) & 0xFF
        length_val = 2 + len(data_bytes) + 2
        write_reg(0x60, checksum)
        write_reg(0x61, length_val)

        # Exit CONFIG_UPDATE mode.
        write_reg(0x3E, 0x92)
        write_reg(0x3F, 0x00)
        time.sleep(0.5)

        # Disable Sleep Mode.
        write_reg(0x3E, 0x9A)
        write_reg(0x3F, 0x00)

        result.response = str(board_offset)
        result.measurement_items = ["BoardOffset"]
        result.measurement_values = [board_offset]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": "BoardOffset", "unit": "", "value": board_offset, "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (
            f"CAL_BOARD_OFFSET board_offset={board_offset} "
            f"(raw_adc_avg={raw_adc_avg}, offset_samples={offset_samples})"
        )
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] CAL_BOARD_OFFSET board_offset={board_offset}", "INFO")

    def _cal_fg_board_offset(self, step: TestStep, result: StepResult, addr: int, adapter):
        """BQ34110 (0x55) Board Offset calibration: subcommand 0x09 + wait for BCA/CCA."""
        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"CAL_BOARD_OFFSET write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int, byte_order: str = 'little') -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = adapter.read_register(addr, reg, length, byte_order=byte_order)
            if val is None:
                raise Exception(f"CAL_BOARD_OFFSET read failed at reg={reg:#x}")
            return val

        write_reg(0x3E, 0x09)
        write_reg(0x3F, 0x00)

        # Wait for BCA and CCA to clear after sending the Board Offset command. The
        # 0x00 status word is big-endian here: BCA (bit 4) and CCA (bit 5) live in the
        # second byte read from 0x00, so it must be read with byte_order='big'
        # (verified on the bench - do not "fix" this back to little-endian).
        def read_status() -> int:
            """Read the 0x00 status word for the BCA/CCA wait."""
            return read_reg(0x00, 2, byte_order='big')

        self._wait_fg_cal_clear(read_status, "CAL_BOARD_OFFSET")

        result.result = "PASS"
        result.info = "CAL_BOARD_OFFSET board offset calibration complete"
        self.event_bus.emit(EventBus.LOG_MESSAGE, "[TestRunnerService] CAL_BOARD_OFFSET (0x55) board offset complete", "INFO")

    def _run_cal_cc_offset_step(self, step: TestStep, result: StepResult, limits=None):
        """Run CC offset calibration on the BQ34110 (0x55) selected by Device."""
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("CAL_CC_OFFSET requires Device='MCP:0x..' to select the target chip")

        if addr != 0x55:
            raise Exception("CAL_CC_OFFSET is only available for Device='MCP:0x55'")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"CAL_CC_OFFSET write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int, byte_order: str = 'little') -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = None
            start = time.time()
            while val is None:
                if self.state.should_abort_run():
                    raise Exception(f"CAL_CC_OFFSET aborted while reading reg={reg:#x}")
                if time.time() - start > 60*60:
                    raise Exception(f"Timed out reading from I2C (0x00=0x{reg:#x})")
                val = adapter.read_register(addr, reg, length, byte_order=byte_order)

            return val

        # Send CC Offset command.
        write_reg(0x3E, 0x0A)
        write_reg(0x3F, 0x00)

        # Wait for BCA and CCA to clear after sending the CC Offset command. The 0x00
        # status word is big-endian here: BCA (bit 4) and CCA (bit 5) live in the second
        # byte read from 0x00, so it must be read with byte_order='big'
        # (verified on the bench - do not "fix" this back to little-endian).
        def read_status() -> int:
            """Read the 0x00 status word for the BCA/CCA wait."""
            return read_reg(0x00, 2, byte_order='big')

        self._wait_fg_cal_clear(read_status, "CAL_CC_OFFSET")

        # Send CC Offset Save command.
        write_reg(0x3E, 0x0B)
        write_reg(0x3F, 0x00)

        result.result = "PASS"
        result.info = "CAL_CC_OFFSET CC offset calibration complete"
        self.event_bus.emit(EventBus.LOG_MESSAGE, "[TestRunnerService] CAL_CC_OFFSET CC offset complete", "INFO")

    def _wait_fg_cal_clear(self, read_status, action: str, timeout: float = 120.0):
        """Wait until BCA (bit 4) and CCA (bit 5) of the 0x00 status word clear.

        ``read_status`` returns the status word already interpreted in the byte order the
        caller's calibration subcommand uses. The wait is bounded by ``timeout`` and gives
        up as soon as the run is asked to stop, so a chip that never clears BCA/CCA cannot
        leave the worker (and the run) stuck forever.
        """
        start = time.time()
        while True:
            if self.state.should_abort_run():
                raise Exception(f"{action} aborted while waiting for BCA/CCA to clear")
            status = read_status()
            bca = (status >> 4) & 0x01
            cca = (status >> 5) & 0x01
            if bca == 0 and cca == 0:
                return
            if time.time() - start > timeout:
                raise Exception(f"{action} timed out waiting for BCA/CCA to clear (0x00=0x{status:04X})")
            time.sleep(0.5)

    @staticmethod
    def _float_to_bq34110_f4(value):
        """Convert a float to BQ34110 proprietary F4 format (4 bytes)."""
        if value == 0:
            return [0x00, 0x00, 0x00, 0x00]
        val = float(value)
        sign = 0
        if val < 0:
            sign = 1
            val = -val

        tmp = val * (1 + 2 ** -25)
        exp = 0
        if tmp < 0.5:
            while tmp < 0.5:
                tmp *= 2
                exp -= 1
        elif tmp >= 1.0:
            while tmp >= 1.0:
                tmp /= 2
                exp += 1
        if exp > 127:
            exp = 127
        elif exp < -128:
            exp = -128

        tmp *= 2 ** 8
        byte2 = int(tmp)
        tmp = 256 * (tmp - byte2)
        byte1 = int(tmp)
        tmp = 256 * (tmp - byte1)
        byte0 = int(tmp)

        byte2 &= 0x7F
        if sign:
            byte2 |= 0x80
        return [exp + 128, byte2, byte1, byte0]

    def _sample_avg_raw_voltage(self, read_raw, samples: int = 5, interval_sec: float = 1.0) -> float:
        """Average `samples` raw readings from `read_raw`, `interval_sec` apart."""
        values = []
        for _ in range(samples):
            values.append(read_raw())
            time.sleep(interval_sec)
        return sum(values) / len(values)

    def _resolve_applied_voltage(self, action: str, voltage_text: str) -> float:
        """Parse an applied voltage in volts as a literal or [StepNumber] reference."""
        voltage_text = (voltage_text or "").strip()
        if re.fullmatch(r'\[(\d+)\]', voltage_text):
            voltage, _ = expr.resolve_measurement_reference(self.state, voltage_text)
            return voltage
        try:
            return float(voltage_text)
        except ValueError:
            raise Exception(f"{action} invalid voltage: '{voltage_text}'")

    def _resolve_get_adc_average(self, action: str, adc_text: str) -> float:
        """Return the raw ADC measured by an explicit [StepNumber] GET_ADC step, or by the latest one."""
        reference = adc_text or self._latest_get_adc_reference(action)
        try:
            avg_raw_voltage, _ = expr.resolve_measurement_reference(self.state, reference)
        except Exception as exc:
            raise Exception(f"{action} requires a [StepNumber] reference to a prior GET_ADC: {exc}")
        return float(avg_raw_voltage)

    def _latest_get_adc_reference(self, action: str) -> str:
        """Build a [StepNumber] reference to the most recent GET_ADC result of this run."""
        with self.state.locked():
            active_run = self.state.run.current_run
        if active_run is None:
            raise Exception(f"{action}: no active run available")
        prior = next((sr for sr in reversed(active_run.results)
                      if (sr.action or "").upper() == "GET_ADC"), None)
        if prior is None:
            raise Exception(f"{action}: no prior GET_ADC step in this run")
        return f"[{prior.step_number}]"

    def _cal_fg_voltage_divider(self, step: TestStep, result: StepResult, addr: int, adapter):
        """Calibrate the voltage divider on the BQ34110 (0x55); command is the applied voltage in volts."""
        voltage_applied = 1000 * self._resolve_applied_voltage("CAL_VOL", step.command)

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"CAL_VOL write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int, byte_order: str = 'little') -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = adapter.read_register(addr, reg, length, byte_order=byte_order)
            if val is None:
                raise Exception(f"CAL_VOL read failed at reg={reg:#x}")
            return val

        avg_raw_voltage = self._sample_avg_raw_voltage(lambda: read_reg(0x7C, 2))

        # Read current voltage divider from DF 0x4010.
        write_reg(0x3E, 0x10)
        write_reg(0x3F, 0x40)
        current_divider = read_reg(0x40, 2, byte_order='big')

        # Calculate and write the new voltage divider.
        new_divider = int((current_divider * voltage_applied) / avg_raw_voltage)
        write_reg(0x3E, 0x10)
        write_reg(0x3F, 0x40)
        time.sleep(0.5)
        addr_l = new_divider & 0xFF
        addr_h = (new_divider >> 8) & 0xFF
        write_reg(0x40, addr_h)
        write_reg(0x41, addr_l)
        checksum = (~((addr_l + addr_h + 0x10 + 0x40) & 0xFF)) & 0xFF
        write_reg(0x60, checksum)
        write_reg(0x61, 0x06)

        result.response = str(new_divider)
        result.measurement_items = ["VoltageDivider"]
        result.measurement_values = [new_divider]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": "VoltageDivider", "unit": "", "value": new_divider, "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = f"CAL_VOL new_voltage_divider={new_divider} (avg_raw_voltage={avg_raw_voltage:.2f})"
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] CAL_VOL new_divider={new_divider}", "INFO")

    def _run_cal_vol_step(self, step: TestStep, result: StepResult, limits=None):
        """Calibrate a voltage on the BQ chip selected by Device.

        For MCP:0x55 (BQ34110) this calibrates the voltage divider; the command is the
        applied voltage in volts. For MCP:0x08 (BQ76952) it calibrates a cell/Pack/TOS/LD
        sensor; command format 'sensor,voltage_v'.
        """
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("CAL_VOL requires Device='MCP:0x..' to select the target chip")
        if addr not in (0x08, 0x55):
            raise Exception(f"CAL_VOL is only available for Device='MCP:0x08' or 'MCP:0x55' (got {addr:#x})")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        if addr == 0x55:
            self._cal_fg_voltage_divider(step, result, addr, adapter)
            return

        parts = [p.strip() for p in (step.command or "").split(",")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception("CAL_VOL format on MCP:0x08: 'sensor,voltage_v' (e.g. 'cell_1,3.0' or 'pack,48.0')")

        sensor_name = parts[0].strip().lower()
        voltage = self._resolve_applied_voltage("CAL_VOL", parts[1])
        cell_no, pack_sensor = self._resolve_volt_sensor("CAL_VOL", sensor_name)

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"CAL_VOL write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int) -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = adapter.read_register(addr, reg, length)
            if val is None:
                raise Exception(f"CAL_VOL read failed at reg={reg:#x}")
            return val

        if cell_no is not None:
            # Cell: 24-bit ADC, voltage in mV.
            read_addr = 0x40 + ((cell_no - 1) % 4) * 8
            write_reg(0x3E, 0x71 + (cell_no - 1) // 4)
            write_reg(0x3F, 0x00)
            time.sleep(0.1)
            adc_list = []
            while adc_list == []:
                for _ in range(5):
                    adc_list.append(read_reg(read_addr, 4))
                if 100 * np.std(adc_list) / np.mean(adc_list) > 0.02:  # Check if the standard deviation is within 2% of the mean
                    adc_list = []
            adc = sum(adc_list) // len(adc_list)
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

        self._apply_ccgain_calibration("CAL_VOL", addr, adapter, sensor_name, cell_no, pack_sensor, voltage, adc, result,
                                       output_adc=True)

    def _run_cal_curr_step(self, step: TestStep, result: StepResult, limits=None):
        """Calibrate CC gain and CC delta on BQ34110 (0x55)."""
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("CAL_CURR requires Device='MCP:0x..' to select the target chip")
        if addr != 0x55:
            raise Exception("CAL_CURR is only available for Device='MCP:0x55'")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        current_text = (step.command or "").strip()
        if re.fullmatch(r'\[(\d+)\]', current_text):
            applied_current, _ = expr.resolve_measurement_reference(self.state, current_text)
        else:
            try:
                applied_current = float(current_text)
            except ValueError:
                raise Exception(f"CAL_CURR invalid applied current: '{current_text}'")

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"CAL_CURR write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int, byte_order: str = 'little') -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = adapter.read_register(addr, reg, length, byte_order=byte_order)
            if val is None:
                raise Exception(f"CAL_CURR read failed at reg={reg:#x}")
            return val

        def read_df_int16(address: int) -> int:
            """Read a signed 16-bit Data Flash word by address."""
            write_reg(0x3E, address & 0xFF)
            write_reg(0x3F, (address >> 8) & 0xFF)
            val = read_reg(0x40, 2, byte_order='big')
            if val >= 0x8000:
                val -= 0x10000
            return val

        def read_df_int8(address: int) -> int:
            """Read a signed 8-bit Data Flash byte by address."""
            write_reg(0x3E, address & 0xFF)
            write_reg(0x3F, (address >> 8) & 0xFF)
            val = read_reg(0x40, 1)
            if val >= 0x80:
                val -= 0x100
            return val

        def write_df_block(address: int, data_bytes):
            """Write a Data Flash block plus its checksum and length registers."""
            addr_l = address & 0xFF
            addr_h = (address >> 8) & 0xFF
            write_reg(0x3E, addr_l)
            write_reg(0x3F, addr_h)
            for i, b in enumerate(data_bytes):
                write_reg(0x40 + i, b)
            checksum = (~((addr_l + addr_h + sum(data_bytes)) & 0xFF)) & 0xFF
            write_reg(0x60, checksum)
            write_reg(0x61, 0x08)
            time.sleep(0.1)

        # Average 5 raw current samples (signed 16-bit little-endian).
        samples = []
        for _ in range(5):
            raw = read_reg(0x7A, 2)
            if raw >= 0x8000:
                raw -= 0x10000
            samples.append(raw)
            time.sleep(1)
        avg_raw_current = sum(samples) / len(samples)

        cc_offset = read_df_int16(0x4008)
        board_offset_ma = read_df_int8(0x400C) / 1000.0

        compensated_raw = avg_raw_current - (cc_offset + board_offset_ma) / 16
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
            {"item": "CCGain", "unit": "", "value": cc_gain, "lower_limit": None, "higher_limit": None},
            {"item": "CCDelta", "unit": "", "value": cc_delta, "lower_limit": None, "higher_limit": None},
        ]
        result.result = "PASS"
        result.info = f"CAL_CURR cc_gain={cc_gain:.6f}, cc_delta={cc_delta:.6f}"
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] CAL_CURR cc_gain={cc_gain:.6f}, cc_delta={cc_delta:.6f}", "INFO")

    def _run_check_pf_step(self, step: TestStep, result: StepResult, limits=None):
        """Check one BQ Permanent Fail flag; output 0 (not triggered) or 1 (triggered)."""
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("CHECK_PF requires Device='MCP:0x..' to select the target chip")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        code = (step.command or "").strip().upper()
        pf_info = self._PF_BITS.get(code)
        if pf_info is None:
            raise Exception(
                f"CHECK_PF unknown code: '{code}'. Supported: {', '.join(sorted(self._PF_BITS))}"
            )

        reg, bit = pf_info
        raw = adapter.read_register(addr, reg, 1)
        if raw is None:
            raise Exception(f"CHECK_PF read failed at reg={reg:#x}")
        triggered = (raw >> bit) & 0x01

        result.response = str(triggered)
        result.measurement_items = [code]
        result.measurement_values = [triggered]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": code, "unit": "", "value": triggered, "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = f"CHECK_PF {code}={'TRIGGERED' if triggered else 'OK'} (raw=0x{raw:02X})"
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] CHECK_PF {code}={triggered}", "INFO")

    def _run_check_safety_a_step(self, step: TestStep, result: StepResult, limits=None):
        """Check one BQ Safety A flag across Alert (0x02) and Status (0x03); output 0/1."""
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("CHECK_SAFETY_A requires Device='MCP:0x..' to select the target chip")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        code = (step.command or "").strip().upper()
        bit = self._SAFETY_A_BITS.get(code)
        if bit is None:
            raise Exception(
                f"CHECK_SAFETY_A unknown code: '{code}'. Supported: {', '.join(sorted(self._SAFETY_A_BITS))}"
            )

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
            {"item": code, "unit": "", "value": triggered, "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (
            f"CHECK_SAFETY_A {code}={'TRIGGERED' if triggered else 'OK'} "
            f"(alert=0x{alert:02X}, status=0x{status:02X})"
        )
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] CHECK_SAFETY_A {code}={triggered}", "INFO")

    def _run_check_connection_step(self, step: TestStep, result: StepResult, limits=None):
        """Check whether the target chip is connected; output 0 (not connected) or 1 (connected)."""
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("CHECK_CONNECTION requires Device='MCP:0x..' to select the target chip")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        connected = adapter.check_connection(addr)
        output = 1 if connected else 0

        result.response = str(output)
        result.measurement_items = [f"0x{addr:02X}"]
        result.measurement_values = [output]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": f"0x{addr:02X}", "unit": "", "value": output, "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = f"CHECK_CONNECTION 0x{addr:02X}={'CONNECTED' if connected else 'NOT CONNECTED'}"
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] CHECK_CONNECTION 0x{addr:02X}={output}", "INFO")

    def _run_set_gpio_step(self, step: TestStep, result: StepResult, limits=None):
        """Configure an MCP2221 GPIO pin: write for output, read for input.

        Command format: 'pin,function[,value]'
            - output: 'gp1,GPIO_OUT,True'
            - input:  'gp1,GPIO_IN'  (reads and stores the pin value)
        """
        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        parts = [p.strip() for p in (step.command or "").split(",")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            raise Exception("SET_GPIO format: 'pin,function[,value]' (e.g. 'gp1,GPIO_OUT,True' or 'gp1,GPIO_IN')")

        pin = parts[0].lower()
        function = parts[1].upper()

        value = None
        if len(parts) > 2 and parts[2]:
            value_text = parts[2].strip().lower()
            if value_text in ("true", "1", "on", "yes"):
                value = True
            elif value_text in ("false", "0", "off", "no"):
                value = False
            else:
                raise Exception(f"SET_GPIO invalid value: '{parts[2]}'")

        out = adapter.set_gpio(pin, function, value)

        if function == "GPIO_IN":
            if out is None:
                raise Exception(f"SET_GPIO read failed: pin={pin}")
            result.response = str(out)
            result.measurement_items = [pin]
            result.measurement_values = [out]
            result.measurement_units = [""]
            result.lower_limits = [None]
            result.upper_limits = [None]
            result.metadata["all_measurements"] = [
                {"item": pin, "unit": "", "value": out, "lower_limit": None, "higher_limit": None}
            ]
            result.result = "PASS"
            result.info = f"SET_GPIO {pin} (input) = {out}"
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] SET_GPIO {pin}={out}", "INFO")
        else:
            if out is None or out is False:
                raise Exception(f"SET_GPIO failed: pin={pin}, function={function}")
            result.response = f"{function}"
            result.result = "PASS"
            result.info = f"SET_GPIO {pin} {function}" + (f" = {value}" if value is not None else "")
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] SET_GPIO {pin} {function}={value}", "INFO")

    def _run_get_raw_adc_step(self, step: TestStep, result: StepResult, limits=None):
        """Read and average 5 raw ADC counts from the BQ chip selected by Device."""
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("GET_RAW_ADC requires Device='MCP:0x..' to select the target chip")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"GET_RAW_ADC write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int) -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = adapter.read_register(addr, reg, length)
            if val is None:
                raise Exception(f"GET_RAW_ADC read failed at reg={reg:#x}")
            return val

        raw_adc_total = 0
        for _ in range(5):
            write_reg(0x3E, 0x81)
            write_reg(0x3F, 0xF0)
            time.sleep(0.5)
            raw = read_reg(0x43, 2)
            if raw >= 0x8000:
                raw -= 0x10000
            raw_adc_total += raw
        avg_raw_adc = raw_adc_total // 5

        result.response = str(avg_raw_adc)
        result.measurement_items = ["AvgRawAdc"]
        result.measurement_values = [avg_raw_adc]
        result.measurement_units = [""]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": "AvgRawAdc", "unit": "", "value": avg_raw_adc, "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = f"GET_RAW_ADC avg_raw_adc={avg_raw_adc}"
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] GET_RAW_ADC avg_raw_adc={avg_raw_adc}", "INFO")

    @staticmethod
    def _parse_get_adc_command(command: str) -> tuple[str, int, float]:
        """Parse 'sensor,samples,interval_sec' -> (sensor, samples, interval_sec).

        samples and interval_sec may be omitted and default to 5 and 1.
        """
        parts = [p.strip() for p in (command or "").split(",")]
        if not parts[0] or len(parts) > 3 or any(not p for p in parts):
            raise Exception("GET_ADC format: 'sensor,samples,interval_sec' (e.g. 'cell_4,5,1')")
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

    def _run_get_adc_step(self, step: TestStep, result: StepResult, limits=None):
        """Average the raw ADC of one cell/Pack/TOS/LD sensor for a later CAL_VOL_NOADC step."""
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("GET_ADC requires Device='MCP:0x..' to select the target chip")
        if addr != 0x08:
            raise Exception("GET_ADC is only available for Device='MCP:0x08'")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        sensor_text, samples, interval_sec = self._parse_get_adc_command(step.command)
        cell_no, pack_sensor = self._resolve_volt_sensor("GET_ADC", sensor_text)
        sensor_name = f"cell_{cell_no}" if cell_no is not None else sensor_text.lower()

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"GET_ADC write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int) -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = adapter.read_register(addr, reg, length)
            if val is None:
                raise Exception(f"GET_ADC read failed at reg={reg:#x}")
            return val

        if cell_no is not None:
            # Cell: 24-bit ADC, same addressing as CAL_VOL on 0x08.
            write_reg(0x3E, 0x71 + (cell_no - 1) // 4)
            write_reg(0x3F, 0x00)
            read_addr, read_len, sign_bit, sign_offset = 0x40 + ((cell_no - 1) % 4) * 8, 4, 0x80000000, 0x100000000
        else:
            # Pack/TOS/LD: 16-bit ADC.
            write_reg(0x3E, 0x81)
            write_reg(0x3F, 0xF0)
            read_addr, read_len, sign_bit, sign_offset = pack_sensor["read_addr"], 2, 0x8000, 0x10000
        time.sleep(0.1)

        def read_raw() -> int:
            """Read one raw ADC sample and convert it from unsigned to signed."""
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
            {"item": sensor_name, "unit": "", "value": avg_raw_voltage, "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = f"GET_ADC {sensor_name} avg_raw_voltage={avg_raw_voltage:.2f} (samples={samples}, interval={interval_sec}s)"
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] GET_ADC {sensor_name} avg_raw_voltage={avg_raw_voltage:.2f}", "INFO")

    def _run_cal_ccc_step(self, step: TestStep, result: StepResult, limits=None):
        """Run CC gain and capacity gain calibration (1A) on the BQ chip selected by Device.

        Command is a '[StepNumber]' reference to a prior avg_raw_adc measurement
        (current setting 1). This step reads the current setting 2 ADC counts and
        computes cc_gain = 1000 / adc_counts_diff and cap_gain = cc_gain * 298261.6178,
        then writes both gains to RAM.
        """
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("CAL_CCC requires Device='MCP:0x..' to select the target chip")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        try:
            avg_raw_adc_1, _ = expr.resolve_measurement_reference(self.state, step.command)
        except Exception as exc:
            raise Exception(f"CAL_CCC requires a [StepNumber] reference to a prior avg_raw_adc: {exc}")

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"CAL_CCC write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int) -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = adapter.read_register(addr, reg, length)
            if val is None:
                raise Exception(f"CAL_CCC read failed at reg={reg:#x}")
            return val

        # Read and average 5 ADC counts under current setting 2 (1A).
        raw_adc_total = 0
        for _ in range(5):
            write_reg(0x3E, 0x81)
            write_reg(0x3F, 0xF0)
            time.sleep(0.5)
            raw = read_reg(0x43, 2)
            if raw >= 0x8000:
                raw -= 0x10000
            raw_adc_total += raw
        avg_raw_adc_2 = raw_adc_total // 5

        adc_counts_diff = avg_raw_adc_2 - avg_raw_adc_1
        cc_gain = -1000.0 / adc_counts_diff
        cap_gain = cc_gain * 298261.6178

        cc_bytes = struct.pack('<f', cc_gain)
        cap_bytes = struct.pack('<f', cap_gain)

        # Enter CONFIG_UPDATE mode.
        write_reg(0x3E, 0x90)
        write_reg(0x3F, 0x00)
        time.sleep(0.5)

        # Write CC Gain to RAM 0x91A8.
        write_reg(0x3E, 0xA8)
        write_reg(0x3F, 0x91)
        for i, byte in enumerate(cc_bytes):
            write_reg(0x40 + i, byte)
        checksum_sum = 0xA8 + 0x91 + sum(cc_bytes)
        write_reg(0x60, (~checksum_sum) & 0xFF)
        write_reg(0x61, 2 + len(cc_bytes) + 2)

        # Write Capacity Gain to RAM 0x91AC.
        write_reg(0x3E, 0xAC)
        write_reg(0x3F, 0x91)
        for i, byte in enumerate(cap_bytes):
            write_reg(0x40 + i, byte)
        checksum_sum = 0xAC + 0x91 + sum(cap_bytes)
        write_reg(0x60, (~checksum_sum) & 0xFF)
        write_reg(0x61, 2 + len(cap_bytes) + 2)

        # Exit CONFIG_UPDATE mode.
        write_reg(0x3E, 0x92)
        write_reg(0x3F, 0x00)
        time.sleep(0.5)

        # Disable Sleep Mode.
        write_reg(0x3E, 0x9A)
        write_reg(0x3F, 0x00)

        result.response = f"cc_gain={cc_gain:.6f}, cap_gain={cap_gain:.6f}"
        result.measurement_items = ["CCGain", "CapacityGain"]
        result.measurement_values = [cc_gain, cap_gain]
        result.measurement_units = ["", ""]
        result.lower_limits = [None, None]
        result.upper_limits = [None, None]
        result.metadata["all_measurements"] = [
            {"item": "CCGain", "unit": "", "value": cc_gain, "lower_limit": None, "higher_limit": None},
            {"item": "CapacityGain", "unit": "", "value": cap_gain, "lower_limit": None, "higher_limit": None},
        ]
        result.result = "PASS"
        result.info = (
            f"CAL_CCC cc_gain={cc_gain:.6f}, cap_gain={cap_gain:.6f} "
            f"(avg_raw_adc_2={avg_raw_adc_2}, adc_counts_diff={adc_counts_diff})"
        )
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] CAL_CCC cc_gain={cc_gain:.6f}, cap_gain={cap_gain:.6f}", "INFO")

    def _run_cal_temp_step(self, step: TestStep, result: StepResult, limits=None):
        """Calibrate a temperature sensor on the BQ chip selected by Device.

        Command format: 'sensor,reference_temp' where sensor is a short name
        (0x08: TS1/TS2/TS3/IntTemp/ALERT/HDQ/CFETOFF/DFETOFF/DCHG/DDSG;
        0x55: IntTemp/ExtTemp) and reference_temp is a Celsius literal or a
        '[StepNumber]' reference.
        """
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("CAL_TEMP requires Device='MCP:0x..' to select the target chip")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        if addr == 0x55:
            self._cal_fg_temp(step, result, addr, adapter)
            return

        parts = [p.strip() for p in (step.command or "").split(",")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception("CAL_TEMP format: 'sensor,reference_temp' (e.g. 'TS3,25.5' or 'TS3,[3]')")

        sensor_name = parts[0]
        sensor = self._TEMP_SENSORS.get(sensor_name.upper())
        if sensor is None:
            raise Exception(
                f"CAL_TEMP unknown sensor: '{sensor_name}'. "
                f"Supported: {', '.join(sorted(self._TEMP_SENSORS))}"
            )

        temp_text = parts[1]
        if re.fullmatch(r'\[(\d+)\]', temp_text):
            reference_temp, _ = expr.resolve_measurement_reference(self.state, temp_text)
        else:
            try:
                reference_temp = float(temp_text)
            except ValueError:
                raise Exception(f"CAL_TEMP invalid reference_temp: '{temp_text}'")

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"CAL_TEMP write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int) -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = adapter.read_register(addr, reg, length)
            if val is None:
                raise Exception(f"CAL_TEMP read failed at reg={reg:#x}")
            return val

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

        raw = read_reg(sensor["reading"], 2)
        measured_temp = raw / 10 - 273.15
        temp_diff = int(round((reference_temp - measured_temp) * 10))
        checksum = (~(temp_diff + addr_low + addr_high)) & 0xFF

        write_reg(0x3E, addr_low)
        write_reg(0x3F, addr_high)
        time.sleep(0.5)
        write_reg(0x40, temp_diff & 0xFF)
        write_reg(0x60, checksum)
        write_reg(0x61, length)

        time.sleep(1)

        calibrated_raw = read_reg(sensor["reading"], 2)
        calibrated_temp = calibrated_raw / 10 - 273.15

        result.response = f"{calibrated_temp:.2f}"
        result.measurement_items = [sensor_name]
        result.measurement_values = [calibrated_temp]
        result.measurement_units = ["C"]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": sensor_name, "unit": "C", "value": calibrated_temp, "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (
            f"CAL_TEMP {sensor_name} reference={reference_temp} C, "
            f"measured={measured_temp:.2f} C, calibrated={calibrated_temp:.2f} C"
        )
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] CAL_TEMP {sensor_name} calibrated={calibrated_temp:.2f} C", "INFO")

    def _cal_fg_temp(self, step: TestStep, result: StepResult, addr: int, adapter):
        """BQ34110 (0x55) temperature calibration for IntTemp/ExtTemp."""
        parts = [p.strip() for p in (step.command or "").split(",")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception("CAL_TEMP format: 'sensor,reference_temp' (e.g. 'IntTemp,25.5')")

        sensor_name = parts[0]
        sensor = self._FG_TEMP_SENSORS.get(sensor_name.upper())
        if sensor is None:
            raise Exception(
                f"CAL_TEMP unknown sensor: '{sensor_name}'. Supported: {', '.join(sorted(self._FG_TEMP_SENSORS))}"
            )

        temp_text = parts[1]
        if re.fullmatch(r'\[(\d+)\]', temp_text):
            actual_temp, _ = expr.resolve_measurement_reference(self.state, temp_text)
        else:
            try:
                actual_temp = float(temp_text)
            except ValueError:
                raise Exception(f"CAL_TEMP invalid reference_temp: '{temp_text}'")

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"CAL_TEMP write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int) -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = adapter.read_register(addr, reg, length)
            if val is None:
                raise Exception(f"CAL_TEMP read failed at reg={reg:#x}")
            return val

        measured_list = []
        for _ in range(5):
            raw_data = read_reg(sensor["raw_count_reg"], 2)
            measured_list.append((raw_data - 2731.5) / 10.0)
            time.sleep(0.5)
        measured = sum(measured_list) / len(measured_list)

        temp_offset = round((actual_temp - measured) * 10)
        temp_offset_8b = temp_offset & 0xFF

        calibration_reg = sensor["calibration_reg"]
        cal_low = calibration_reg & 0xFF
        cal_high = (calibration_reg >> 8) & 0xFF
        checksum = (~(temp_offset_8b + cal_low + cal_high)) & 0xFF

        write_reg(0x3E, cal_low)
        write_reg(0x3F, cal_high)
        time.sleep(0.5)
        write_reg(0x40, temp_offset_8b)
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
            {"item": sensor_name, "unit": "C", "value": measured, "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (
            f"CAL_TEMP {sensor_name} actual={actual_temp} C, measured={measured:.2f} C, "
            f"offset={temp_offset / 10:.1f} C"
        )
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] CAL_TEMP {sensor_name} offset={temp_offset / 10:.1f} C", "INFO")

    def _resolve_volt_sensor(self, action: str, sensor_name: str):
        """Resolve a CAL_VOL/CAL_VOL_NOADC/GET_ADC sensor name to (cell_no, pack_sensor)."""
        sensor_name = (sensor_name or "").strip().lower()
        cell_match = re.fullmatch(r'cell_(\d+)', sensor_name)
        if cell_match:
            cell_no = int(cell_match.group(1))
            if not 1 <= cell_no <= 16:
                raise Exception(f"{action} cell number out of range: {cell_no}")
            return cell_no, None
        pack_sensor = self._VOLT_SENSORS.get(sensor_name)
        if pack_sensor is None:
            raise Exception(
                f"{action} unknown sensor: '{sensor_name}'. "
                "Supported: cell_1..cell_16, pack, tos, ld"
            )
        return None, pack_sensor

    def _apply_ccgain_calibration(self, action: str, addr: int, adapter, sensor_name: str,
                                  cell_no, pack_sensor, voltage: float, adc: int, result: StepResult,
                                  output_adc: bool = False):
        """Compute cc_gain for a cell/Pack/TOS/LD sensor, write it, and fill result.

        When `output_adc` is set the raw ADC the gain was computed from is reported
        as an additional `Adc` measurement.
        """
        if cell_no is not None:
            ccgain_addr = 0x9180 + (cell_no - 1) * 2
            # Cells 15/16 use a fixed gain in the reference implementation.
            cc_gain = 12120 if cell_no in (15, 16) else round((2**24 * voltage * 1000.0) / adc)
        else:
            ccgain_addr = pack_sensor["ccgain_addr"]
            cc_gain = round((2**16 * voltage * 100.0) / adc)

        ccg_low = cc_gain & 0xFF
        ccg_high = (cc_gain >> 8) & 0xFF
        addr_low = ccgain_addr & 0xFF
        addr_high = (ccgain_addr >> 8) & 0xFF
        checksum = (~(ccg_low + ccg_high + addr_low + addr_high)) & 0xFF
        length = 2 + 2 + 2

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"{action} write failed at reg={reg:#x}")

        # Enter Config Mode
        write_reg(0x3E, 0x90)
        write_reg(0x3F, 0x00)
        time.sleep(0.5)

        write_reg(0x3E, addr_low)
        write_reg(0x3F, addr_high)
        time.sleep(0.5)
        write_reg(0x40, ccg_low)
        write_reg(0x41, ccg_high)
        write_reg(0x60, checksum)
        write_reg(0x61, length)

        # Exit Config Mode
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
            {"item": sensor_name, "unit": "", "value": cc_gain, "lower_limit": None, "higher_limit": None}
        ]
        if output_adc:
            result.measurement_items.append("Adc")
            result.measurement_values.append(adc)
            result.measurement_units.append("")
            result.lower_limits.append(None)
            result.upper_limits.append(None)
            result.metadata["all_measurements"].append(
                {"item": "Adc", "unit": "", "value": adc, "lower_limit": None, "higher_limit": None}
            )
        result.result = "PASS"
        result.info = f"{action} {sensor_name} voltage={voltage}V, adc={adc}, cc_gain={cc_gain}"
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] {action} {sensor_name} cc_gain={cc_gain}", "INFO")

    def _run_cal_vol_noadc_step(self, step: TestStep, result: StepResult, limits=None):
        """Calibrate a cell/Pack/TOS/LD voltage on the BQ76952 (0x08) using an ADC from GET_ADC.

        Like CAL_VOLT, but it does not sample the ADC itself. Command format
        'sensor,voltage_v[,adc_step]' where sensor is 'cell_1'..'cell_16', 'pack',
        'tos', or 'ld', voltage_v is a Volts literal or a '[StepNumber]' reference, and
        adc_step is a '[StepNumber]' reference to a prior GET_ADC step; when adc_step is
        omitted the latest GET_ADC step of this run supplies the raw ADC.
        """
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("CAL_VOL_NOADC requires Device='MCP:0x..' to select the target chip")
        if addr != 0x08:
            raise Exception("CAL_VOL_NOADC is only available for Device='MCP:0x08'")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        parts = [p.strip() for p in (step.command or "").split(",")]
        if len(parts) < 2 or len(parts) > 3 or any(not p for p in parts):
            raise Exception("CAL_VOL_NOADC format: 'sensor,voltage_v,[adc_step]' (e.g. 'cell_4,3.0,[509]')")

        sensor_name = parts[0].lower()
        voltage = self._resolve_applied_voltage("CAL_VOL_NOADC", parts[1])
        cell_no, pack_sensor = self._resolve_volt_sensor("CAL_VOL_NOADC", sensor_name)
        adc = self._resolve_get_adc_average("CAL_VOL_NOADC", parts[2] if len(parts) > 2 else "")

        self._apply_ccgain_calibration("CAL_VOL_NOADC", addr, adapter, sensor_name, cell_no, pack_sensor, voltage, adc, result)

    def _run_write_otp_step(self, step: TestStep, result: StepResult, limits=None):
        """Write OTP data to the BQ chip selected by Device.

        First runs the OTP write check (subcommand 0x00A0); if the board is not
        in a valid OTP state the step fails. Otherwise it runs the OTP write
        (subcommand 0x00A1) and fails if programming did not complete.
        """
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("WRITE_OTP requires Device='MCP:0x..' to select the target chip")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"WRITE_OTP write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int) -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = adapter.read_register(addr, reg, length)
            if val is None:
                raise Exception(f"WRITE_OTP read failed at reg={reg:#x}")
            return val

        def send_subcommand(cmd: int):
            """Send a subcommand and wait for completion; return (status byte, failing address)."""
            write_reg(0x3E, cmd & 0xFF)
            write_reg(0x3F, (cmd >> 8) & 0xFF)
            start = time.time()
            while True:
                low = read_reg(0x3E, 1)
                high = read_reg(0x3F, 1)
                if low == (cmd & 0xFF) and high == ((cmd >> 8) & 0xFF):
                    break
                if (time.time() - start) * 1000 > 500:
                    raise Exception(f"WRITE_OTP subcommand 0x{cmd:04X} did not complete within timeout")
                time.sleep(0.01)

            length_with_overhead = read_reg(0x61, 1)
            data_len = length_with_overhead - 4
            if data_len < 3:
                raise Exception(f"WRITE_OTP insufficient data returned ({data_len} bytes)")
            status_byte = read_reg(0x40, 1)
            addr_lsb = read_reg(0x41, 1)
            addr_msb = read_reg(0x42, 1)
            return status_byte, (addr_msb << 8) | addr_lsb

        def decode_status(status_byte: int, fail_addr: int):
            """Decode the OTP status byte into (ok, list of failure reasons)."""
            ok = (status_byte >> 7) & 0x01
            reasons = []
            if (status_byte >> 5) & 0x01:
                reasons.append("LOCKED")
            if (status_byte >> 4) & 0x01:
                reasons.append("NO_SIG")
            if (status_byte >> 3) & 0x01:
                reasons.append(f"NO_DATA(fail_addr=0x{fail_addr:04X})")
            if (status_byte >> 2) & 0x01:
                reasons.append("HIGH_TEMP")
            if (status_byte >> 1) & 0x01:
                reasons.append("LOW_VOLTAGE")
            if status_byte & 0x01:
                reasons.append("HIGH_VOLTAGE")
            return bool(ok), reasons

        # 1. OTP write check (0x00A0)
        status_byte, fail_addr = send_subcommand(0x00A0)
        ok, reasons = decode_status(status_byte, fail_addr)
        if not ok:
            detail = f" ({', '.join(reasons)})" if reasons else ""
            raise Exception(f"WRITE_OTP pre-check failed: status=0x{status_byte:02X}{detail}")

        # 2. OTP write (0x00A1)
        status_byte, fail_addr = send_subcommand(0x00A1)
        ok, reasons = decode_status(status_byte, fail_addr)
        if not ok:
            detail = f" ({', '.join(reasons)})" if reasons else ""
            raise Exception(f"WRITE_OTP write failed: status=0x{status_byte:02X}{detail}")

        result.response = f"0x{status_byte:02X}"
        result.result = "PASS"
        result.info = "WRITE_OTP completed successfully"
        self.event_bus.emit(EventBus.LOG_MESSAGE, "[TestRunnerService] WRITE_OTP completed successfully", "INFO")

    def _resolve_serial_text(self, command: str) -> str:
        """Return the serial text from a WRITE_SERIAL command.

        A '[StepNumber]' command resolves to that step's produced value (text
        first, then numeric); otherwise the command is the literal serial text.
        """
        text = (command or "").strip()
        match = re.fullmatch(r'\[(\d+)\]', text)
        if not match:
            return text

        step_number = int(match.group(1))
        with self.state.locked():
            active_run = self.state.run.current_run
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

    # -- HEX2BYTE and the DSP serial number -----------------------------

    def _run_hex_to_byte_step(self, step: TestStep, result: StepResult, limits=None):
        """Turn a hex string into a byte payload that WRITE can send.

        A frame captured from another device is replayed byte for byte this way - the
        0x00 bytes and the absent terminator are the point. The hex lives in the
        Command column rather than in WRITE's, because a WRITE command like '12' is a
        perfectly good hex byte as well as a decimal control value.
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

        if len(text.replace(' ', '')) % 2:
            raise Exception(f"HEX2BYTE needs an even number of hex digits, got "
                            f"{len(text.replace(' ', ''))}")
        return text

    def _write_byte_payload(self, command):
        """The bytes a WRITE sends when its command is '[n]', or None for text."""
        text = (command or "").strip()
        if not re.fullmatch(r'\[\d+\]', text):
            return None
        byte_values, _meta = expr.resolve_byte_payload_reference(self.state, text)
        return bytes(byte_values)

    def _dsp_address(self, step: TestStep, action: str) -> int:
        """Return the DSP address from Device='MCP:0x..', requiring it to be 0x0B."""
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception(f"{action} requires Device='MCP:0x..' to select the DSP")
        if addr != dsp_sn.DSP_ADDRESS:
            raise Exception(f"{action} writes the DSP at 0x{dsp_sn.DSP_ADDRESS:02X}, "
                            f"not 0x{addr:02X}")
        return addr

    def _run_dsp_write_serial_step(self, step: TestStep, result: StepResult, limits=None):
        """Write the serial number into the DSP at 0x0B over the 0xB1 frame.

        The DSP replaces a stored number whether the frame asks for it or not, so the
        step is judged by the read-back and records what it replaced. The 0x1C view
        is reported but not judged: it lags behind the stored number.
        """
        addr = self._dsp_address(step, "DSP_WRITE_SERIAL")
        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        serial = self._resolve_serial_text(step.command)
        if not serial:
            raise Exception("DSP_WRITE_SERIAL requires a non-empty serial value")

        try:
            serial, replaced, ups = dsp_sn.write_serial(adapter, serial, addr)
        except dsp_sn.SerialNumberError as exc:
            raise Exception(f"DSP_WRITE_SERIAL: {exc}")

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

    def _run_dsp_read_serial_step(self, step: TestStep, result: StepResult, limits=None):
        """Read the serial number the DSP holds (0xB2 length + 0xC0.. characters)."""
        addr = self._dsp_address(step, "DSP_READ_SERIAL")
        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        try:
            serial = dsp_sn.read_serial(adapter, addr)
        except dsp_sn.SerialNumberError as exc:
            raise Exception(f"DSP_READ_SERIAL: {exc}")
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
            eval_data = step.evaluate(serial, limits)
            self._apply_evaluation(result, eval_data)
            result.info = f"DSP_READ_SERIAL read '{serial}'; {result.info}" if result.info else f"DSP_READ_SERIAL read '{serial}'"

    def _get_bps_adapter(self, device_name):
        """Resolve a step device name and return its BPS adapter, raising when missing."""
        resolved = self.device_manager.resolve_step_device_name(device_name)
        if not resolved:
            raise Exception(f"Unknown device name: {device_name}")
        adapter = self.device_manager.get_adapter(resolved)
        if not adapter:
            raise Exception(f"BPS adapter not found for {device_name}")
        return adapter

    @staticmethod
    def _parse_bps_write_command(command):
        """Parse BPS_WRITE 'cmd_code,value,data_bytes' into (cmd_code, value, data_bytes)."""
        parts = [p.strip() for p in (command or "").split(",")]
        if len(parts) != 3 or not parts[0] or not parts[1] or not parts[2]:
            raise Exception("BPS_WRITE format: 'cmd_code,value,data_bytes' (e.g. '0x0000,1,1')")
        try:
            cmd_code = int(parts[0], 0)
            value = int(parts[1], 0)
            data_bytes = int(parts[2], 0)
        except ValueError:
            raise Exception(f"Invalid BPS_WRITE command: '{command}'")
        return cmd_code, value, data_bytes

    @staticmethod
    def _parse_bps_read_command(command):
        """Parse BPS_READ 'cmd_code,data_bytes' into (cmd_code, data_bytes)."""
        parts = [p.strip() for p in (command or "").split(",")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception("BPS_READ format: 'cmd_code,data_bytes' (e.g. '0x0000,1')")
        try:
            cmd_code = int(parts[0], 0)
            data_bytes = int(parts[1], 0)
        except ValueError:
            raise Exception(f"Invalid BPS_READ command: '{command}'")
        return cmd_code, data_bytes

    @staticmethod
    def _parse_scripting_command(command: str) -> tuple[str, list[str]]:
        """Split SCRIPTING 'name,arg1,arg2...' into (script name, argument list)."""
        parts = [p.strip() for p in (command or "").split(",")]
        if not parts or not parts[0]:
            raise Exception("SCRIPTING requires a script name")
        return parts[0], parts[1:]

    @staticmethod
    def _parse_toggle_command(command: str):
        """Parse TOGGLE 'channel,ON/OFF' (channel may be 'all') into (channel, state bool)."""
        parts = [p.strip() for p in (command or "").split(",")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception(f"Invalid TOGGLE format: '{command}'. Expected 'channel,ON', 'channel,OFF', 'all,ON', or 'all,OFF'")
        channel_text = parts[0]
        if channel_text.lower() == "all":
            channel = "all"
        else:
            try:
                channel = int(channel_text)
            except ValueError:
                raise Exception(f"Invalid TOGGLE channel: '{parts[0]}'. Expected an integer channel number or 'all'")
        state_text = parts[1].upper()
        if state_text == "ON":
            return channel, True
        if state_text == "OFF":
            return channel, False
        raise Exception(f"Invalid TOGGLE state: '{parts[1]}'. Expected ON or OFF")

    def _parse_wait_command(self, command: str) -> tuple[str, float]:
        """Parse WAIT command syntax: query_cmd,timeout_sec."""
        if not command:
            raise Exception("Invalid WAIT command format. Expected 'query_cmd,timeout_sec'")

        # Split once from the right so query commands can contain commas.
        parts = command.rsplit(",", 1)
        if len(parts) != 2:
            raise Exception("Invalid WAIT command format. Expected 'query_cmd,timeout_sec'")

        query_cmd, timeout_text = parts
        query_cmd = query_cmd.strip()
        timeout_text = timeout_text.strip()

        if not query_cmd or not timeout_text:
            raise Exception("Invalid WAIT command format. query_cmd and timeout_sec must both be provided")

        try:
            timeout_sec = float(timeout_text)
        except ValueError:
            raise Exception(f"Invalid WAIT timeout value: '{timeout_text}'. Expected a number in seconds")

        if timeout_sec < 0:
            raise Exception(f"Invalid WAIT timeout value: '{timeout_text}'. Timeout must be >= 0")

        return query_cmd, timeout_sec

    def _run_wait_loop(self, result: StepResult, step: TestStep, read_response, limits: dict[str, Limit], timeout_sec: float, action_name: str):
        """Poll the instrument until PassCriteria is met or timeout occurs."""
        start_time = time.time()
        last_response = ""
        last_eval: dict | None = None
        criteria = ", ".join(c.strip() for c in step.pass_criteria if c.strip())
        self.event_bus.emit(EventBus.WAIT_STATUS, "START", action_name, criteria, "")
        try:
            while True:
                if self.state.should_abort_run():
                    raise Exception(f"{action_name} aborted by stop request")

                response = read_response()
                response = "" if response is None else str(response).strip()
                last_response = response
                result.response = response
                self.event_bus.emit(EventBus.WAIT_STATUS, "UPDATE", action_name, criteria, response)

                eval_data = step.evaluate(response, limits)
                last_eval = eval_data
                if eval_data.get('result') == 'PASS':
                    self._apply_evaluation(result, eval_data)
                    result.info = f"{action_name} matched by PassCriteria: response={response}"
                    self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] {action_name} matched: response={response}", "INFO")
                    return

                elapsed = time.time() - start_time
                if timeout_sec > 0 and elapsed >= timeout_sec:
                    if last_eval is not None:
                        self._apply_evaluation(result, last_eval)
                    result.result = "FAIL"
                    result.info = f"{action_name} timeout after {timeout_sec}s: last_response={last_response}"
                    self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] {action_name} timeout: timeout={timeout_sec}s, last_response={last_response}", "ERROR")
                    return

                time.sleep(self.WAIT_POLL_INTERVAL_SEC)
        finally:
            self.event_bus.emit(EventBus.WAIT_STATUS, "CLOSE", action_name, criteria, last_response)
