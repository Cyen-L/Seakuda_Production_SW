"""The station: wires the test program, the devices, the runner and the database.

Everything that touches hardware, the database or the test engine lives here,
behind Qt signals, so the tabs only read state and paint it. The health check runs
on its own thread, at the interval config.ini sets, and pauses while a run is in
progress - a probe would otherwise fight the running step for the same instrument.
"""
from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path

from PyQt5.QtCore import QObject, QThread, QTimer, pyqtSignal
from PyQt5.QtWidgets import QApplication, QWidget

import config
import database
import loader
import offline
import paths
import tasks
from manager import DeviceManager
from models import TestRun
from runner import TestRunner
from ui.prompts import Prompter

# How often a run left on disk by the offline queue is offered to the database again.
FLUSH_INTERVAL_SEC = 60

# How often the local employee / product-item lookup cache is refreshed from the
# database. A disconnected station keeps resolving scans from the last refresh.
CACHE_INTERVAL_SEC = 300

# Who a bench run is recorded as: there is no employee table to pick from, and the
# value has to be recognisable in the CSV as "not a real operator".
BENCH_OPERATOR = "BENCH"


class ConnectionMonitor(QThread):
    """Polls every device the program names, unless a test run is in progress."""

    results_ready = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, manager, tokens_provider, pause_check, interval, parent=None):
        """`tokens_provider` gives the device names to probe, `pause_check` says when not to."""
        super().__init__(parent)
        self._manager = manager
        self._tokens_provider = tokens_provider
        self._pause_check = pause_check
        self._interval = interval
        self._stop_event = threading.Event()

    def run(self):
        """QThread entry point: probe the devices, emit the result, sleep, repeat."""
        while not self._stop_event.is_set():
            # While a run is active the runner owns the instruments, so probing is
            # skipped entirely rather than competing with the step in progress.
            if not self._pause_check():
                try:
                    results = self._manager.check(self._tokens_provider())
                except Exception as exc:
                    self.failed.emit(str(exc))
                else:
                    if results:
                        self.results_ready.emit(results)
            self._stop_event.wait(self._interval)

    def stop(self):
        """Ask the thread to leave its loop and wait for it to finish."""
        self._stop_event.set()
        # A pass can be in the middle of its interval: give that interval plus a
        # second before giving up on the thread.
        self.wait(int(self._interval * 1000) + 1000)


