"""The HiPot operator screen: scan the product, run the station's steps, see the verdict.

An employee and a product serial, then Start. Entering a serial and pressing Start
runs the station program named in config.ini - the MANU step it programmes the
tester with - over the serial link, and writes hp_result + hp_detail when the pass
ends. The tester is found, and kept an eye on, by a poll (see check_instrument):
there is no port setting and no button, and Start stays off until the tester
answers. The station is offline-first (see offline_store): with the database
unreachable it checks the scanned product against a cached list and queues the pass
locally, uploading it when the database returns.
"""
import datetime

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                             QLabel, QLineEdit, QComboBox, QPushButton, QGroupBox,
                             QTableWidget, QTableWidgetItem, QHeaderView,
                             QMessageBox, QAbstractItemView)

import config
import serials
import tasks
import tester
from hipot import GB
from serials import SerialProblem, SerialRules
from tester import TestThread

COLUMNS = ["Test", "MANU step", "Measured", "Result"]

# Start and Stop are pressed with gloves on, so they share one deliberately large
# style and a width worth aiming at (they are stacked, so that width is the column's).
BUTTON_STYLE = "font-size: 16pt; padding: 16px;"
BUTTON_WIDTH = 190

_RESULT_STYLE = {
    None: "font-size: 20pt; font-weight: bold; color: #555555;",
    True: "font-size: 20pt; font-weight: bold; color: #107c10;",
    False: "font-size: 20pt; font-weight: bold; color: #c50f1f;",
}


def _format_measured(kind, value):
    """The measured value with its own unit, or an em dash when there is none.

    Only the ground bond measures a resistance; both withstands measure leakage
    current, so anything that is not GB is shown in mA.
    """
    if value is None:
        return "—"
    return f"{value:.2f} mΩ" if kind == GB else f"{value:.4f} mA"


