"""The HiPot operator screen: scan the product, run the station's steps, see the verdict.

One serial box and one button. Entering a product serial and pressing Start runs
the station program named in config.ini - MANU steps stored on the tester - over
the serial link, and writes hp_result + hp_detail when the pass ends. The station
is offline-first (see offline_store): with the database unreachable it checks the
scanned product against a cached list and queues the pass locally, uploading it
when the database returns.
"""
import datetime

from PyQt5.QtCore import QTimer, pyqtSignal
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                             QLabel, QLineEdit, QComboBox, QPushButton, QGroupBox,
                             QTableWidget, QTableWidgetItem, QHeaderView,
                             QMessageBox, QAbstractItemView)

import config
import serials
import tasks
import tester
from hipot import ACW
from serials import SerialProblem, SerialRules
from tester import TestThread

COLUMNS = ["Test", "MANU step", "Measured", "Result"]

_RESULT_STYLE = {
    None: "font-size: 20pt; font-weight: bold; color: #555555;",
    True: "font-size: 20pt; font-weight: bold; color: #107c10;",
    False: "font-size: 20pt; font-weight: bold; color: #c50f1f;",
}


def _format_measured(kind, value):
    """The measured value with its own unit, or an em dash when there is none."""
    if value is None:
        return "—"
    return f"{value:.4f} mA" if kind == ACW else f"{value:.2f} mΩ"


