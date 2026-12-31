"""Engineer-mode backend for the FT engineer package.

Runs the station's own loader, DeviceManager, TestRunner and offline result
writer, so the bench executes the same step tables the line runs. No database.

The PyQt5 engineer panels talk only to this object; its signals are delivered on
the GUI thread.
"""
from __future__ import annotations

import csv
import threading
from datetime import datetime
from pathlib import Path

from PyQt5.QtCore import QObject, pyqtSignal

import bps
import config
import loader
import manager
import offline
import paths
import tasks
from models import TestRun
from runner import TestRunner
from ui.prompts import Prompter
from engineer import step_selection

HISTORY_FILE = 'history.csv'
HISTORY_FIELDS = ('ProductID', 'ProductSerial', 'WorkOrder', 'EmployeeID',
                  'StartingTimestamp', 'Result', 'File')
LOG_FILE = 'engineer.log'


def _detail_rows(test_run):
    """One step-log row per step, in the tester's own column layout."""
    rows = []
    for step_result in test_run.results:
        try:
            tested_at = datetime.strptime(step_result.timestamp, "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            tested_at = datetime.now()
        rows.append({
            'step': step_result.step_number,
            'tested_at': tested_at,
            'device': step_result.device,
            'action': step_result.action,
            'command': step_result.command,
            'result': step_result.result,
            'measurement_items': ';'.join(str(v) for v in step_result.measurement_items),
            'measurement_values': ';'.join(str(v) for v in step_result.measurement_values),
            'measurement_units': ';'.join(str(v) for v in step_result.measurement_units),
            'lower_limits': ';'.join('' if v is None else str(v)
                                      for v in step_result.lower_limits),
            'upper_limits': ';'.join('' if v is None else str(v)
                                      for v in step_result.upper_limits),
            'response': step_result.response or '',
            'info': step_result.info,
            'test_item': step_result.test_item,
            'test_description': step_result.test_description,
        })
    return rows


def _summary_result(test_run):
    """The summary Result column BTS writes: FAIL names the failing step."""
    status = test_run.metadata.get("RunStatus",
                                   "PASS" if test_run.overall_result else "FAIL")
    if str(status).upper() != "FAIL":
        return status
    failed = next((sr for sr in test_run.results if str(sr.result).upper() == "FAIL"),
                  None)
    if failed is None:
        return status
    reason = (failed.info or "").strip()
    if not reason:
        return f"FAIL ({failed.step_number})"
    return f"FAIL ({failed.step_number}, {reason})"


class EngineerService(QObject):
    """One bench session: programs, devices, run, history and log."""

    log_message = pyqtSignal(str, str)
    popup_message = pyqtSignal(str, str)
    ports_changed = pyqtSignal()
    devices_changed = pyqtSignal()
    config_loaded = pyqtSignal(str)
    run_started = pyqtSignal(object)
    run_state_changed = pyqtSignal(bool)
    step_completed = pyqtSignal(object)
    progress_changed = pyqtSignal(int)
    run_finished = pyqtSignal(object)
    history_changed = pyqtSignal()

    def __init__(self, window_getter=None, parent=None):
        """Set up the device manager and prompter, then list the programs found.

        `window_getter` is handed to the prompter so its dialogs have a parent.
        """
        super().__init__(parent)
        self.root_dir = paths.app_dir()
        # _lock guards the program/run state shared with the runner thread; it is
        # re-entrant because the properties below are called from inside the lock.
        self._lock = threading.RLock()
        # _log_lock only serialises appends to engineer.log.
        self._log_lock = threading.Lock()
        self._programs = {}
        self._current_name = None
        self._current_info = None
        self._steps = []
        self._limits = {}
        self._declared = {}
        self.device_tokens = []
        self.deferred_tokens = []
        self._device_meta = {}
        self._active_run = None
        self._run_active = False
        self._progress = 0
        self._ports_busy = False
        self._auto_connect_busy = False
        self._shutdown_done = False

        try:
            bindings = config.load_device_bindings()
        except Exception as exc:
            bindings = []
            self.popup_message.emit("ERROR", f"config.ini [devices]: {exc}")
        self.manager = manager.DeviceManager(log_fn=self._device_log,
                                             bindings=bindings)
        self.prompter = Prompter(window_getter=window_getter, parent=self)
        self.refresh_programs()

    # -- logging --------------------------------------------------------

    def log(self, message, level="INFO", popup=False):
        """Show the line in the Log page, append it to engineer.log, maybe pop it up.

        A failed write to the log file is ignored on purpose: logging must never be
        what stops a station from running.
        """
        line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [{level}] {message}"
        self.log_message.emit(line, level)
        try:
            folder = paths.result_dir()
            folder.mkdir(parents=True, exist_ok=True)
            with self._log_lock:
                with open(folder / LOG_FILE, "a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
        except Exception:
            pass
        if popup:
            self.popup_message.emit(level, message)

    def _device_log(self, message, level="INFO"):
        """Log callback the DeviceManager reports through."""
        self.log(message, level)

    def _runner_log(self, message, level="INFO"):
        """Log callback the TestRunner reports through."""
        self.log(message, level)

    # -- programs -------------------------------------------------------

    def refresh_programs(self):
        """Re-scan test_step/ and return the sorted program names."""
        programs = {}
        base = self.root_dir / config.TEST_STEPS_FOLDER
        if base.is_dir():
            type_dirs = sorted((p for p in base.iterdir() if p.is_dir()),
                               key=lambda p: p.name.lower())
            for type_dir in type_dirs:
                try:
                    canonical = config._canonical_test_type(type_dir.name)
                except ValueError:
                    canonical = type_dir.name
                for entry in sorted(type_dir.iterdir(),
                                    key=lambda p: p.name.lower()):
                    steps_csv = None
                    if entry.is_dir():
                        named = entry / config.PROGRAM_FILE_NAME
                        if named.is_file():
                            steps_csv = named
                        else:
                            tables = sorted(p for p in entry.glob('*.csv')
                                            if p.is_file())
                            if len(tables) == 1:
                                steps_csv = tables[0]
                            elif len(tables) > 1:
                                self.log(f"[ConfigService] Skipped {entry}: "
                                         f"{len(tables)} step tables in one folder",
                                         "WARNING")
                        model = entry.name
                    elif entry.is_file() and entry.suffix.lower() == '.csv':
                        if entry.stem.lower() in ('limits', config.DEVICES_FILE_NAME[:-4]):
                            continue
                        steps_csv = entry
                        model = entry.stem
                    else:
                        continue
                    if steps_csv is None:
                        continue
                    name = f"{type_dir.name}/{model}"
                    programs[name] = {
                        'name': name,
                        'test_type': canonical,
                        'model': model,
                        'steps_csv': steps_csv,
                        'limits_csv': config._find_limits(steps_csv),
                        'devices_csv': config._find_devices(steps_csv, model),
                    }
        with self._lock:
            self._programs = programs
        return self.list_programs()

    def list_programs(self):
        """The names found by the last refresh_programs, sorted case-insensitively."""
        with self._lock:
            return sorted(self._programs, key=lambda name: name.lower())

    def preview_program(self, name):
        """Load a program's step table and limits without making it the current one."""
        info = self._programs.get(name)
        if info is None:
            raise ValueError(f"program '{name}' is not in this package")
        steps, limits, missing = loader.load_program(
            info['steps_csv'], info['limits_csv'] if info['limits_csv'] else '')
        return {'steps': steps, 'limits': limits, 'missing_limits': missing}

    def load_program(self, name):
        """Make `name` the current program: steps, limits, devices and deferred tokens.

        The device bindings from config.ini are re-read here so a station can be
        restarted after editing them without reloading the window.
        """
        preview = self.preview_program(name)
        steps = preview['steps']
        limits = preview['limits']
        missing = preview['missing_limits']
        info = self._programs[name]
        declared = (loader.load_devices(info['devices_csv'])
                    if info.get('devices_csv') else {})
        try:
            bindings = config.load_device_bindings()
        except Exception as exc:
            bindings = []
            self.log(f"[ConfigService] config.ini [devices] ignored: {exc}", "WARNING")
        with self._lock:
            self._current_name = name
            self._current_info = info
            self._steps = list(steps)
            self._limits = dict(limits)
            self._declared = dict(declared)
            self.device_tokens = loader.device_tokens(steps)
            self.deferred_tokens = loader.deferred_tokens(steps, declared)
            self.manager.declared = dict(declared)
            self.manager.bindings = list(bindings)
        self.log(f"[ConfigService] Load completed: file={name}, steps={len(steps)}, "
                 f"limits={len(limits)}", "INFO")
        if missing:
            self.log(f"[ConfigService] Missing limits: {', '.join(missing)}", "WARNING")
        self.config_loaded.emit(name)
        return True

    @property
    def current_program(self):
        """The name of the loaded program, or None when none is loaded."""
        with self._lock:
            return self._current_name

    @property
    def current_program_info(self):
        """A copy of the loaded program's name/paths record, or None."""
        with self._lock:
            return dict(self._current_info) if self._current_info else None

    def steps_snapshot(self):
        """A copy of the loaded steps, safe to iterate outside the lock."""
        with self._lock:
            return list(self._steps)

    def limits_snapshot(self):
        """A copy of the loaded limits, safe to iterate outside the lock."""
        with self._lock:
            return dict(self._limits)

    # -- devices --------------------------------------------------------

    def available_ports(self):
        """The last port scan: port name -> identification info."""
        return dict(self.manager.available_ports)

    def connected_devices(self):
        """Every connected device with its port, parameters and USB info.

        The details come from what was recorded at connect time when there is any;
        otherwise they are read back off the adapter so a device connected another
        way still shows something useful. The MCP board is included when enabled.
        """
        result = {}
        with self._lock:
            meta = {name: dict(value) for name, value in self._device_meta.items()}
        for name, adapter in self.manager.adapters.items():
            saved = meta.get(name, {})
            port = saved.get('port')
            if port is None:
                port = getattr(adapter, 'port', None) or getattr(adapter, 'channel', None)
            params = dict(saved.get('params') or {})
            if not params:
                baud = getattr(adapter, 'baud', None) or getattr(adapter, '_baudrate', None)
                if baud is not None:
                    params['baudrate'] = baud
                timeout = getattr(adapter, 'timeout', None)
                if timeout is None:
                    timeout = getattr(adapter, '_read_timeout', None)
                if timeout is not None:
                    params['timeout'] = timeout
                channels = getattr(adapter, '_channels', None)
                if channels is not None:
                    params['channels'] = channels
                channel = getattr(adapter, 'channel', None)
                if channel is not None:
                    params['channel'] = channel
                address = getattr(adapter, 'address', None)
                if address is not None:
                    params['address'] = address
                bitrate = getattr(adapter, 'bitrate', None)
                if bitrate is not None:
                    params['bitrate'] = bitrate
            info = dict(saved.get('info') or {})
            result[name] = {'port': port, 'params': params, 'info': info,
                            'type': self.manager.types.get(name, '')}
        if self.manager.mcp.is_enabled():
            saved = meta.get('MCP', {})
            result['MCP'] = {'port': None, 'params': dict(saved.get('params') or {}),
                             'info': dict(saved.get('info') or {}), 'type': 'MCP'}
        return result

    def get_adapter(self, name):
        """The live connection object for one device (manual control pages)."""
        return self.manager.get_adapter(name)

    def refresh_ports_async(self):
        """Scan the ports off the GUI thread; the busy flag drops a double click."""
        if self._ports_busy:
            return
        self._ports_busy = True
        tasks.run_in_background(self.manager.refresh_ports, self._ports_refreshed,
                                self._ports_failed, parent=self)

    def _ports_refreshed(self, _ports):
        """Background scan finished: clear the busy flag and tell the Connection page."""
        self._ports_busy = False
        self.ports_changed.emit()

    def _ports_failed(self, error):
        """Background scan raised: clear the busy flag and log the error."""
        self._ports_busy = False
        self.log(f"[ConnectionPanel] Refresh ports failed: error={error}", "ERROR")

    def next_device_name(self, device_type, params=None):
        """The next free name for a device type: PSU1, PSU2, RLB8-1, ...

        MCP is a single on-board chip, so it never carries a number. RLB names carry
        the channel count because the relay box with 8 channels has its own series.
        """
        if device_type == "MCP":
            return "MCP"
        params = params or {}
        connected = self.connected_devices()
        if device_type == "RLB":
            channels = int(params.get("channels", 8))
            prefix = f"RLB{channels}"
            numbers = [int(name[len(prefix) + 1:]) for name in connected
                       if name.lower().startswith(prefix.lower() + "-")
                       and name[len(prefix) + 1:].isdigit()]
            return f"{prefix}-{max(numbers) + 1 if numbers else 1}"
        prefix = device_type.upper()
        numbers = []
        for name in connected:
            upper = name.upper()
            if upper.startswith(prefix):
                digits = ''.join(ch for ch in name if ch.isdigit())
                if digits:
                    numbers.append(int(digits))
        return f"{prefix}{max(numbers) + 1 if numbers else 1}"

    def connect_device(self, device_name, device_type, port, params):
        """Connect one device and remember how it was reached; emits devices_changed.

        The metadata is kept as soon as the connect succeeds; a failed attempt
        removes the entry again so the device table never shows a dead device.
        """
        device_type = (device_type or '').upper()
        params = dict(params or {})
        self._device_meta[device_name] = {
            'port': port, 'params': params,
            'info': {'port': port} if port else {},
        }
        ok = False
        if device_type == "MCP":
            speed = int(params.get('i2c_speed', 100000))
            self.manager.mcp.enable(i2c_speed=speed)
            ok = bool(self.manager.mcp.connect(force=True))
            if not ok:
                self.log(f"[ConnectionPanel] Connect failed: device={device_name}, "
                         f"reason=MCP2221 not found", "ERROR", popup=True)
        else:
            mapped = dict(params)
            if 'slaveaddress' in mapped:
                mapped['slave'] = mapped.pop('slaveaddress')
            mapped.pop('close_port_after_each_call', None)
            if device_type == "BPS":
                channel = mapped.get('channel') or port or 'PCAN_USBBUS1'
                port = channel
            try:
                ok = self.manager.connect_device(device_name, device_type, port, mapped)
            except Exception as exc:
                self.log(f"[ConnectionPanel] Connect failed: device={device_name}, "
                         f"error={exc}", "ERROR", popup=True)
                ok = False
            if not ok:
                self._device_meta.pop(device_name, None)
        if not ok:
            self._device_meta.pop(device_name, None)
        else:
            self.log(f"[ConnectionPanel] Connected: device={device_name}, "
                     f"type={device_type}, port={port}", "INFO")
        self.devices_changed.emit()
        return ok

    def disconnect_device(self, device_name):
        """Drop one device whether or not the manager's close raises, then repaint."""
        try:
            self.manager.disconnect_device(device_name)
        except Exception as exc:
            self.log(f"[ConnectionPanel] Disconnect failed: device={device_name}, "
                     f"error={exc}", "ERROR")
        self._device_meta.pop(device_name, None)
        self.devices_changed.emit()

    def auto_connect_async(self):
        """Connect every device the loaded program names, off the GUI thread."""
        if self._auto_connect_busy:
            return
        self._auto_connect_busy = True
        tokens = list(self.device_tokens) if self.current_program else []
        tasks.run_in_background(lambda: self._auto_connect_work(tokens),
                                self._auto_connected, self._auto_connect_failed,
                                parent=self)

    def _auto_connect_work(self, tokens):
        """The worker behind auto_connect_async; returns the names it connected.

        With a program loaded only its own device tokens are brought up, through the
        manager's check(); with no program every identifiable port is connected,
        followed by the MCP board and any BPS channels that answer a probe.
        """
        self.manager.refresh_ports()
        if tokens:
            results = self.manager.check(tokens)
            connected = [token for token, (ok, _detail) in results.items() if ok]
            return connected
        connected = []
        for port in sorted(self.manager.available_ports):
            info = self.manager.available_ports[port]
            device_type = self.manager._type_for_port(info)
            if not device_type:
                continue
            params = dict(manager.DEFAULT_PARAMS.get(device_type, {}))
            if device_type == "RLB" and str(info.get('model', '')).startswith('USBRelay8'):
                params['channels'] = 8
            name = self.next_device_name(device_type, params)
            if self.connect_device(name, device_type, port, params):
                connected.append(name)
        try:
            if not self.manager.mcp.is_enabled():
                self.manager.mcp.enable()
            if self.manager.mcp.connect(force=False):
                connected.append('MCP')
        except Exception:
            pass
        try:
            for channel in bps.list_channels():
                model = bps.probe_model(channel)
                if model is None:
                    continue
                params = dict(manager.DEFAULT_PARAMS.get('BPS', {}))
                params['channel'] = channel
                name = self.next_device_name('BPS', params)
                if self.connect_device(name, 'BPS', channel, params):
                    connected.append(name)
        except Exception:
            pass
        return connected

    def _auto_connected(self, connected):
        """Auto connect finished: log what came up and repaint both tables."""
        self._auto_connect_busy = False
        summary = ", ".join(str(name) for name in connected)
        self.log(f"[ConnectionPanel] Auto connect completed: "
                 f"count={len(connected)}, devices=[{summary}]", "INFO")
        self.ports_changed.emit()
        self.devices_changed.emit()

    def _auto_connect_failed(self, error):
        """Auto connect raised: clear the busy flag so the button works again."""
        self._auto_connect_busy = False
        self.log(f"[ConnectionPanel] Auto connect failed: error={error}", "ERROR")
        self.devices_changed.emit()

    # -- MCP helpers (Status and Manual pages) --------------------------

    def is_mcp_connected(self):
        """True when the MCP2221 board is connected, so I2C can be used."""
        return bool(self.manager.mcp.is_connected())

    def read_mcp(self, unit, register, length=1, reg_bytes=1, byte_order='little'):
        """Read an I2C register through the MCP board; None when unavailable.

        The value is masked to `length` bytes because some bridges return the full
        register width regardless of what was asked for.
        """
        adapter = self.manager.get_adapter("MCP")
        if adapter is None:
            return None
        value = adapter.read_register(unit, register, length=length,
                                      reg_bytes=reg_bytes, byte_order=byte_order)
        if value is None:
            return None
        return value & ((1 << (8 * length)) - 1)

    def write_mcp(self, unit, register, data, reg_bytes=1, byte_order='little'):
        """Write an I2C register through the MCP board; False when unavailable."""
        adapter = self.manager.get_adapter("MCP")
        if adapter is None:
            return False
        return bool(adapter.write_register(unit, register, data,
                                           reg_bytes=reg_bytes,
                                           byte_order=byte_order))

    # -- run ------------------------------------------------------------

    def is_run_active(self):
        """True while a test run is in progress (the Status page stops polling then)."""
        with self._lock:
            return self._run_active

    def start_run(self, metadata, selection=None, debug=False, debug_start_step=1):
        """Start a run of the loaded program, optionally a selective or debug run.

        `selection` is a printer-style expression such as "4-8,11-12"; `debug` pauses
        after every step from `debug_start_step` on. Returns False, with the reason
        logged, when there is nothing valid to run.
        """
        with self._lock:
            if self._run_active:
                return False
            name = self._current_name
            steps = list(self._steps)
            limits = dict(self._limits)
            steps_csv = (self._current_info or {}).get('steps_csv')
        if not name:
            self.log("[RunPanel] Start blocked: reason=no_config", "WARNING", popup=True)
            return False
        if selection is not None:
            try:
                steps = step_selection.select_steps(steps, selection)
            except ValueError as exc:
                self.log(f"[RunPanel] Selective run blocked: reason=bad_selection, "
                         f"error={exc}", "WARNING", popup=True)
                return False
            if not steps:
                self.log(f"[RunPanel] Selective run blocked: "
                         f"reason=no_matching_steps, selection={selection}",
                         "WARNING", popup=True)
                return False
        if not steps:
            self.log("[RunPanel] Start blocked: reason=no_steps", "WARNING", popup=True)
            return False

        data = dict(metadata or {})
        # VISUAL_CHECK and WAIT_UPS find their pictures beside the step table; the
        # run has to carry that table's path or the step cannot look them up.
        if steps_csv and not data.get("TestStepFile"):
            data["TestStepFile"] = str(steps_csv)
        test_run = TestRun(
            run_id=TestRun.generate_run_id(),
            metadata=data,
            start_time=datetime.now(),
            steps=steps,
            results=[],
        )
        start_step = max(1, int(debug_start_step or 1))
        with self._lock:
            self._active_run = test_run
            self._run_active = True
            self._progress = 0
        self.runner = TestRunner(
            device_manager=self.manager,
            log_fn=self._runner_log,
            on_step=self._on_step_thread,
            on_progress=self._on_progress_thread,
            on_finished=self._on_finished_thread,
            prompter=self.prompter,
            pause_each_step=bool(debug),
            pause_from_step=start_step,
        )
        started = self.runner.start(test_run, limits)
        if not started:
            with self._lock:
                self._run_active = False
                self._active_run = None
            return False
        self.run_started.emit(test_run)
        self.run_state_changed.emit(True)
        return True

    def stop_run(self):
        """Ask the running runner to stop; safe to call when nothing is running."""
        runner = getattr(self, 'runner', None)
        if runner is not None:
            runner.stop()

    def _on_step_thread(self, step_result):
        """Runner callback (runner thread): relay the step to the GUI via the signal."""
        self.step_completed.emit(step_result)

    def _on_progress_thread(self, completed, total):
        """Runner callback (runner thread): turn step counts into a clamped percentage."""
        percent = 100 if total <= 0 else min(100, int(completed * 100 / total))
        with self._lock:
            self._progress = percent
        self.progress_changed.emit(percent)

    def _on_finished_thread(self, test_run):
        """Runner callback (runner thread): save the run, then clear the active state.

        The run is always marked finished and announced, even when saving it fails:
        the operator must not be left with buttons that never come back.
        """
        try:
            path = self._save_run(test_run)
            if path:
                self.log(f"[HistoryService] History saved: details={path}, "
                         f"steps={len(test_run.results)}", "INFO")
        except Exception as exc:
            self.log(f"[HistoryService] Save failed: error={exc}", "ERROR")
        with self._lock:
            self._run_active = False
            self._active_run = None
        self.run_finished.emit(test_run)
        self.run_state_changed.emit(False)
        self.history_changed.emit()

    def _save_run(self, test_run):
        """Write the run's CSV through the offline writer and add its history row."""
        metadata = test_run.metadata
        serial = str(metadata.get('ProductSerial') or '').strip()
        produced_time = metadata.get('StartingTimestamp') or test_run.start_time
        details = _detail_rows(test_run)
        path = offline.local_run(serial, produced_time, details)
        self._append_history(test_run, Path(path).name)
        return path

    def _append_history(self, test_run, file_name):
        """Append one row to history.csv, writing the header only on a new file."""
        folder = paths.result_dir()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / HISTORY_FILE
        metadata = test_run.metadata
        row = [
            metadata.get("ProductID", ""),
            metadata.get("ProductSerial", ""),
            metadata.get("WorkOrder", ""),
            metadata.get("EmployeeID", ""),
            metadata.get("StartingTimestamp", ""),
            _summary_result(test_run),
            file_name,
        ]
        new_file = not path.exists()
        with open(path, "a", newline="", encoding="utf-8", errors="replace") as handle:
            writer = csv.writer(handle)
            if new_file:
                writer.writerow(HISTORY_FIELDS)
            writer.writerow(row)

    def load_history(self):
        """The rows of history.csv as dicts; an absent or unreadable file is empty."""
        path = paths.result_dir() / HISTORY_FILE
        if not path.is_file():
            return []
        try:
            with open(path, "r", newline="", encoding="utf-8", errors="replace") as handle:
                return list(csv.DictReader(handle))
        except (OSError, csv.Error):
            return []

    # -- shutdown -------------------------------------------------------

    def shutdown(self):
        """Close down once: prompter, runner, background tasks, then the devices.

        Each step is guarded on its own so one failure does not leave the rest
        running; a second call (closeEvent after an explicit shutdown) does nothing.
        """
        if self._shutdown_done:
            return
        self._shutdown_done = True
        try:
            self.prompter.stop()
        except Exception:
            pass
        try:
            runner = getattr(self, 'runner', None)
            if runner is not None:
                runner.stop(wait=True, timeout=3.0)
        except Exception:
            pass
        try:
            tasks.wait_for_tasks(self, timeout=3000)
        except Exception:
            pass
        try:
            self.manager.shutdown()
        except Exception:
            pass
