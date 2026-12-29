"""The Record tab: start a cell-by-cell battery test, watch it run and persist the result."""
# Import libraries
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout,
                             QGroupBox, QLabel, QLineEdit, QPushButton,
                             QProgressBar, QMessageBox, QComboBox, QScrollArea)
from PyQt5.QtCore import QTimer, QDateTime, pyqtSignal, Qt

# Import local modules
from test_session import (TestSession, Status, Progress, CellPassed, TestFinished,
                          PLACE_BATTERY, WAIT_BATTERY, HOLDING, REMOVE_BATTERY,
                          OUT_OF_RANGE, RANGE_OVER, dispersion)
from utils import revision as configured_revision


class RefreshableComboBox(QComboBox):
    """ComboBox that refreshes its items before showing the popup."""
    def __init__(self, refresh_func=None, parent=None):
        """Store the callback that reloads the items each time the dropdown opens."""
        super().__init__(parent)
        self._refresh_func = refresh_func

    def showPopup(self):
        """Reload the items before showing the popup, so a cached list is never stale."""
        if self._refresh_func is not None:
            self._refresh_func()
        super().showPopup()


class RecordTab(QWidget):
    """
    Provides UI for managing tests, now fully backed by PostgreSQL.
    """
    request_thresholds = pyqtSignal()
    activity_occurred = pyqtSignal(str, str)

    def __init__(self, store):
        """Build the tab, start the clock and load the employees and work orders."""
        super().__init__()

        # Offline-first data layer, shared with the main window's sync timers.
        self.store = store

        self.connected = False
        self.test_running = False

        # Test data
        self.part_data = None          # will hold product parameters
        self.session = None            # TestSession while a test is running
        self.part_id = ""              # Product_ID (str)
        self.serial_number = ""
        self.employee_id = None        # employee ID (str)
        self.work_order_id = ""        # WO_ID (str)
        self.current_voltage = 0.0
        self.current_resistance = 0.0

        self.progress_bars = []

        self.init_ui()

        # Timer for clock
        self.time_timer = QTimer()
        self.time_timer.timeout.connect(self.update_time_display)
        self.time_timer.start(1000)

        # Initial data loads
        self.load_employees()
        self.load_work_orders()        # triggers on_work_order_changed -> load_work_order_product

        # MODIFIED: Set initial focus to the Serial Number input
        self.serial_edit.setFocus()

    # ---------------------------- UI Setup ----------------------------
    def init_ui(self):
        """Build the Test Information form and the Test Control panel with its progress grid."""
        layout = QVBoxLayout()

        # Top panel: Test Information
        top_group = QGroupBox("Test Information")
        top_form = QFormLayout()

        self.serial_edit = QLineEdit()
        # MODIFIED: Connect Enter key to start test
        self.serial_edit.returnPressed.connect(self.on_start)

        # Employee ID (combo, stores ID, displays Name)
        self.employee_combo = RefreshableComboBox(refresh_func=self.load_employees)
        self.employee_combo.setEditable(False)

        # Work Order ID. The product it builds is part of the label: the operator picks the
        # order by the part it makes, so there is no separate Part ID field to read.
        self.work_order_combo = RefreshableComboBox(refresh_func=self.load_work_orders)
        self.work_order_combo.currentIndexChanged.connect(self.on_work_order_changed)

        self.time_display = QLineEdit()
        self.time_display.setReadOnly(True)

        top_form.addRow("Serial Number:", self.serial_edit)
        top_form.addRow("Employee ID:", self.employee_combo)
        top_form.addRow("Work Order ID:", self.work_order_combo)
        top_form.addRow("Current Time:", self.time_display)
        top_group.setLayout(top_form)
        layout.addWidget(top_group)

        # Bottom panel: Test Control
        bottom_group = QGroupBox("Test Control")
        bottom_layout = QVBoxLayout()

        btn_layout = QHBoxLayout()
        self.start_btn = QPushButton("Start")
        self.start_btn.clicked.connect(self.on_start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.on_stop)
        self.stop_btn.setEnabled(False)
        btn_layout.addWidget(self.start_btn)
        btn_layout.addWidget(self.stop_btn)
        btn_layout.addStretch()
        bottom_layout.addLayout(btn_layout)

        # Live Readings
        live_group = QGroupBox("Live Readings")
        live_layout = QHBoxLayout()

        self.status_big_label = QLabel("Ready")
        self.status_big_label.setStyleSheet("font-size: 14pt; font-weight: bold; color: gray;")
        live_layout.addWidget(self.status_big_label)
        live_layout.addStretch()

        self.voltage_display = QLabel("0.000 V")
        self.voltage_display.setStyleSheet("font-size: 14pt; font-weight: bold; color: blue;")
        live_layout.addWidget(self.voltage_display)

        self.resistance_display = QLabel("0.000 Ω")
        self.resistance_display.setStyleSheet("font-size: 14pt; font-weight: bold; color: red;")
        live_layout.addWidget(self.resistance_display)

        live_group.setLayout(live_layout)
        bottom_layout.addWidget(live_group)

        # Progress bars (scroll area)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        # As-needed, not always-off: a product with more rows than the window can show
        # must stay reachable rather than silently hiding the bars at the bottom.
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self.scroll_widget = QWidget()
        self.scroll_layout = QGridLayout(self.scroll_widget)
        self.scroll_layout.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.scroll_layout.setSpacing(10)
        self.scroll_layout.setColumnStretch(14, 1)
        self.scroll_area.setWidget(self.scroll_widget)
        bottom_layout.addWidget(self.scroll_area)

        bottom_group.setLayout(bottom_layout)
        layout.addWidget(bottom_group)
        self.setLayout(layout)

    # ------------------------ Database Loaders ------------------------
    def load_employees(self):
        """Load employee names with bs_access=True, store ID, display Name."""
        rows = self.store.load_employees()

        self.employee_combo.clear()
        if rows:
            for emp_id, name in rows:
                self.employee_combo.addItem(name, emp_id)   # display=Name, data=ID
        else:
            self.employee_combo.addItem("No employees available", None)

    def load_work_orders(self):
        """Load the work orders that still accept new units, newest created first.

        Each entry reads `WO (part name)`, so the operator can tell two orders apart without
        a separate Part ID field. Nothing is selected until a work order is picked: the list
        is rebuilt every time it is opened, and starting on the top row would let a test run
        against whichever order happened to be newest. The current choice is carried across
        the rebuild instead, and dropped only when that order is no longer open.
        """
        selected = self.work_order_combo.currentData()
        rows = self.store.load_work_orders()

        # Which product each order builds, for the ones this station can still run. on_start
        # reads it back; the label is only what the operator sees.
        self.work_order_parts = {wo_id: part_id for wo_id, part_id, _ in rows}

        self.work_order_combo.blockSignals(True)
        self.work_order_combo.clear()
        # Index 0 is the blank entry: a work order has to be chosen on purpose.
        self.work_order_combo.addItem("", None)
        for wo_id, part_id, name in rows:
            self.work_order_combo.addItem(self.work_order_label(wo_id, part_id, name), wo_id)
        if not rows:
            self.work_order_combo.setItemText(0, "No ongoing work orders")
        index = self.work_order_combo.findData(selected) if selected else -1
        self.work_order_combo.setCurrentIndex(index if index >= 0 else 0)
        self.work_order_combo.blockSignals(False)

        self.on_work_order_changed()   # picks up the product of the selected order

    @staticmethod
    def work_order_label(wo_id, part_id, name):
        """`260005 (901050 - UPS)`; the part is dropped when the order names none."""
        if not part_id:
            return wo_id
        if not name:
            return f"{wo_id} ({part_id})"
        return f"{wo_id} ({part_id} - {name})"

    def on_work_order_changed(self):
        """Keep the product this tab tests against in step with the selected order."""
        if self.test_running:
            return
        self.part_id = self.work_order_parts.get(self.work_order_combo.currentData())

    # -------------------- Product Parameters from DB --------------------
    def load_product_params(self, part_id):
        """
        Retrieve product parameters from the database (or the offline cache).
        Returns a dict with keys matching the old `part_data` structure.
        """
        return self.store.load_product(part_id)

    # ------------------------ UI Updates ------------------------------
    def update_time_display(self):
        """Refresh the clock field once a second."""
        now = QDateTime.currentDateTime()
        self.time_display.setText(now.toString("yyyy-MM-dd HH:mm:ss"))

    def update_status(self, connected, msg):
        """Follow the device link; losing it mid-test stops the test and tells the operator."""
        self.connected = connected
        if not connected and self.test_running:
            self.on_stop("Connection lost")
            QMessageBox.critical(self, "Error", "Connection lost. Test stopped.")
        if connected:
            self.set_status("Connected", "green")
        else:
            self.set_status("Disconnected", "gray")
            self.voltage_display.setText("0.000 V")
            self.resistance_display.setText("0.000 Ω")

    def update_data(self, voltage, resistance):
        """Show one reading, and feed it to the running session to get its next actions."""
        self.current_voltage = voltage
        self.current_resistance = resistance
        if abs(voltage) > 1e10 or abs(resistance) > 1e10:
            self.voltage_display.setText("NO SIGNAL")
            self.resistance_display.setText("NO SIGNAL")
        else:
            self.voltage_display.setText(f"{voltage:.4f} V")
            self.resistance_display.setText(f"{resistance:.4f} Ω")
        if self.test_running:
            self.apply_actions(self.session.feed(voltage, resistance))

    def set_status(self, text, color="black"):
        """Show the big operator status line in the given colour."""
        self.status_big_label.setText(text)
        self.status_big_label.setStyleSheet(f"font-size: 16pt; font-weight: bold; color: {color};")

    # ------------------------ Test Logic ------------------------------
    def apply_actions(self, actions):
        """
        Carry out what the test session decided for one reading.
        """

        for action in actions:
            if isinstance(action, Progress):
                self.update_progress_bar(action.index, action.state, action.value)

            elif isinstance(action, Status):
                text, color = self.phase_text(action)
                self.set_status(text, color)

            elif isinstance(action, CellPassed):
                self.activity_occurred.emit(
                    "Cell passed",
                    f"Cell: {action.cell_number}/{action.total_cells}; "
                    f"Avg V: {action.avg_voltage:.4f} V; Avg R: {action.avg_resistance:.4f} Ohm"
                )

            elif isinstance(action, TestFinished):
                self.finish_test()

    def phase_text(self, status):
        """
        Return the operator-facing text and colour for one session phase.
        """

        number = status.cell_number
        if status.phase == PLACE_BATTERY:
            return f"Cell {number}/{status.total_cells} - Place battery", "orange"
        if status.phase == WAIT_BATTERY:
            return f"Cell {number} - Waiting for battery", "orange"
        if status.phase == HOLDING:
            return f"Cell {number} - Holding {status.held_seconds:.1f}s", "orange"
        if status.phase == REMOVE_BATTERY:
            return f"Cell {number} - Remove battery", "green"
        if status.phase == OUT_OF_RANGE:
            return f"Cell {number} - Values out of range", "red"
        if status.phase == RANGE_OVER:
            return (f"Cell {number} - {status.detail.quantity} range "
                    f"{status.detail.spread:.4f} over {status.detail.limit:.4f}", "red")
        return f"Cell {number}", "black"

    def on_start(self):
        """Validate the form and the scanned serial, then start the cell-by-cell test."""

        if not self.connected:
            self.activity_occurred.emit("Test start rejected", "Device not connected.")
            QMessageBox.warning(self, "Warning", "Not connected to device.")
            return
        if self.test_running:
            return

        # Refuse to start when offline and no cached reference data is available.
        if not self.store.has_cache() and not self.store.is_online():
            self.activity_occurred.emit("Test start rejected", "No offline data available.")
            QMessageBox.warning(
                self, "Warning",
                "No offline data available.\n\nPlease connect to the network so the reference "
                "data (employees / products / work orders) can be downloaded first."
            )
            return

        # Gather inputs
        self.serial_number = self.serial_edit.text().strip()
        self.employee_id = self.employee_combo.currentData()        # stored employee ID (str)
        self.work_order_id = self.work_order_combo.currentData()  # WO ID (str)

        # The product comes with the work order; the dropdown label is what shows it.
        self.part_id = self.work_order_parts.get(self.work_order_id)

        # --- Validations ---
        if not self.work_order_id:
            self.activity_occurred.emit("Test start rejected", "No work order selected.")
            QMessageBox.warning(self, "Warning", "Please select a valid Work Order.")
            return
        
        if not self.serial_number:
            self.activity_occurred.emit("Test start rejected", "No serial number entered.")
            QMessageBox.warning(self, "Warning", "Please enter a valid Serial Number.")
            return

        # Verify the serial number is not already used (DB when online, local queue when offline).
        if self.store.item_exists(self.serial_number):
            self.activity_occurred.emit("Test start rejected", "Serial number already exist.")
            QMessageBox.warning(self, "Warning", "Serial number already exist.")
            return

        if not self.employee_id:
            self.activity_occurred.emit("Test start rejected", "No employee selected.")
            QMessageBox.warning(self, "Warning", "Please select a valid Employee.")
            return

        # The result row has to name the revision it was made under. Without one the
        # station cannot say which build and which limits produced it, so it does not run.
        if not configured_revision():
            self.activity_occurred.emit("Test start rejected", "No revision configured.")
            QMessageBox.warning(
                self, "Warning",
                "config.ini does not name a revision number for this station.\n\n"
                "Add the released revision under [app], for example:\n"
                "    revision = 1\n\n"
                "See db/docs/revision_policy.md for when a new revision is released."
            )
            return

        if not self.part_id:
            self.activity_occurred.emit("Test start rejected", "No part selected.")
            QMessageBox.warning(self, "Warning", "Please select a valid Part ID.")
            return

        # Load product parameters from `product` table
        self.part_data = self.load_product_params(self.part_id)
        if self.part_data is None:
            # Either the work order's product holds no battery (the parameters live on the
            # battery model), or this build carries no spec for that battery. Both are
            # refused here rather than tested against empty limits.
            self.activity_occurred.emit("Test start rejected", f"No parameters for {self.part_id}.")
            QMessageBox.warning(self, "Warning",
                                f"No parameters for product {self.part_id}.\n"
                                f"BS sorts batteries, so its work order has to be one built "
                                f"from a battery - and this build of the station needs a spec "
                                f"for that battery in shared/data/battery_spec.json.")
            return

        # The code has to be the battery this work order is built from - the one whose spec
        # is about to be tested against. A code the station cannot place, or one naming some
        # other battery, is refused here: everything about the test (how many cells, what
        # counts as within limits) comes from that model, so letting another one through
        # would store a measurement judged by the wrong limits, filed under this work order.
        serial_problem = self.store.serial_problem(
            self.serial_number, self.part_data.get('battery_model_id'))
        if serial_problem is not None:
            self.activity_occurred.emit("Test start rejected", serial_problem)
            QMessageBox.warning(self, "Warning", serial_problem)
            return

        # Initialize test
        self.session = TestSession(self.part_data)
        self.test_running = True

        # Disable controls
        self.work_order_combo.setEnabled(False)
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.serial_edit.setEnabled(False)
        self.employee_combo.setEnabled(False)

        self.create_progress_bars(self.session.total_cells)
        self.apply_actions(self.session.start_cell())

        self.activity_occurred.emit(
            "Test started",
            f"Part: {self.part_id}; Serial: {self.serial_number}; Employee: {self.employee_id}; "
            f"WO: {self.work_order_id}; Cells: {self.session.total_cells}"
        )

    # ---------- Progress Bars ----------
    def delete_progress_bars(self):
        """Remove every cell progress bar and shrink the scroll area back to idle height."""
        for bar in self.progress_bars:
            self.scroll_layout.removeWidget(bar)
            bar.deleteLater()
        self.progress_bars.clear()
        # Drop the height demanded by the bars, an idle tab only needs the strip.
        self.scroll_area.setMinimumHeight(0)

    def create_progress_bars(self, total_cells):
        """Build one vertical progress bar per cell, laid out 14 to a row."""
        self.delete_progress_bars()

        for i in range(total_cells):
            bar = QProgressBar()
            bar.setOrientation(Qt.Vertical)
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setFormat(f"Cell {i+1}")
            bar.setStyleSheet("""
                QProgressBar { text-align: center; }
                QProgressBar::chunk { background-color: gray; }
            """)
            bar.setFixedWidth(71)
            bar.setFixedHeight(200)
            # 14 bars per grid row, so a 16-cell pack wraps onto a second row.
            row = i // 14
            col = i % 14
            self.scroll_layout.addWidget(bar, row, col)
            self.progress_bars.append(bar)

        # Grow the viewport to the whole grid so every bar is visible without scrolling.
        self.scroll_area.setMinimumHeight(
            self.scroll_widget.sizeHint().height() + 2 * self.scroll_area.frameWidth())

    def update_progress_bar(self, index, status, value=0):
        """Repaint one cell's bar to the given fill and waiting/testing/pass colour."""
        if index >= len(self.progress_bars):
            return
        bar = self.progress_bars[index]
        bar.setValue(value)
        color_map = {'waiting': 'gray', 'testing': 'orange', 'pass': 'green'}
        color = color_map.get(status, 'gray')
        bar.setStyleSheet(f"""
            QProgressBar {{ border: 1px solid grey; border-radius: 5px; text-align: center; }}
            QProgressBar::chunk {{ background-color: {color}; }}
        """)
        bar.update()

    def finish_test(self):
        """Re-enable the form, judge PASS/FAIL, persist the result and report how it was saved."""
        self.test_running = False
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.work_order_combo.setEnabled(True)
        self.serial_edit.setEnabled(True)
        self.serial_edit.clear()
        self.employee_combo.setEnabled(True)
        self.delete_progress_bars()

        # Temporarily store the work_order_id before refreshing the list
        temp_woid = self.work_order_combo.currentData()

        # Nothing to store when no cell was captured.
        if not self.session.voltage or not self.session.resistance:
            self.activity_occurred.emit("Test result save failed", "No cell data collected.")
            QMessageBox.critical(self, "Error", "No cell data was collected; nothing was saved.")
            return

        # Calculate statistics
        voltage_max, voltage_min, voltage_mean, voltage_range = dispersion(self.session.voltage)
        resistance_max, resistance_min, resistance_mean, resistance_range = dispersion(self.session.resistance)

        # Determine PASS/FAIL. finish_test only runs once every cell has passed, so the
        # result turns on the thresholds alone.
        if self.session.cell_index != self.session.total_cells:
            final_result = 'FAIL'
        else:
            final_result = 'PASS'
            # Check thresholds; a zero threshold means the limit is not configured.
            if self.part_data['voltage_range_threshold'] and voltage_range > self.part_data['voltage_range_threshold']:
                final_result = 'FAIL'
            if self.part_data['resistance_range_threshold'] and resistance_range > self.part_data['resistance_range_threshold']:
                final_result = 'FAIL'

        # Update status message
        if final_result == 'PASS':
            self.set_status("All cells passed with acceptable variability. Test completed.", "green")
        else:
            self.set_status("All cells passed, but with variability issues. Test failed.", "red")

        # Persist the result; the store writes to the database or buffers locally when offline.
        produced_time = QDateTime.currentDateTime().toString("yyyy-MM-dd HH:mm:ss")
        mode, detail = self.store.save_test(
            self.employee_id, self.work_order_id, self.serial_number, produced_time,
            self.session.voltage, voltage_max, voltage_min, voltage_mean, voltage_range,
            self.session.resistance, resistance_max, resistance_min, resistance_mean, resistance_range,
            final_result=final_result
        )

        # Refresh the UI now that the result has been persisted.
        self.load_work_orders()  # refresh WO list in case of changes

        # Restore the previous selection if still available
        if temp_woid:
            if temp_woid in [self.work_order_combo.itemData(i) for i in range(self.work_order_combo.count())]:
                index = self.work_order_combo.findData(temp_woid)
                self.work_order_combo.setCurrentIndex(index)
            else:
                self.work_order_combo.setCurrentIndex(0)  # default to first item if previous WO not found

        summary = (f"Result: {final_result}; Part: {self.part_id}; Serial: {self.serial_number}; "
                   f"WO: {self.work_order_id}")

        if mode == 'db' and detail is not None:
            # The row is in the database, but the local archive copy failed.
            self.activity_occurred.emit("Test result archive failed", f"{summary}; Error: {detail}")
            QMessageBox.warning(
                self, "Archive Failed",
                "The result was saved to the database, but the local archive copy "
                "could not be written:\n\n" + detail
            )
        elif detail is not None:
            # The row is buffered, but the write failed for a reason a retry cannot fix, so
            # waiting for the queue to drain would leave the result unsaved forever.
            self.activity_occurred.emit("Test result save failed", f"{summary}; Error: {detail}")
            QMessageBox.critical(
                self, "Save Failed",
                "The result could not be written to the database:\n\n" + detail +
                "\n\nIt was kept in the local upload queue, but it will keep failing until the "
                "problem above is fixed."
            )
        elif mode == 'queue':
            self.activity_occurred.emit("Test result queued offline", summary)
            QMessageBox.information(
                self, "Saved Offline",
                "Database unreachable.\n\nThe result was saved locally and will be uploaded "
                "automatically once the connection is restored."
            )
        else:
            self.activity_occurred.emit("Test result saved", summary)

        # After test finishes, set focus back to Serial Number input and select all text
        self.serial_edit.setFocus()
        self.serial_edit.selectAll()

    def on_stop(self, reason=None):
        """Abort the running test (Stop button or lost connection) and discard its readings."""
        if self.test_running:
            self.test_running = False
            self.start_btn.setEnabled(True)
            self.stop_btn.setEnabled(False)
            self.work_order_combo.setEnabled(True)
            self.serial_edit.setEnabled(True)
            self.employee_combo.setEnabled(True)
            self.delete_progress_bars()
            msg = "Test stopped by user." if (reason is None or reason is False) else str(reason)
            self.set_status(msg, "red")
            self.activity_occurred.emit("Test stopped", msg)