class RunTab(QWidget):
    log_signal = pyqtSignal(str, str, str)   # category, event, details

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.serials = None        # built from serial_rule once the rules are loaded
        self.known = {}            # {kind: {model id}} read from the model catalogue
        self.thread = None         # TestThread while a pass is running
        self.product_serial = None
        self.results = []          # StepOutcome rows from the current pass
        self._aborted = False
        self.instrument_port = None      # the COM port detect() settled on
        self.instrument_identity = None  # what that instrument said it is
        self.station = None        # 'hipot' or 'ground', from config
        self.runs = []             # hipot.Run list from config, in order
        self.result_timeout = 60.0
        self.init_ui()

    # ------------------------------ UI ------------------------------
    def init_ui(self):
        root = QVBoxLayout()

        head = QFormLayout()
        self.employee_combo = QComboBox()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.reload)
        emp_row = QHBoxLayout()
        emp_row.addWidget(self.employee_combo, 1)
        emp_row.addWidget(self.refresh_btn)
        head.addRow("Employee:", emp_row)

        instrument_row = QHBoxLayout()
        self.instrument_label = QLabel("Not connected")
        self.find_btn = QPushButton("Find Instrument")
        self.find_btn.clicked.connect(self.detect_instrument)
        instrument_row.addWidget(self.instrument_label, 1)
        instrument_row.addWidget(self.find_btn)
        head.addRow("Instrument:", instrument_row)
        root.addLayout(head)

        self.serial_edit = QLineEdit()
        self.serial_edit.setPlaceholderText("Scan the product serial, then press Enter")
        self.serial_edit.returnPressed.connect(self.on_start)
        root.addWidget(self.serial_edit)

        buttons = QHBoxLayout()
        self.start_btn = QPushButton("Start HiPot Test")
        self.start_btn.setStyleSheet("font-size: 14pt; padding: 8px;")
        self.start_btn.clicked.connect(self.on_start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.on_stop)
        self.stop_btn.setEnabled(False)
        buttons.addWidget(self.start_btn, 2)
        buttons.addWidget(self.stop_btn, 1)
        root.addLayout(buttons)

        self.status_label = QLabel("Select an employee and scan a product serial")
        self.status_label.setStyleSheet("font-size: 13pt;")
        root.addWidget(self.status_label)

        self.steps_group = QGroupBox("Test steps")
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
        root.addWidget(self.steps_group, 1)

        self.result_label = QLabel("IDLE")
        self.result_label.setStyleSheet(_RESULT_STYLE[None])
        root.addWidget(self.result_label)

        self.setLayout(root)
        self.load_test_recipe()

        # Find the tester once, as soon as the event loop is running. The port is
        # never chosen by hand: the station asks every COM port who it is.
        QTimer.singleShot(0, self.detect_instrument)

    # ------------------------------ loading ------------------------------
    def reload(self):
        """Reload the recipe from config.ini and the reference data from the database."""
        self.load_test_recipe()
        self.load_employees()
        self.load_catalogs()

    def load_test_recipe(self):
        """Read which station to run from config.ini and show its steps.

        The programs live on the tester; config.ini only names the station
        ('hipot' or 'ground'). A bad setting is reported here, at startup, rather
        than when Start is pressed.
        """
        try:
            recipe = config.load_test_config()
        except ValueError as problem:
            self.station = None
            self.runs = []
            self.steps_table.setRowCount(0)
            self._warn(f"the [test] station in config.ini is invalid: {problem}")
            return
        self.station = recipe['station']
        self.runs = recipe['runs']
        self.result_timeout = recipe['result_timeout']
        self.steps_group.setTitle(f"Test steps - {self.station}")
        self._fill_runs()

    def load_employees(self):
        tasks.run_in_background(self.store.fetch_employees,
                                self._employees_loaded, self._load_failed, parent=self)

    def _employees_loaded(self, rows):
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
        self.known = catalogs['models']
        prefix_length, lengths = catalogs['serial_rules']
        self.serials = SerialRules(prefix_length, lengths) if lengths else None

    def _load_failed(self, error):
        QMessageBox.critical(self, "Error", str(error))
        self.log_signal.emit("Error", "Load failed", str(error))

    # ------------------------------ instrument ------------------------------
    def detect_instrument(self):
        """Find the tester: ask every COM port *IDN? and keep the one that answers.

        Runs once at startup and again from the button. The port it settles on is
        remembered and used by Start, so the operator never picks a port.
        """
        if self.thread is not None:
            return
        try:
            cfg = config.load_serial_config()
        except Exception as e:
            self._warn(f"could not read the serial settings: {e}")
            return

        self.find_btn.setEnabled(False)
        self.instrument_label.setText("Searching for the tester...")
        tasks.run_in_background(lambda: tester.detect(cfg),
                                self._instrument_found, self._instrument_not_found, parent=self)

    def _instrument_found(self, found):
        self.instrument_port, self.instrument_identity = found
        self.find_btn.setEnabled(True)
        self.instrument_label.setText(f"{self.instrument_identity}  ({self.instrument_port})")
        self.log_signal.emit("Connection", "Instrument found",
                             f"{self.instrument_port}: {self.instrument_identity}")
        self.status_label.setText(f"Tester ready on {self.instrument_port} - scan a product serial")

    def _instrument_not_found(self, error):
        self.instrument_port = None
        self.instrument_identity = None
        self.find_btn.setEnabled(True)
        self.instrument_label.setText("No tester found")
        self.instrument_label.setToolTip(str(error))
        self.log_signal.emit("Connection", "Instrument not found", str(error))

    # ------------------------------ the pass ------------------------------
    def on_start(self):
        if self.thread is not None:
            return
        employee_id = self.employee_combo.currentData()
        if not employee_id:
            self._warn("select an employee first")
            return
        if self.instrument_port is None:
            self._warn("no tester found - press 'Find Instrument'")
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
                                self._serial_checked, self._submit_failed, parent=self)

    def _serial_checked(self, exists):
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
        if connected:
            self.instrument_label.setText(f"Connected: {message}")

    def _on_step_started(self, kind):
        self.status_label.setText(f"Running {kind}...")

    def _on_step_finished(self, outcome):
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
        self.log_signal.emit("Error", "Test failed", message)
        self._set_running(False)
        self.result_label.setText("ERROR")
        self.result_label.setStyleSheet(_RESULT_STYLE[False])
        QMessageBox.critical(self, "HiPot Test", message)
        self._warn(message)

    def _on_test_finished(self, results):
        if self._aborted:
            self.result_label.setText("STOPPED")
            self.result_label.setStyleSheet(_RESULT_STYLE[None])
            self.status_label.setText("Stopped - nothing was saved")
            self.log_signal.emit("Test", "Stopped", self.product_serial or "")
            return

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
        mode, detail = result
        if mode == 'db':
            self.status_label.setText("Saved to the database")
            self.log_signal.emit("Write", "HiPot saved",
                                 f"serial={self.product_serial} (database)")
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
        self.log_signal.emit("Error", "Save failed", str(error))
        QMessageBox.critical(self, "Save failed",
                             f"the result could not be written: {error}")
        self._warn(f"could not save: {error}")

    def on_stop(self):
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

    # ------------------------------ helpers ------------------------------
    def _set_running(self, running):
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.find_btn.setEnabled(not running)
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
        self.steps_table.setItem(row, col, QTableWidgetItem(str(value)))

    def _reset_pass(self):
        self.product_serial = None
        self.results = []
        self._fill_runs()
        self.result_label.setText("IDLE")
        self.result_label.setStyleSheet(_RESULT_STYLE[None])
        self.status_label.setText("Select an employee and scan a product serial")
        self.serial_edit.clear()
        self.serial_edit.setFocus()

    def _warn(self, message):
        self.status_label.setText(message)
        self.log_signal.emit("Warning", "Rejected", message)
        self.serial_edit.setFocus()

    def shutdown(self):
        if self.thread is not None:
            self.thread.stop()
            self.thread.wait(5000)
        tasks.wait_for_tasks(self)