class RunTab(QWidget):
    """Operator screen: pick the employee, scan a product serial, run the station's
    HiPot program and show each step's reading and verdict."""

    log_signal = pyqtSignal(str, str, str)   # category, event, details

    # How often the tester is looked at, in milliseconds. A pass owns the port while
    # it runs, so the poll only works between passes.
    INSTRUMENT_POLL_MS = 5_000

    def __init__(self, store):
        """Wire the shared data store and set every per-pass field to its idle default."""
        super().__init__()
        self.store = store
        self.serials = None        # built from shared/serials.py once the catalogue is loaded
        self.known = {}            # {kind: {model id}} read from the model catalogue
        self.thread = None         # TestThread while a pass is running
        self.product_serial = None
        self.results = []          # StepOutcome rows from the current pass
        self._aborted = False
        self.instrument_port = None      # the COM port the poll settled on, None while missing
        self.instrument_identity = None  # what that instrument said it is
        self._checking = False           # a poll holds the port for a moment
        self._port_busy = False          # a pass has claimed the port
        self._instrument_state = ''      # '' before the first poll, then 'connected'/'missing'
        self._start_pending = False      # an Enter pressed while a poll held the port
        self.station = None        # 'hipot' or 'ground', from config
        self.runs = []             # hipot.Run list from config, in order
        self.result_timeout = 60.0
        self.init_ui()

    # ------------------------------ UI ------------------------------
    def init_ui(self):
        """Build the widgets, load the station recipe and start watching for the tester."""
        root = QVBoxLayout()

        # Top: who is running the station, and what it is testing.
        self.info_group = QGroupBox("Test Info")
        head = QFormLayout()
        self.employee_combo = QComboBox()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.reload)
        emp_row = QHBoxLayout()
        emp_row.addWidget(self.employee_combo, 1)
        emp_row.addWidget(self.refresh_btn)
        head.addRow("Employee:", emp_row)

        self.serial_edit = QLineEdit()
        self.serial_edit.setPlaceholderText("Scan the product serial, then press Enter")
        self.serial_edit.returnPressed.connect(self.on_start)
        head.addRow("Serial Number:", self.serial_edit)
        self.info_group.setLayout(head)
        root.addWidget(self.info_group)

        # Between the panels: the verdict (large, coloured) at the left, and what the
        # station is doing out at the right edge.
        state_row = QHBoxLayout()
        self.result_label = QLabel("IDLE")
        self.result_label.setStyleSheet(_RESULT_STYLE[None])
        self.status_label = QLabel("Looking for the tester...")
        self.status_label.setStyleSheet("font-size: 13pt;")
        self.status_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        state_row.addWidget(self.result_label)
        state_row.addStretch(1)
        state_row.addWidget(self.status_label)
        root.addLayout(state_row)

        # Bottom left: the steps this pass will run. Bottom right: the two buttons,
        # stacked, with no frame of their own.
        bottom = QHBoxLayout()
        self.steps_group = QGroupBox("Test Step")
        steps_layout = QVBoxLayout()
        self.steps_table = QTableWidget()
        self.steps_table.setColumnCount(len(COLUMNS))
        self.steps_table.setHorizontalHeaderLabels(COLUMNS)
        self.steps_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.steps_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.steps_table.verticalHeader().setVisible(False)
        for col in range(len(COLUMNS) - 1):
            self.steps_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.steps_table.horizontalHeader().setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.Stretch)
        steps_layout.addWidget(self.steps_table)
        self.steps_group.setLayout(steps_layout)
        bottom.addWidget(self.steps_group, 1)

        actions = QVBoxLayout()
        self.start_btn = QPushButton("Start")
        self.start_btn.setStyleSheet(BUTTON_STYLE)
        self.start_btn.setMinimumWidth(BUTTON_WIDTH)
        self.start_btn.clicked.connect(self.on_start)
        self.start_btn.setEnabled(False)          # until the poll has found the tester
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setStyleSheet(BUTTON_STYLE)
        self.stop_btn.setMinimumWidth(BUTTON_WIDTH)
        self.stop_btn.clicked.connect(self.on_stop)
        self.stop_btn.setEnabled(False)
        actions.addWidget(self.start_btn)
        actions.addWidget(self.stop_btn)
        # Without this the pair is spread over the column's height instead of sitting
        # together at the top.
        actions.addStretch(1)
        bottom.addLayout(actions)
        root.addLayout(bottom, 1)

        self.setLayout(root)
        self.load_test_recipe()

        # Watch the tester from the moment the window is up. The port is never chosen
        # by hand and there is no button: the poll finds the tester, and notices when
        # one that was found stops answering.
        self.instrument_timer = QTimer(self)
        self.instrument_timer.setInterval(self.INSTRUMENT_POLL_MS)
        self.instrument_timer.timeout.connect(self.check_instrument)
        self.instrument_timer.start()
        QTimer.singleShot(0, self.check_instrument)

    # ------------------------------ loading ------------------------------
    def reload(self):
        """Reload the recipe from config.ini and the reference data from the database."""
        self.load_test_recipe()
        self.load_employees()
        self.load_catalogs()

    def load_test_recipe(self):
        """Read which station to run from config.ini and show its steps.

        [test] station names the station this copy is; that station's own section
        ([hipot] or [ground]) holds the MANU step and the values it programmes the
        tester with. A bad setting is reported here, at startup, rather than when
        Start is pressed.
        """
        try:
            recipe = config.load_test_config()
        except ValueError as problem:
            self.station = None
            self.runs = []
            self.steps_table.setRowCount(0)
            self._warn(f"the station settings in config.ini are invalid: {problem}")
            return
        self.station = recipe['station']
        self.runs = recipe['runs']
        self.result_timeout = recipe['result_timeout']
        self._fill_runs()

    def load_employees(self):
        """Fetch the hp_access employees in the background and fill the combo."""
        tasks.run_in_background(self.store.fetch_employees,
                                self._employees_loaded, self._load_failed, parent=self)

    def _employees_loaded(self, rows):
        """Populate the employee combo from the fetched (id, name) rows."""
        self.employee_combo.clear()
        for emp_id, name in rows:
            self.employee_combo.addItem(name or emp_id, emp_id)
        if not rows:
            self._warn("no employee to run this station - connect once, then check that "
                       "someone has hp_access")

    def load_catalogs(self):
        """Read the model ids a scanned code is checked against."""
        tasks.run_in_background(self.store.load_catalogs,
                                self._catalogs_loaded, self._load_failed, parent=self)

    def _catalogs_loaded(self, catalogs):
        """Keep the model catalogue and build the serial rules the scan check needs.

        `serials` stays None when no rule lengths came back, which makes on_start refuse
        to test until the catalogues have loaded once.
        """
        self.known = catalogs['models']
        prefix_length, lengths = catalogs['serial_rules']
        self.serials = SerialRules(prefix_length, lengths) if lengths else None

    def _load_failed(self, error):
        """Report a background catalogue/employee load that raised."""
        QMessageBox.critical(self, "Error", str(error))
        self.log_signal.emit("Error", "Load failed", str(error))

    # ------------------------------ instrument ------------------------------
    def check_instrument(self):
        """Every few seconds: confirm the tester is on the link, or look for it again.

        A station that already found its port asks that one port *IDN? again, which is
        cheap; one without a port - or whose port stayed silent - has every COM port
        scanned (tester.probe). The poll stands aside for its own previous poll, and
        for anything that has the port claimed: a running pass, and the moment between
        pressing Start and the pass taking the port. Two writers on one COM port is
        what Windows answers with 'the device does not recognize the command', so the
        poll must never be the second one.
        """
        if self._port_busy or self._checking:
            return
        try:
            cfg = config.load_serial_config()
        except Exception as e:
            self._warn(f"could not read the serial settings: {e}")
            return
        self._checking = True
        tasks.run_in_background(lambda: tester.probe(cfg, self.instrument_port),
                                self._instrument_ready, self._instrument_missing, parent=self)

    def _instrument_ready(self, found):
        """The tester answered: allow Start, and report it the first time only."""
        self._checking = False
        self.instrument_port, self.instrument_identity = found
        self.start_btn.setEnabled(self.thread is None)
        self.status_label.setToolTip("")
        if self._instrument_state != 'connected':
            self._instrument_state = 'connected'
            self.status_label.setText(f"Tester ready on {found[0]} - scan a product serial")
            self.log_signal.emit("Connection", "Tester ready", f"{found[0]}: {found[1]}")
        if self._start_pending:
            self._start_pending = False
            self.on_start()

    def _instrument_missing(self, error):
        """Nothing answered: Start stays off, and report the change once.

        A start that was waiting for this poll has nothing to run against, so it is
        reported even when the tester was already known to be missing.
        """
        self._checking = False
        self.instrument_port = None
        self.instrument_identity = None
        self.start_btn.setEnabled(False)
        self.status_label.setToolTip(str(error))
        if self._start_pending or self._instrument_state != 'missing':
            self._start_pending = False
            self.status_label.setText("No tester connected - looking for it")
            self.log_signal.emit("Connection",
                                 "Tester lost" if self._instrument_state == 'connected'
                                 else "No tester found", str(error))
        self._instrument_state = 'missing'

    # ------------------------------ the pass ------------------------------
    def on_start(self):
        """Validate the form and the scanned serial, then begin a pass.

        Every precondition (employee, revision, tester port, loaded recipe, scan rules)
        is checked here and reported through _warn rather than left to fail later; the
        pass only starts once the scanned serial has also passed the format check.
        """
        if self.thread is not None:
            return
        if self._checking:
            # A poll has the port open for a moment. Start once it lands, rather than
            # racing it for the port.
            self._start_pending = True
            return
        employee_id = self.employee_combo.currentData()
        if not employee_id:
            self._warn("select an employee first")
            return
        # The result has to name the build and the [hipot]/[ground] parameters it ran
        # under, so an unnamed copy does not test at all.
        if not config.revision():
            self._warn("config.ini does not give a revision number - add [app] revision "
                       "as a whole number (see db/docs/revision_policy.md)")
            return
        if self.instrument_port is None:
            self._warn("no tester connected yet - waiting for it")
            return
        if not self.runs:
            self._warn("no station program loaded - check config.ini")
            return
        if self.serials is None or not self.known:
            self._warn("the serial rules and model list are not loaded yet - "
                       "connect so the station can download them")
            return

        code = self.serial_edit.text().strip()
        if not code:
            return
        try:
            self.serials.classify(code, self.known, kinds=(serials.KIND_PRODUCT,))
        except SerialProblem as problem:
            self._warn(str(problem))
            return

        self.product_serial = code
        self._set_running(True)
        self._verify_serial()

    def _verify_serial(self):
        """Confirm the scanned product was built, then start the tester.

        HiPot never creates an item, so a serial BC has not registered cannot be
        tested; the check is a round trip, so it runs in the background.
        """
        self.results = []
        self._aborted = False
        self._fill_runs()
        self.result_label.setText("TESTING")
        self.result_label.setStyleSheet(_RESULT_STYLE[None])
        self.status_label.setText("Checking the serial against the database...")

        tasks.run_in_background(lambda: self.store.product_exists(self.product_serial),
                                self._serial_checked, self._serial_check_failed, parent=self)

    def _serial_check_failed(self, error):
        """The check itself broke: nothing has run, so put the station back to idle.

        Without this the station would be left claiming the port with no pass running:
        Start stays off, the poll stands aside, and the operator can only restart. (A
        failed *save* goes to _submit_failed instead - there the verdict on screen has
        to stay.)
        """
        self._set_running(False)
        self._reset_pass()
        self.log_signal.emit("Error", "Serial check failed", str(error))
        QMessageBox.critical(self, "Check failed",
                             f"the scanned serial could not be checked: {error}")
        self._warn(f"could not check the serial: {error}")

    def _serial_checked(self, exists):
        """The product-exists lookup returned: start the tester thread only when the
        serial is known to have been built, otherwise reset to idle with a reason."""
        if exists is None:
            # Offline, and the product cache has not been filled yet.
            self._set_running(False)
            self._reset_pass()
            self._warn("cannot check the serial offline yet - connect once so the cache fills")
            return
        if not exists:
            # Build the message before resetting, which clears self.product_serial.
            message = (f"{self.product_serial}: not built yet - "
                       "BC has to register this product first")
            self._set_running(False)
            self._reset_pass()
            self._warn(message)
            return

        cfg = config.load_serial_config()
        self.thread = TestThread(self.instrument_port, cfg['baudrate'], cfg['timeout'],
                                 self.runs, self.result_timeout)
        self.thread.connection_status.connect(self._on_connection_status)
        self.thread.awaiting_setup_change.connect(self._on_awaiting_setup_change)
        self.thread.step_started.connect(self._on_step_started)
        self.thread.no_verdict.connect(self._on_no_verdict)
        self.thread.step_finished.connect(self._on_step_finished)
        self.thread.test_finished.connect(self._on_test_finished)
        self.thread.error_occurred.connect(self._on_error)
        self.thread.finished.connect(self._thread_done)
        self.thread.start()
        self.status_label.setText("Running...")
        self.log_signal.emit("Test", "Started",
                             f"station={self.station} serial={self.product_serial} "
                             f"port={self.instrument_port}")

    def _on_connection_status(self, connected, message):
        """The pass opened the port, then named the tester: the log keeps both."""
        if connected:
            self.log_signal.emit("Connection", "Tester online", message)

    def _on_step_started(self, kind):
        """A run began: show its kind and how long the verdict wait is bounded by."""
        # The wait for a verdict is bounded by result_timeout, and on a tester that
        # never judges the run that wait is the whole of it - so say how long it is.
        self.status_label.setText(
            f"Running {kind} - waiting for the tester's verdict "
            f"(up to {self.result_timeout:.0f}s)")

    def _on_no_verdict(self, step, reply):
        """The tester never said PASS or FAIL: record what it did say.

        Only the parsed values reach the database, so without this line a tester that
        answers without judging leaves nothing to look at but the wait itself.
        """
        self.log_signal.emit("Warning", "No verdict",
                             f"step {step}: the tester never reported PASS/FAIL; last reply "
                             f"{reply!r}")
        self.status_label.setText("The tester did not report a verdict - see the Log")

    def _on_step_finished(self, outcome):
        """A run ended: fill its row with the reading and verdict, and log it."""
        row = len(self.results)          # runs report in order; row N is the Nth run
        if row >= self.steps_table.rowCount():
            self.steps_table.setRowCount(row + 1)
        self._set_cell(row, 2, _format_measured(outcome.kind, outcome.measured))
        self._set_cell(row, 3, "PASS" if outcome.passed else "FAIL")
        self.results.append(outcome)
        self.log_signal.emit("Test", f"{outcome.kind} {'PASS' if outcome.passed else 'FAIL'}",
                             f"step={outcome.step} measured={outcome.measured}")

    def _on_awaiting_setup_change(self, step):
        """Pause for the operator: the next run needs the physical setup changed."""
        if self.thread is None:
            return
        self.status_label.setText("Change the setup, then continue")
        QMessageBox.information(
            self, "Change the setup",
            f"Change the physical setup for the next run (MANU step {step}),\n"
            "then press OK to continue.")
        if self.thread is not None:
            self.thread.resume()

    def _on_error(self, message):
        """The tester thread failed (port error, refused command): show ERROR and log it."""
        self.log_signal.emit("Error", "Test failed", message)
        self._set_running(False)
        self.result_label.setText("ERROR")
        self.result_label.setStyleSheet(_RESULT_STYLE[False])
        QMessageBox.critical(self, "HiPot Test", message)
        self._warn(message)

    def _on_test_finished(self, results):
        """The pass ended: either discard an aborted pass, or derive the overall verdict,
        display it and hand the pass to the store (database or local queue)."""
        if self._aborted:
            self.result_label.setText("STOPPED")
            self.result_label.setStyleSheet(_RESULT_STYLE[None])
            self.status_label.setText("Stopped - nothing was saved")
            self.log_signal.emit("Test", "Stopped", self.product_serial or "")
            return

        # A pass is only a pass when every configured run reported one (a run that
        # failed or stopped early leaves the list shorter) and all of them passed.
        passed = len(results) == len(self.runs) and all(step.passed for step in results)
        self.result_label.setText("PASS" if passed else "FAIL")
        self.result_label.setStyleSheet(_RESULT_STYLE[passed])
        self.status_label.setText("Saving...")

        employee_id = self.employee_combo.currentData()
        produced_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        tasks.run_in_background(
            lambda: self.store.save(employee_id, self.product_serial, produced_time,
                                    passed, results),
            self._saved, self._submit_failed, parent=self)

    def _saved(self, result):
        """The store write returned (mode, detail): show where the pass went, and warn
        about any non-fatal detail (local archive or permanent-queue problem)."""
        mode, detail = result
        if mode == 'db':
            self.status_label.setText("Saved to the database")
            self.log_signal.emit("Write", "HiPot saved",
                                 f"serial={self.product_serial} (database)")
            if detail:
                QMessageBox.warning(
                    self, "Saved to the database",
                    "the database took it, but the local archive copy could not be "
                    f"written:\n{detail}")
        else:
            self.status_label.setText("Saved locally - it will upload when the database is back")
            self.log_signal.emit("Write", "HiPot queued",
                                 f"serial={self.product_serial} (offline queue)")
            if detail:
                QMessageBox.warning(
                    self, "Saved locally",
                    "the database could not take it, so it is held in the local queue:\n"
                    f"{detail}")

    def _submit_failed(self, error):
        """The save call itself raised: log and report it, leaving the verdict on screen."""
        self.log_signal.emit("Error", "Save failed", str(error))
        QMessageBox.critical(self, "Save failed",
                             f"the result could not be written: {error}")
        self._warn(f"could not save: {error}")

    def on_stop(self):
        """Ask a running pass to abort: the thread is flagged and nothing is saved."""
        if self.thread is not None:
            self._aborted = True
            self.thread.stop()
            self.status_label.setText("Stopping...")

    def _thread_done(self):
        """QThread's own finished signal: the worker has really exited."""
        self.thread = None
        self._set_running(False)
        self.serial_edit.clear()
        self.serial_edit.setFocus()
        # The port is free again, and the pass may have ended because the tester went
        # away: look at it now rather than up to a poll from now.
        self.check_instrument()

    # ------------------------------ helpers ------------------------------
    def _set_running(self, running):
        """Switch the form between idle and running: enable Stop or Start, and claim or
        release the serial port for the pass."""
        # The pass owns the port from the moment Start is accepted, not from the
        # moment the worker thread opens it: the serial check in between is a database
        # round trip, and a poll landing in it would open the port behind the pass.
        self._port_busy = running
        self.start_btn.setEnabled(not running and self.instrument_port is not None)
        self.stop_btn.setEnabled(running)
        self.employee_combo.setEnabled(not running)
        self.refresh_btn.setEnabled(not running)
        self.serial_edit.setEnabled(not running)

    def _fill_runs(self):
        """Show the station's steps, before any reading arrives."""
        self.steps_table.setRowCount(len(self.runs))
        for row, run in enumerate(self.runs):
            self._set_cell(row, 0, run.kind)
            label = str(run.step) + ("  (change setup)" if run.setup_change else "")
            self._set_cell(row, 1, label)
            self._set_cell(row, 2, "")
            self._set_cell(row, 3, "")

    def _set_cell(self, row, col, value):
        """Put one read-only cell into the steps table."""
        self.steps_table.setItem(row, col, QTableWidgetItem(str(value)))

    def _reset_pass(self):
        """Clear a refused/aborted pass so the screen is back to IDLE for the next scan."""
        self.product_serial = None
        self.results = []
        self._fill_runs()
        self.result_label.setText("IDLE")
        self.result_label.setStyleSheet(_RESULT_STYLE[None])
        self.status_label.setText("Select an employee and scan a product serial")
        self.serial_edit.clear()
        self.serial_edit.setFocus()

    def _warn(self, message):
        """Reject an action: show the reason in the status line, log it, refocus the scan box."""
        self.status_label.setText(message)
        self.log_signal.emit("Warning", "Rejected", message)
        self.serial_edit.setFocus()

    def shutdown(self):
        """Stop watching the tester, abort a running pass and wait for background tasks."""
        self.instrument_timer.stop()
        if self.thread is not None:
            self.thread.stop()
            self.thread.wait(5000)
        tasks.wait_for_tasks(self)
