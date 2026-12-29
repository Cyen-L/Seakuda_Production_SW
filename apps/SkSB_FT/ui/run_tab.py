"""The Run page: connections on the left, the unit and the run on the right.

Three panels, as the station is worked:

* Connection - one row per device the loaded program names, green when it is
  there and red when it is not. The health check paints it.
* Current Product & Operator Info - who is working and on which unit.
* Test Steps - the progress bar and the live step table.

Start is refused until every device is green, an operator is picked and the
scanned unit is known, so a run cannot begin against a half-connected rig. Once
those are in place the scan is the order to start: type or scan the serial, press
Enter, and the run begins as soon as the unit resolves.

PCBA mode (variant.ini test_type = PCBA) is off-site: the boards are tested at the
supplier's site, so the operator, product id and work order are not recorded and the
page shows them disabled. The scanned serial is taken on trust and each run is
written to data\\pcba as one CSV per board (see offline.py).
"""
from datetime import datetime

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QAbstractItemView, QComboBox, QFormLayout, QGroupBox,
                             QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                             QMessageBox, QProgressBar, QPushButton, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from ui.step_table import StepTable
from config import revision as configured_revision

# The whole panel is read from across the station, so the status line and the
# buttons are larger than the application font (Arial 10).
_STATUS_FONT_POINTS = 12
_BUTTON_MIN_HEIGHT = 44

CONNECTED_COLOUR = QColor("#d2f0d2")
MISSING_COLOUR = QColor("#f8d2d2")
# A device the program powers up itself: not missing, just not there yet.
DEFERRED_COLOUR = QColor("#eaeaea")

CONNECTION_COLUMNS = ("Device", "Status")

# Set while a run is in progress so the health check stays off the instruments.
RUNNING_HINT = "Paused while a test runs"