class Station(QObject):
    """Owns the run lifecycle and everything it needs."""

    connection_changed = pyqtSignal(object)   # {token: {'connected': bool, 'detail': str}}
    program_ready = pyqtSignal(object)        # {'steps': [...], 'tokens': [...], ...}
    program_error = pyqtSignal(str)
    log_entry = pyqtSignal(str, str, str)     # (category, event, details)
    step_completed = pyqtSignal(object)       # StepResult
    progress = pyqtSignal(int)                # 0..100
    run_state_changed = pyqtSignal(bool)      # True while a run is active
    run_finished = pyqtSignal(object, str)    # (TestRun, status)
    run_saved = pyqtSignal(bool, str)         # (ok, message)
    start_refused = pyqtSignal(str)           # why a Start did not begin
    wait_message = pyqtSignal(str)
    employees_ready = pyqtSignal(object)      # [(id, name)]
    unit_resolved = pyqtSignal(object, str)   # (item row or None, message)

    def __init__(self, parent=None):
        """Read the station switches, build the device manager and the runner.

        Nothing is loaded or started here: the window calls start() once every signal
        has a listener, so the first log lines and program load are not lost.
        """
        super().__init__(parent)
        self.steps = []
        self.limits = {}
        self.device_tokens = []
        self.deferred_tokens = []
        self.program_name = ""
        self.program_changed = False
        self.test_type = ""
        self.expected_model = ""
        self.program = ""

        # Read once, before anything else can: with the database switched off the whole
        # station behaves differently, and the pages ask as they are built.
        try:
            config.load_variant()
            # PCBA boards are tested at the supplier's site, where the station network is
            # not reachable: the variant's test_type alone turns the database off, so a
            # copy cannot be handed out that uploads half a batch (see offline.py).
            self.offline = config.test_type() == 'PCBA'
            # The connection check is the station switch: with it off the run does not
            # wait for the devices and its result is kept in result/ instead of
            # ft_result. A station in production leaves it on - the devices are the
            # test, and a run against a missing instrument is worthless.
            self.check_connections = (True if self.offline
                                      else config.connection_check())
            # Bench debugging: the check is off, so nothing is verified against the
            # instruments. The bench has no station network either, so the whole
            # database side is skipped - operator, serial and result all stay local.
            self.bench = not self.offline and not self.check_connections
            self.start_on_scan = config.start_on_scan()
        except Exception:
            # A broken variant.ini is reported by load_program, where the operator can
            # see it; until then, behave like a released station.
            self.offline = False
            self.bench = False
            self.check_connections = True
            self.start_on_scan = True

        # Read on its own: a typo in the interval must not switch the flags above
        # back to their released defaults with it.
        self.health_check_error = ""
        try:
            self.health_check_seconds = config.health_check_seconds()
        except Exception as exc:
            self.health_check_seconds = config.HEALTH_CHECK_DEFAULT_SEC
            self.health_check_error = str(exc)

        # The steps that ask the operator go through the GUI thread; see ui/prompts.py.
        self.prompter = Prompter(window_getter=self._prompt_window, parent=self)

        self._active_run = None
        self._run_active = threading.Event()
        self._monitor = None
        self._shutdown_done = False
        self._last_flush_error = None
        self._last_cache_error = None

        # A run that cannot reach the database waits on disk; this timer keeps offering
        # it until it gets through (see offline.py).
        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(FLUSH_INTERVAL_SEC * 1000)
        self._flush_timer.timeout.connect(self.flush_queue)

        # The lookup cache (employee list + product items) is refreshed while the
        # database answers and read when it is unreachable.
        self._cache_timer = QTimer(self)
        self._cache_timer.setInterval(CACHE_INTERVAL_SEC * 1000)
        self._cache_timer.timeout.connect(self.refresh_cache)

        self.manager = DeviceManager(log_fn=self._device_log)
        self.runner = TestRunner(
            device_manager=self.manager,
            log_fn=self._runner_log,
            on_step=self.step_completed.emit,
            on_progress=self._on_progress,
            on_finished=self._on_finished,
            on_wait=self.wait_message.emit,
            prompter=self.prompter,
        )
        # The runner reports from its own thread; saving the result is a database
        # call, so it is handed to the GUI thread through this queued connection.
        self.run_finished.connect(self._save_run)

    # -- startup --------------------------------------------------------

    def start(self):
        """Load the program and start the health check."""
        if self.health_check_error:
            self.log_entry.emit(
                "Config", "health_check_seconds ignored",
                f"{self.health_check_error} - using {self.health_check_seconds:g} s")
        loaded = self.load_program()
        if not loaded:
            return
        self._monitor = ConnectionMonitor(
            self.manager,
            tokens_provider=lambda: list(self.device_tokens),
            pause_check=self.is_run_active,
            interval=self.health_check_seconds,
            parent=self,
        )
        self._monitor.results_ready.connect(self.connection_changed.emit)
        self._monitor.failed.connect(
            lambda error: self.log_entry.emit("Devices Error", error, ""))
        self._monitor.start()
        if self.offline:
            self.log_entry.emit("PCBA", "PCBA mode - no database",
                                f"each board's result is written to data/{offline.PCBA_DIR} "
                                "as one CSV and is never uploaded")
            # No database to ask and nothing to upload to: the flush timer stays off, so
            # a run cannot be offered for upload behind the operator's back. Any queue
            # left by an earlier session waits for a station that has a database again.
            return
        if self.bench:
            # The rig is being debugged on the bench: no database at all, so the
            # operator is fixed and the serial is taken on trust. Runs stay in result/.
            self.log_entry.emit("Bench", "Results stay on this PC",
                                "written to result/ and never uploaded - the connection "
                                "check is off")
            self.employees_ready.emit([(BENCH_OPERATOR, BENCH_OPERATOR)])
            return
        self.refresh_employees()
        self.refresh_cache()
        self.check_settings_ledger()
        # Anything left on disk by an earlier session goes first, then the timer keeps up.
        self.flush_queue()
        self._flush_timer.start()
        self._cache_timer.start()

    def flush_queue(self):
        """Offer whatever the offline queue holds to the database, without blocking the UI."""
        tasks.run_in_background(offline.flush, self._flushed, self._flush_failed, parent=self)

    def refresh_cache(self):
        """Refresh the local lookup cache in the background, without blocking the UI."""
        tasks.run_in_background(database.sync_cache, self._cache_synced,
                                self._cache_failed, parent=self)

    def _cache_synced(self, _outcome):
        """A successful refresh clears the remembered failure so the next one is logged again."""
        self._last_cache_error = None

    def _cache_failed(self, error):
        """Report a cache refresh that cannot reach the database once per distinct reason."""
        message = str(error)
        if message != self._last_cache_error:
            self._last_cache_error = message
            self.log_entry.emit("Database", "Offline cache not refreshed", message)

    def check_settings_ledger(self):
        """Report a settings/revision mismatch in the Log; never stop the line over it.

        A station has to run with the database down, and stopping the line over a
        paperwork gap costs more than it saves - so this only says what does not match
        (shared/release.py is the comparison). It runs on the background pool because
        an unreachable server would otherwise hold up startup by the connect timeout.
        """
        if not self.program:
            return

        def work():
            """Background half: ask the ledger, turning a failure into its message."""
            try:
                return database.check_settings_ledger(self.program, config.revision())
            except Exception as exc:
                return f"the revision ledger could not be checked: {exc}"

        tasks.run_in_background(work, self._ledger_checked, parent=self)

    def _ledger_checked(self, message):
        """Log the ledger answer when it is a complaint; None means the settings match."""
        if message:
            self.log_entry.emit("Revision", "Settings do not match the ledger", message)

    def _flushed(self, outcome):
        """Result of offline.flush(): (uploaded count, last error or None)."""
        uploaded, error = outcome
        if uploaded:
            self._last_flush_error = None
            self.log_entry.emit("Database", "Queued results uploaded", f"{uploaded} run(s)")
        if error:
            self._flush_failed(error)

    def _flush_failed(self, error):
        """Report a queue that cannot drain, once per distinct reason (it retries every minute)."""
        message = str(error)
        if message != self._last_flush_error:
            self._last_flush_error = message
            self.log_entry.emit("Database", "Queued results still waiting", message)

    def load_program(self, reload=False) -> bool:
        """Load the program's files; on a reload, say whether its wiring changed.

        Called at startup and again before every run: an operator who edits the step
        table or devices.csv on the rig expects the next Start to use it, not a
        restart. `program_changed` is set when a reload moved a token, a device rule or
        the program itself - the caller then has to let the panel settle first.
        """
        previous_tokens = list(self.device_tokens)
        previous_deferred = list(self.deferred_tokens)
        previous_program = self.program_name
        previous_declared = dict(self.manager.declared)
        previous_bindings = list(self.manager.bindings)

        try:
            test_config = config.load_test_config()
            bindings = config.load_device_bindings()
        except Exception as exc:
            # The message names the file it came from (variant.ini / config.ini).
            self.program_error.emit(str(exc))
            return False

        declared = {}
        devices_name = test_config.get('devices_csv') or ''
        if devices_name:
            try:
                declared = loader.load_devices(paths.resolve_app_path(devices_name))
            except (loader.ProgramError, OSError) as exc:
                self.program_error.emit(f"{devices_name}: {exc}")
                return False

        self.manager.bindings = bindings
        self.manager.declared = declared

        try:
            steps, limits, missing_limits = loader.load_program(
                test_config['steps_csv'], test_config['limits_csv'])
        except loader.ProgramError as exc:
            self.program_error.emit(str(exc))
            return False

        self.steps = steps
        self.limits = limits
        self.device_tokens = loader.device_tokens(steps)
        # Devices the run brings up itself - a WAIT_DEVICE step that names them, or
        # Deferred in the program's devices.csv: they cannot be up before Start, so
        # the gate does not wait for them (see loader.deferred_tokens).
        self.deferred_tokens = loader.deferred_tokens(steps, declared)
        self.program_name = test_config['steps_csv']
        self.test_type = test_config['test_type']
        self.expected_model = test_config['model']
        # The program's identity as the database records it: 'pcba-905051'. It is the
        # key the revision ledger is filed under, so it must say which program this was.
        self.program = (f"{self.test_type.lower()}-{self.expected_model}"
                        if self.test_type and self.expected_model else "")

        self.program_changed = bool(
            reload and (sorted(previous_tokens) != sorted(self.device_tokens)
                        or sorted(previous_deferred, key=str.lower)
                        != sorted(self.deferred_tokens, key=str.lower)
                        or previous_program != self.program_name
                        or declared != previous_declared
                        or bindings != previous_bindings))

        self.log_entry.emit("Program", "Reloaded" if reload else "Loaded",
                            f"{self.program_name} "
                            f"({len([s for s in steps if s.enabled])} steps)")
        if missing_limits:
            self.log_entry.emit(
                "Program", "Limits missing",
                "no value in the limits file for: " + ", ".join(missing_limits))

        if reload and not self.program_changed:
            # The same program, read again: the steps and limits are fresh, and the
            # panel has nothing to rebuild.
            return True

        unknown = [token for token in self.device_tokens
                   if not self.manager.type_of(token)]
        if unknown:
            self.log_entry.emit(
                "Program", "Device type unknown",
                f"{', '.join(unknown)} - the name does not say what kind of device it "
                "is; declare it in devices.csv or [devices]")
        for token in self.device_tokens:
            device_type, type_source, port, port_source = self.manager.describe(token)
            self.log_entry.emit(
                "Program", token,
                f"type={device_type or '?'} ({type_source}), "
                f"port={port or 'auto'} ({port_source})")

        self.program_ready.emit({
            'name': self.program_name,
            'steps': steps,
            'tokens': self.device_tokens,
            'deferred_tokens': self.deferred_tokens,
            'missing_limits': missing_limits,
        })
        return True

    def shutdown(self):
        """Stop the threads and close every instrument; safe to call more than once.

        Called from the window's closeEvent, and again from main() on the way out, so
        the second call has to be a no-op rather than a second round of closes.
        """
        if self._shutdown_done:
            return
        self._shutdown_done = True
        if self._monitor is not None:
            self._monitor.stop()
            if self._monitor.isRunning():
                # A pass blocked in an instrument read outlives its wait. The ports are
                # closed under it, and the manager refuses to open one again.
                self.log_entry.emit(
                    "Application", "Health check still running",
                    "an instrument read did not return; the devices are closed anyway")
            self._monitor = None
        self._flush_timer.stop()
        self._cache_timer.stop()
        # Answer whatever the run is asking before stopping it, or the runner thread
        # would be left blocked on a question nobody can answer any more.
        self.prompter.stop()
        self.runner.stop(wait=True)
        self.manager.shutdown()
        tasks.wait_for_tasks(self)

    def _prompt_window(self):
        """The window a step's question is modal to: the main window, when there is one."""
        parent = self.parent()
        return parent if isinstance(parent, QWidget) else QApplication.activeWindow()

    # -- logging --------------------------------------------------------

    def log_entry_for(self, message, level="INFO"):
        """Turn a '[Tag] text' line from the engine into a log entry."""
        text = str(message)
        category = "Station"
        if text.startswith('[') and ']' in text:
            category, text = text[1:].split(']', 1)
            text = text.strip()
        if level in ("ERROR", "WARNING"):
            category = f"{category} {level.title()}"
        self.log_entry.emit(category, text, "")

    def _device_log(self, message, level="INFO"):
        """DeviceManager's log hook: its '[Tag] text' lines land in the Log tab."""
        self.log_entry_for(message, level)

    def _runner_log(self, message, level="INFO"):
        """TestRunner's log hook: its '[Tag] text' lines land in the Log tab."""
        self.log_entry_for(message, level)

    # -- run lifecycle --------------------------------------------------

    def is_run_active(self) -> bool:
        """True while a test run is in progress (the health check pauses then)."""
        return self._run_active.is_set()

    def start_run(self, employee_id, product_serial, item, work_order, product_id):
        """Build the run from the loaded program and hand it to the runner."""
        if self.is_run_active():
            return False

        # Read the program's files again: an operator who edits a step table or a
        # devices.csv on the rig expects the next Start to use it, not a restart.
        # A file the station cannot read is reported by program_error.
        if not self.load_program(reload=True):
            return False
        if self.program_changed:
            # The tokens, the program or a device rule moved: let the health check
            # settle the panel again rather than starting against a stale one.
            for name in list(self.manager.adapters):
                self.manager.disconnect_device(name)
            self.start_refused.emit(
                "the program's devices changed - the panel is checking them; "
                "press Start again")
            return False

        if not self.steps:
            self.log_entry.emit("Run", "Start refused", "no test program loaded")
            return False

        test_run = TestRun(
            run_id=TestRun.generate_run_id(),
            metadata={
                'EmployeeID': employee_id,
                'ProductSerial': product_serial,
                'ProductID': product_id,
                'WorkOrder': work_order,
                'StartingTimestamp': datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                'TestStepFile': self.program_name,
                'ItemId': item['id'] if item else None,
            },
            start_time=datetime.now(),
            steps=list(self.steps),
        )

        self._active_run = test_run
        self._run_active.set()
        self.progress.emit(0)
        if not self.runner.start(test_run, self.limits):
            self._run_active.clear()
            self._active_run = None
            return False
        self.run_state_changed.emit(True)
        return True

    def stop_run(self):
        """Ask the runner to abandon the active run; a no-op when nothing is running."""
        if not self.is_run_active():
            return
        self.runner.stop()

    def _on_progress(self, completed, total):
        """Turn the runner's step count into a 0..100 percentage for the progress bar."""
        percent = 100 if total <= 0 else min(100, int(completed / total * 100))
        self.progress.emit(percent)

    def _on_finished(self, test_run):
        """Called on the runner thread once the run has ended."""
        self._run_active.clear()
        status = test_run.metadata.get("RunStatus", "UNKNOWN")
        self.run_state_changed.emit(False)
        self.run_finished.emit(test_run, status)

    def _save_run(self, test_run, status):
        """Runs on the GUI thread: queue the ft_result/ft_detail insert."""
        item_id = test_run.metadata.get('ItemId')
        employee_id = test_run.metadata.get('EmployeeID')
        if not self.test_type or self.test_type not in config.TEST_TYPES:
            self.run_saved.emit(
                False, f"variant.ini test_type must be one of "
                       f"{', '.join(config.TEST_TYPES)} - the run was not saved")
            return

        passed = status == "PASS"
        details = self._detail_rows(test_run)
        produced_time = test_run.start_time
        # Stamped with the run, not the upload: a queued run must keep the revision it was
        # made under even if the release is replaced before it reaches the database.
        revision_ver = config.revision()
        serial = test_run.metadata.get('ProductSerial') or ""

        if self.offline:
            self._save_pcba_run(serial, produced_time, details, revision_ver)
            return

        if not self.check_connections:
            # The rig is being debugged on the bench: its runs are kept in result/, one
            # file per run, so a run can be read on its own instead of in ft_result.
            self._save_local_run(serial, produced_time, details)
            return

        # An operator run keeps a local archive copy in result/ whether or not the
        # database takes it; the upload below is still the only way into ft_result.
        archive_error = None
        try:
            archive_path = offline.local_run(serial, produced_time, details)
            self.log_entry.emit("Run", "Result written", archive_path)
        except Exception as exc:
            archive_error = str(exc)
            self.log_entry.emit("Run Error", "Result archive failed", archive_error)

        if item_id is None:
            reason = "no unit resolved"
            if archive_error:
                reason += f" (result archive failed: {archive_error})"
            self._note_unuploaded_run(serial, produced_time, employee_id, None, passed,
                                      reason)
            self.run_saved.emit(False, "no unit resolved - the run was not saved")
            return

        def work():
            """Background half: insert the ft_result/ft_detail pair; returns the new id."""
            return database.save_run(employee_id, item_id, self.test_type,
                                     produced_time, passed, details)

        def failed(error):
            """The insert was refused: queue the run on disk instead of losing it."""
            reason = str(error)
            if archive_error:
                reason += f" (result archive failed: {archive_error})"
            self._queue_unwritten_run(error, reason, employee_id, item_id, produced_time,
                                      passed, details, revision_ver, serial)

        tasks.run_in_background(work, self._saved, failed, parent=self)

    def _save_pcba_run(self, serial, produced_time, details, revision_ver):
        """PCBA is tested off-site: the run is a CSV that goes back with the boards."""
        try:
            path = offline.pcba_run(self.expected_model, serial, produced_time, details,
                                    revision_ver)
        except Exception as exc:
            self.run_saved.emit(False, f"the PCBA result could not be written: {exc}")
            return
        self.log_entry.emit("PCBA", "Result written", path)
        self.run_saved.emit(True, f"PCBA result written to {Path(path).name}")

    def _save_local_run(self, serial, produced_time, details):
        """A run that is not going to the database keeps one CSV of its own in result/."""
        try:
            path = offline.local_run(serial, produced_time, details)
        except Exception as exc:
            self.run_saved.emit(False, f"the result could not be written: {exc}")
            return
        self.log_entry.emit("Bench" if self.bench else "Run", "Result written", path)
        self.run_saved.emit(True, f"result written to {Path(path).name}")

    @staticmethod
    def _detail_rows(test_run):
        """One ft_detail row per step, in the tester's own column layout."""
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

    def _saved(self, ft_result_id):
        """database.save_run() succeeded: the new ft_result id is reported to the page."""
        self.run_saved.emit(True, f"saved as ft_result #{ft_result_id}")

    def _queue_unwritten_run(self, error, reason, employee_id, item_id, produced_time,
                             passed, details, revision_ver, serial):
        """The database would not take the run: keep it on disk instead of losing it.

        Reported as saved, because it is - the operator's result is no longer only in the
        tester's own log, and the flush timer uploads it once the database answers again.
        Only a failed queue write is a real loss, and that is reported as one.
        """
        queue_error = None
        try:
            offline.queue_run(employee_id, item_id, self.test_type, produced_time, passed,
                              details, revision_ver)
        except Exception as exc:
            queue_error = str(exc)

        if queue_error:
            reason += f" (local queue failed: {queue_error})"
        self._note_unuploaded_run(serial, produced_time, employee_id, item_id, passed,
                                  reason)

        if queue_error:
            self.run_saved.emit(False, f"{error} - and queueing it locally failed too: "
                                       f"{queue_error}")
            return
        self.run_saved.emit(True, "database unavailable - queued locally, it will upload "
                                  "by itself once the database answers")
        self.log_entry.emit("Database", "Run queued locally", str(error))

    def _note_unuploaded_run(self, serial, produced_time, employee_id, item_id, passed,
                             reason):
        """Record a run the database did not take in result/not_uploaded.txt."""
        try:
            path = offline.note_unuploaded_run(
                serial, produced_time, employee_id, item_id, self.test_type, passed,
                reason)
        except Exception as exc:
            self.log_entry.emit("Run Error", "Unuploaded note failed", str(exc))
            return
        self.log_entry.emit("Run", "Unuploaded result noted", path)

    # -- database queries -----------------------------------------------

    def refresh_employees(self):
        """Load the operator list in the background and hand it to the Run page."""
        tasks.run_in_background(database.fetch_employees, self.employees_ready.emit,
                                self._employees_failed, parent=self)

    def _employees_failed(self, error):
        """The employee list could not be read at startup.

        Report it in the Log only: unit_resolved is for a scan, and an empty
        employee list already leaves Start disabled until someone loads the list.
        """
        self.log_entry.emit("Database Error", str(error), "")

    def resolve_unit(self, serial):
        """Look the scanned serial up and report the unit, or why it cannot run."""
        if self.offline or self.bench:
            self._unit_from_serial(serial)
            return

        def work():
            """Background half: look the scanned serial up (falls back to the cache)."""
            item = database.fetch_item(serial)
            return item

        tasks.run_in_background(work, self._unit_ok, self._query_failed, parent=self)

    def _unit_from_serial(self, serial):
        """There is no item table to look the serial up in: the scanned serial is the unit.

        A PCBA run happens at the supplier's site, and a bench run has no database at
        all. The program's model is carried in as the unit's, and nothing is compared:
        a mismatch test against a unit that was never looked up would only be theatre.
        """
        model = self.expected_model
        self.log_entry.emit("PCBA" if self.offline else "Bench", "Unit taken on trust",
                            f"{serial} - not looked up" +
                            (f" (program expects {model})" if model else ""))
        self.unit_resolved.emit(
            {'id': None, 'serial': serial, 'model_id': model, 'model_name': model,
             'work_order_id': ''}, "")

    def _unit_ok(self, item):
        """database.fetch_item() answered: check the unit belongs to this program and report it."""
        if item is None:
            self.unit_resolved.emit(None, "serial not found in the database")
            return
        item_id, serial, model_id, model_name, work_order_id = item
        if self.expected_model and model_id != self.expected_model:
            self.unit_resolved.emit(
                None, f"unit model {model_id} does not belong to this program "
                      f"(expected {self.expected_model})")
            return
        self.unit_resolved.emit(
            {'id': item_id, 'serial': serial, 'model_id': model_id,
             'model_name': model_name, 'work_order_id': work_order_id},
            "")

    def _query_failed(self, error):
        """The serial lookup failed (database down and no cache entry): say so in the Log."""
        message = str(error)
        self.log_entry.emit("Database Error", message, "")
        self.unit_resolved.emit(None, message)
