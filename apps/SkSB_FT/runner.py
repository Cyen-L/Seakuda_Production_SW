"""Executes a test program step by step.

Ported from BTS (apps/BTS/app/services/test_runner.py) and trimmed to the
actions this station's programs use. The step handlers are otherwise the ones
BTS runs, so a program that works in the tester behaves the same here.

The runner is plain Python and reports through callbacks; it never touches a
widget, so station.py can marshal those callbacks onto the GUI thread.
"""
from __future__ import annotations

import re
import struct
import threading
import time
from datetime import datetime

import expressions as expr
from models import StepResult, TestRun, TestStep


class TestRunner:
    WAIT_POLL_INTERVAL_SEC = 1.0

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
        "CHECK_CONNECTION": "_run_check_connection_step",
    }

    def __init__(self, device_manager, log_fn, on_step, on_progress, on_finished,
                 on_wait=None):
        self.device_manager = device_manager
        self._log = log_fn
        self._on_step = on_step
        self._on_progress = on_progress
        self._on_finished = on_finished
        self._on_wait = on_wait or (lambda _message: None)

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

    # -- MCP slave preload ----------------------------------------------

    def _prepare_mcp_slaves(self, test_run: TestRun):
        addresses = []
        for step in test_run.steps:
            if not step.enabled:
                continue
            if step.action.upper() not in ("MCP_READ", "MCP_WRITE", "WRITE_SERIAL",
                                           "READ_SERIAL", "CHECK_CONNECTION"):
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
            self._apply_evaluation(result, step.evaluate(result.response, limits))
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
        self._apply_evaluation(result, step.evaluate(result.response, limits))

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
            adapter.write(cmd)
            result.result = "PASS"
            result.info = f"Command sent: {cmd}"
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
        self._apply_evaluation(result, step.evaluate(response, limits))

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
        self._apply_evaluation(result, step.evaluate(result.response, limits))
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
            eval_data = step.evaluate(value, limits)
            result.result = eval_data["result"]
            result.info = eval_data["info"]
        else:
            result.result = "PASS"
            result.info = f"{field_label} = {value}"

    def _get_info_value(self, field_name):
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
        raise Exception(
            f"Unknown GET_INFO field: '{field_name}'. Supported: ProductID, WorkOrder, "
            "EmployeeID, ProductSerial, StartingTimestamp, TestStepFile")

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

                eval_data = step.evaluate(response, limits)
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