class RunTab(QWidget):
    """Station page: connection health, unit/operator info, and the live run."""

    def __init__(self, station, parent=None):
        """Build the page against `station`, then hook its signals and start the clock."""
        super().__init__(parent)
        self.station = station
        self._program_loaded = False
        self._connections_ok = False
        # Tokens the program brings up itself with WAIT_DEVICE (see
        # loader.deferred_tokens): their being absent does not hold Start back.
        self._deferred_tokens = []
        self._unit = None
        self._employee_id = None
        self._run_active = False
        # Set while a serial is being looked up for a run that has already been
        # ordered - by the scan itself or by Start - so it begins on resolve.
        self._start_after_resolve = False

        self._build_ui()
        self._connect_station()
        self._refresh_fields()
        self._start_clock()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------
    def _build_ui(self):
        """Lay out the Connection panel on the left and the three right-hand blocks."""
        root = QHBoxLayout()

        self.connection_table = self._build_connection_panel()
        root.addWidget(self._connection_group, 0)

        right = QVBoxLayout()
        banner = self._build_mode_banner()
        if banner is not None:
            right.addWidget(banner)
        right.addLayout(self._build_top_row())
        right.addWidget(self._build_step_panel(), 1)
        root.addLayout(right, 1)

        self.setLayout(root)

    def _build_mode_banner(self):
        """A run that never reaches the database must not look like a released one."""
        if self.station.offline:
            text = ("PCBA MODE - no database. Each board's result is written to "
                    "data\\pcba as one CSV and is never uploaded.")
            style = "background-color: #ffe9b3; color: #6b4b00;"
        elif not self.station.check_connections:
            text = ("CONNECTION CHECK OFF - each run is written to result on this PC "
                    "and is never uploaded.")
            style = "background-color: #f8d2d2; color: #8a1f1f;"
        else:
            return None
        banner = QLabel(text)
        banner.setWordWrap(True)
        banner.setStyleSheet(style + " font-weight: bold; padding: 6px;")
        return banner

    def _idle_hint(self):
        """What the Connection panel says when no run is in progress."""
        every = f"{self.station.health_check_seconds:g}"
        if not self.station.check_connections:
            return (f"Checked every {every} s, but off for debug - "
                    "Start does not wait for green")
        return f"Checked every {every} s - all devices must be green to start"

    def _build_connection_panel(self):
        """The device table plus a hint line; returns the table for later filling."""
        self._connection_group = QGroupBox("Connection")
        self._connection_group.setFixedWidth(320)
        layout = QVBoxLayout()

        table = QTableWidget(0, len(CONNECTION_COLUMNS))
        table.setHorizontalHeaderLabels(CONNECTION_COLUMNS)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.NoSelection)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        layout.addWidget(table)

        self.connection_hint = QLabel("Waiting for the first check...")
        self.connection_hint.setWordWrap(True)
        layout.addWidget(self.connection_hint)

        self._connection_group.setLayout(layout)
        return table

    def _build_top_row(self):
        """Operator/unit fields on the left, Start / Stop on the right."""
        row = QHBoxLayout()

        info_group = QGroupBox("Current Product & Operator Info")
        info = QFormLayout()
        self.employee_combo = QComboBox()
        if self.station.offline:
            # There is no employee table off-site, so the three fields the database would
            # have filled are shown as what they are: not recorded on a PCBA run. Added
            # before the signal is connected - the page's buttons do not exist yet.
            self.employee_combo.addItem("not recorded (PCBA)", None)
            self.employee_combo.setEnabled(False)
        self.employee_combo.currentIndexChanged.connect(lambda _index: self._refresh_fields())
        self.serial_edit = QLineEdit()
        self.serial_edit.setPlaceholderText("Scan or type the unit serial, then press Enter")
        self.serial_edit.returnPressed.connect(self.on_serial_entered)
        self.product_id_label = QLabel("-")
        self.work_order_label = QLabel("-")
        self.timestamp_label = QLabel("-")
        if self.station.offline:
            for label in (self.product_id_label, self.work_order_label):
                label.setEnabled(False)
                label.setToolTip("Not recorded on a PCBA run - see data\\pcba")
        info.addRow("Employee:", self.employee_combo)
        info.addRow("Product Serial:", self.serial_edit)
        info.addRow("Product ID:", self.product_id_label)
        info.addRow("Work Order:", self.work_order_label)
        info.addRow("Starting Timestamp:", self.timestamp_label)
        info_group.setLayout(info)
        row.addWidget(info_group, 1)

        control_group = QGroupBox("Test Control")
        control = QVBoxLayout()
        self.start_button = QPushButton("Start")
        self.stop_button = QPushButton("Stop")
        for button in (self.start_button, self.stop_button):
            button.setMinimumHeight(_BUTTON_MIN_HEIGHT)
        self.start_button.clicked.connect(self.on_start)
        self.stop_button.clicked.connect(self.station.stop_run)
        self.stop_button.setEnabled(False)
        control.addWidget(self.start_button)
        control.addWidget(self.stop_button)
        control.addStretch(1)
        control_group.setLayout(control)
        control_group.setFixedWidth(140)
        row.addWidget(control_group, 0)

        return row

    def _build_step_panel(self):
        """Progress bar, one-line status and the live step table."""
        self._steps_group = QGroupBox("Test Steps")
        layout = QVBoxLayout()

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        self.status_label = QLabel("Load a program and connect the devices to begin.")
        self.status_label.setWordWrap(True)
        font = self.status_label.font()
        font.setPointSize(_STATUS_FONT_POINTS)
        self.status_label.setFont(font)
        layout.addWidget(self.status_label)

        self.step_table = StepTable()
        layout.addWidget(self.step_table, 1)

        self._steps_group.setLayout(layout)
        return self._steps_group

    # ------------------------------------------------------------------
    # station signals
    # ------------------------------------------------------------------
    def _connect_station(self):
        """Route every Station signal the page shows to its handler."""
        station = self.station
        station.program_ready.connect(self.on_program_ready)
        station.program_error.connect(self.on_program_error)
        station.connection_changed.connect(self.on_connection_changed)
        station.employees_ready.connect(self.on_employees_ready)
        station.unit_resolved.connect(self.on_unit_resolved)
        station.step_completed.connect(self.step_table.add_step)
        station.progress.connect(self.progress_bar.setValue)
        station.run_state_changed.connect(self.on_run_state_changed)
        station.run_finished.connect(self.on_run_finished)
        station.run_saved.connect(self.on_run_saved)
        station.start_refused.connect(self.on_start_refused)
        station.wait_message.connect(self.on_wait_message)

    def on_program_ready(self, program):
        """A program loaded: name the steps group, the devices and what comes next."""
        self._program_loaded = True
        self._deferred_tokens = list(program.get('deferred_tokens') or [])
        self._steps_group.setTitle(f"Test Steps - {program['name']}")
        self._build_connection_rows(program['tokens'])
        # What the station is waiting for next. Start stays disabled until a unit is
        # scanned, so saying "waiting for the devices" to a rig that does not wait for
        # them would send the operator looking at the wrong thing.
        waiting_for = ("Scan a unit serial to begin." if not self.station.check_connections
                       else "Waiting for the devices.")
        self.status_label.setText(
            f"{program['name']}: {len([s for s in program['steps'] if s.enabled])} "
            f"enabled steps. {waiting_for}")
        self._refresh_fields()

    def on_program_error(self, message):
        """The program could not be loaded: say so and keep Start disabled."""
        self._program_loaded = False
        self.status_label.setText(f"Program error: {message}")
        self._refresh_fields()
        QMessageBox.critical(self, "Test program", message)

    def on_employees_ready(self, employees):
        """Refill the operator combo; signals are blocked so one change is one refresh."""
        self.employee_combo.blockSignals(True)
        self.employee_combo.clear()
        self.employee_combo.addItem("", None)
        for employee_id, name in employees:
            self.employee_combo.addItem(name or employee_id, employee_id)
        self.employee_combo.blockSignals(False)
        self._refresh_fields()

    def on_connection_changed(self, results):
        """Repaint the device rows and recompute whether Start may be offered.

        Each value is either (connected, detail) or a plain connected flag; a device
        the program defers is not counted against the station.
        """
        for token, outcome in results.items():
            row = self._row_for(token)
            if row is None:
                continue
            connected = bool(outcome[0]) if isinstance(outcome, (tuple, list)) else bool(outcome)
            detail = outcome[1] if isinstance(outcome, (tuple, list)) and len(outcome) > 1 else ""
            self._paint_row(row, connected, detail)

        # A device the program powers up itself is not "missing" - Start waits only
        # for the ones that have to be there before the run can begin.
        self._connections_ok = bool(results) and all(
            (bool(value[0]) if isinstance(value, (tuple, list)) else bool(value))
            for token, value in results.items()
            if not self._is_deferred(token))
        self.connection_hint.setText(
            RUNNING_HINT if self._run_active else self._idle_hint())
        self._refresh_fields()

    def on_unit_resolved(self, item, message):
        """The scanned serial was looked up: show the unit, or why it was rejected."""
        self._unit = item
        if item is None:
            self.product_id_label.setText("-")
            self.work_order_label.setText("-")
            self.status_label.setText(f"Unit rejected: {message}")
        elif self.station.offline:
            # A PCBA run records the serial and nothing else: the model comes from
            # config.ini, and no work order is looked up.
            self.product_id_label.setText("-")
            self.work_order_label.setText("-")
            self.status_label.setText(f"Board {item['serial']} ready")
        else:
            self.product_id_label.setText(item['model_name'] or item['model_id'] or "-")
            self.work_order_label.setText(item['work_order_id'] or "-")
            self.status_label.setText(f"Unit {item['serial']} ready")
        self._refresh_fields()
        starts_when_resolved = self._start_after_resolve
        self._start_after_resolve = False
        if starts_when_resolved and item is not None and self.start_button.isEnabled():
            # The order to run was given before the unit was known - a scan with
            # [ui] start_on_scan, or Start with a serial in the box. Anything still
            # missing keeps the run from starting: a station that began against a
            # half-wired rig would be worse than one that waited.
            self.on_start()

    def on_run_state_changed(self, active):
        """A run started (clear the page) or ended (give the scan box back)."""
        self._run_active = active
        if active:
            self.step_table.clear_rows()
            self.progress_bar.setValue(0)
            self.serial_edit.setEnabled(False)
        else:
            self.serial_edit.setEnabled(True)
        self.connection_hint.setText(
            RUNNING_HINT if active else self._idle_hint())
        self._refresh_fields()

    def on_run_finished(self, test_run, status):
        """A run ended: clear the consumed unit and put the cursor back in the scan box."""
        # The unit was consumed by the run: the next one has to be scanned, not
        # inherited from the previous run's metadata.
        self._unit = None
        self.product_id_label.setText("-")
        self.work_order_label.setText("-")
        self.serial_edit.clear()
        self.status_label.setText(f"Run finished: {status}")
        self.timestamp_label.setText(test_run.metadata.get("StartingTimestamp", "-"))
        # The run disabled the scan box, so whatever had the focus kept it; hand it
        # back here or the operator has to click the box before scanning the next unit.
        self.serial_edit.setFocus()

    def on_run_saved(self, ok, message):
        """Where the run's result went - or why it did not go anywhere."""
        if ok:
            self.status_label.setText(f"{self.status_label.text()} - {message}")
        else:
            self.status_label.setText(f"Result not saved: {message}")

    def on_wait_message(self, message):
        """The Station is waiting on something: show its sentence, ignore blanks."""
        if message:
            self.status_label.setText(message)

    def on_start_refused(self, message):
        """Start did not begin - usually the program changed under the operator."""
        self.status_label.setText(message)

    # ------------------------------------------------------------------
    # operator actions
    # ------------------------------------------------------------------
    def on_serial_entered(self):
        """Enter in the scan box: resolve the serial, and start if the station says so."""
        serial = self.serial_edit.text().strip()
        self.serial_edit.clear()
        if not serial:
            return
        # Scanning is the operator's whole action when [ui] start_on_scan is on: the run
        # begins as soon as the unit resolves (see on_unit_resolved).
        self._begin_lookup(serial, start_after=self.station.start_on_scan)

    def on_start(self):
        """Start: look up a newly typed serial, otherwise run the resolved unit."""
        # Whatever is in the scan box is the unit the operator means: a serial typed
        # or scanned but not yet entered wins over one resolved earlier.
        serial = self.serial_edit.text().strip()
        if serial:
            self._begin_lookup(serial, start_after=True)
            return
        if self._unit is None:
            # A run still has to name a unit, so Start does the one thing that can
            # move it along: send the operator to the scan box.
            self.serial_edit.setFocus()
            self.status_label.setText("Scan a unit serial to start")
            return
        employee_id = self.employee_combo.currentData()
        serial = self._unit['serial'] if self._unit else ""
        self.station.start_run(
            employee_id=employee_id,
            product_serial=serial,
            item=self._unit,
            work_order=(self._unit or {}).get('work_order_id') or "",
            product_id=(self._unit or {}).get('model_name') or "",
        )

    def _begin_lookup(self, serial, start_after):
        """Ask the Station to resolve `serial`; queued work starts once it does."""
        self._start_after_resolve = bool(start_after)
        self._unit = None
        self.product_id_label.setText("-")
        self.work_order_label.setText("-")
        self.status_label.setText(f"Looking up {serial}...")
        self.serial_edit.clear()
        self._refresh_fields()
        self.station.resolve_unit(serial)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _start_clock(self):
        """One-second timer that keeps the Starting Timestamp field on now."""
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick)
        self._clock.start()

    def _tick(self):
        """Show the wall clock until a run starts; afterwards the start stamp stays."""
        if not self._run_active:
            self.timestamp_label.setText(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    def _build_connection_rows(self, tokens):
        """One unchecked row per device token the program names."""
        self.connection_table.setRowCount(0)
        for token in tokens:
            row = self.connection_table.rowCount()
            self.connection_table.insertRow(row)
            name_item = QTableWidgetItem(token)
            status_item = QTableWidgetItem("checking...")
            status_item.setTextAlignment(Qt.AlignCenter)
            self.connection_table.setItem(row, 0, name_item)
            self.connection_table.setItem(row, 1, status_item)
            self._paint_row(row, False, "not checked yet")
        self._connections_ok = False
        self._refresh_fields()

    def _row_for(self, token):
        """The table row showing `token`, or None when the program does not name it."""
        for row in range(self.connection_table.rowCount()):
            if self.connection_table.item(row, 0).text() == token:
                return row
        return None

    def _is_deferred(self, token):
        """True for a device the program powers up and waits for itself."""
        wanted = (token or "").strip().lower()
        return any(wanted == name.strip().lower() for name in self._deferred_tokens)

    def _paint_row(self, row, connected, detail):
        """Colour a row green/red under the text; `detail` becomes the status tooltip."""
        deferred = self._is_deferred(self.connection_table.item(row, 0).text())
        if connected:
            colour = CONNECTED_COLOUR
        else:
            colour = DEFERRED_COLOUR if deferred else MISSING_COLOUR
        for column in range(len(CONNECTION_COLUMNS)):
            item = self.connection_table.item(row, column)
            if item is not None:
                item.setBackground(colour)
        status_item = self.connection_table.item(row, 1)
        if status_item is not None:
            if connected:
                status_item.setText("Connected")
            elif deferred:
                status_item.setText("Waiting for power")
            else:
                status_item.setText("Not connected")
            status_item.setToolTip(detail or "")

    def _refresh_fields(self):
        """One place decides what the operator may do next."""
        employee_id = self.employee_combo.currentData()
        self._employee_id = employee_id
        connections_ok = self._connections_ok or not self.station.check_connections
        # The unit is deliberately not part of this: a run still needs a serial, but
        # Start answers for that itself - it looks up whatever is in the scan box and
        # names the reason when the box is empty. A greyed button cannot do either,
        # and a station that cannot be started until a scan has resolved leaves the
        # operator clicking a dead button.
        ready = (self._program_loaded and connections_ok and not self._run_active
                 and bool(configured_revision()))
        if not (self.station.offline or self.station.bench):
            # A PCBA run records no operator, and a bench run has no employee table to
            # pick from, so only a station with a database is held back.
            ready = ready and employee_id is not None
        self.start_button.setEnabled(ready)
        self.stop_button.setEnabled(self._run_active)
        self.start_button.setToolTip("" if ready else self._blocking_reason())

    def _blocking_reason(self):
        """Why Start is disabled, in the order the operator has to fix things."""
        if not self._program_loaded:
            return "No test program loaded"
        if self._run_active:
            return "A test is already running"
        if not (self.station.offline or self.station.bench) \
                and self.employee_combo.currentData() is None:
            return "Select the operator"
        if not self._connections_ok and self.station.check_connections:
            return "Not every device is connected"
        if not configured_revision():
            return "variant.ini revision is not a number - see db/docs/revision_policy.md"
        return ""
