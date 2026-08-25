# Import libraries
import numpy as np
import psycopg2
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout,
                             QGroupBox, QLabel, QLineEdit, QPushButton,
                             QProgressBar, QMessageBox, QComboBox, QScrollArea)
from PyQt5.QtCore import QTimer, QDateTime, pyqtSignal, Qt

# Import local modules
from utils import MEASURE_INTERVAL, load_db_config


class RefreshableComboBox(QComboBox):
    """ComboBox that refreshes its items before showing the popup."""
    def __init__(self, refresh_func=None, parent=None):
        super().__init__(parent)
        self._refresh_func = refresh_func

    def showPopup(self):
        if self._refresh_func is not None:
            self._refresh_func()
        super().showPopup()


class RecordTab(QWidget):
    """
    Provides UI for managing tests, now fully backed by PostgreSQL.
    """
    request_thresholds = pyqtSignal()
    activity_occurred = pyqtSignal(str, str)

    def __init__(self):
        super().__init__()

        # Database configuration (loaded from config.ini next to the application)
        self.db_config = load_db_config()

        self.connected = False
        self.test_running = False

        # Test data
        self.part_data = None          # will hold product parameters
        self.cell_index = 0
        self.total_cells = 0
        self.part_id = ""              # Product_ID (str)
        self.serial_number = ""
        self.employee_id = None        # employee ID (int)
        self.work_order_id = ""        # WO_ID (str)
        self.current_voltage = 0.0
        self.current_resistance = 0.0
        self.record_pass_timer = 0.0
        self.record_in_range = False
        self.waiting_for_battery_removal = False

        self.progress_bars = []

        self.init_ui()

        # Timer for clock
        self.time_timer = QTimer()
        self.time_timer.timeout.connect(self.update_time_display)
        self.time_timer.start(1000)

        # Initial data loads
        self.load_employees()
        self.load_work_orders()        # triggers on_work_order_changed -> load_product_orders

        # MODIFIED: Set initial focus to the Serial Number input
        self.serial_edit.setFocus()

    # ---------------------------- UI Setup ----------------------------
    def init_ui(self):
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

        # Work Order ID
        self.work_order_combo = RefreshableComboBox(refresh_func=self.load_work_orders)
        self.work_order_combo.currentIndexChanged.connect(self.on_work_order_changed)

        # Part ID (depends on Work Order)
        self.part_combo = RefreshableComboBox(refresh_func=self.load_product_orders)
        self.part_combo.setEditable(False)
        self.part_combo.setEnabled(False)
        self.part_combo.currentIndexChanged.connect(self.on_part_changed)

        self.time_display = QLineEdit()
        self.time_display.setReadOnly(True)

        top_form.addRow("Serial Number:", self.serial_edit)
        top_form.addRow("Employee ID:", self.employee_combo)
        top_form.addRow("Work Order ID:", self.work_order_combo)
        top_form.addRow("Part ID:", self.part_combo)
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

        self.remaining_label = QLabel("Remaining: 0")
        self.remaining_label.setStyleSheet("font-size: 14pt; font-weight: bold; color: purple;")
        live_layout.addWidget(self.remaining_label)

        live_group.setLayout(live_layout)
        bottom_layout.addWidget(live_group)

        # Progress bars (scroll area)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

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
        """Load employee names with BS_Access=True, store ID, display Name."""
        try:
            conn = psycopg2.connect(**self.db_config)
            cur = conn.cursor()
            cur.execute('SELECT "ID", "Name" FROM employee WHERE "BS_Access" = True')
            rows = cur.fetchall()
            cur.close()
            conn.close()

            self.employee_combo.clear()
            if rows:
                for emp_id, name in rows:
                    self.employee_combo.addItem(name, emp_id)   # display=Name, data=ID
            else:
                self.employee_combo.addItem("No employees available", None)
        except Exception as e:
            self.employee_combo.clear()
            self.employee_combo.addItem("Error loading employees", None)
            self.activity_occurred.emit("Employee load error", str(e))

    def load_work_orders(self):
        """Load work orders with Status='On-going'."""
        try:
            conn = psycopg2.connect(**self.db_config)
            cur = conn.cursor()
            cur.execute('SELECT DISTINCT "WO_ID" FROM product_order WHERE "Remaining" != 0')
            rows = cur.fetchall()
            cur.close()
            conn.close()

            self.work_order_combo.clear()
            if rows:
                for (wo_id,) in rows:
                    self.work_order_combo.addItem(wo_id, wo_id)
            else:
                self.work_order_combo.addItem("No ongoing work orders", None)
        except Exception as e:
            self.work_order_combo.clear()
            self.work_order_combo.addItem("Error loading work orders", None)
            self.activity_occurred.emit("Work order load error", str(e))
        finally:
            self.on_work_order_changed()   # update part combo

    def load_product_orders(self):
        """Load Product_ID and Remaining from product_order for the selected WO (Remaining>0)."""
        wo_id = self.work_order_combo.currentData()
        if not wo_id:
            self.part_combo.clear()
            self.part_combo.addItem("No work order selected", None)
            self.part_combo.setEnabled(False)
            return

        try:
            conn = psycopg2.connect(**self.db_config)
            cur = conn.cursor()
            cur.execute(
                'SELECT "ID", "Product_ID", "Remaining" FROM product_order '
                'WHERE "WO_ID" = %s AND "Remaining" > 0',
                (wo_id,)
            )
            rows = cur.fetchall()
            cur.close()
            conn.close()

            self.part_combo.clear()
            if rows:
                for po_id, prod_id, rem in rows:
                    display = f"{prod_id} ({rem})"
                    self.part_combo.addItem(display, (prod_id, po_id))
                self.part_combo.setEnabled(True)
            else:
                self.part_combo.addItem("No products available", None)
                self.part_combo.setEnabled(False)
        except Exception as e:
            self.part_combo.clear()
            self.part_combo.addItem("Error loading products", None)
            self.part_combo.setEnabled(False)
            self.activity_occurred.emit("Product order load error", str(e))

    def on_work_order_changed(self):
        """When WO changes, refresh Part list; the remaining display is updated on part selection."""
        if self.test_running:
            return
        wo_id = self.work_order_combo.currentData()
        if wo_id:
            self.load_product_orders()
        else:
            self.part_combo.clear()
            self.part_combo.addItem("No work order selected", None)
            self.part_combo.setEnabled(False)
            self.remaining_label.setText("Remaining: 0")

    def on_part_changed(self):
        """Update the remaining-quantity label when the selected Part changes."""
        if self.test_running:
            return
        data = self.part_combo.currentData()
        if not data:
            self.remaining_label.setText("Remaining: 0")
            return
        prod_id, _po_id = data
        remaining = self.get_product_remaining(self.work_order_combo.currentData(), prod_id)
        self.remaining_label.setText(f"Remaining: {remaining}")

    # -------------------- Product Parameters from DB --------------------
    def load_product_params(self, part_id):
        """
        Retrieve product parameters from `product` table for the given Product_ID.
        Returns a dict with keys matching the old `part_data` structure.
        """
        try:
            conn = psycopg2.connect(**self.db_config)
            cur = conn.cursor()
            cur.execute("""
                SELECT "Cell_Count", "Voltage_Upper_Limit", "Voltage_Lower_Limit",
                       "Resistance_Upper_Limit", "Resistance_Lower_Limit",
                       "Holding_Duration",
                       "Voltage_Range_Threshold", "Voltage_SD_Threshold", "Voltage_COV_Threshold",
                       "Resistance_Range_Threshold", "Resistance_SD_Threshold", "Resistance_COV_Threshold"
                FROM product
                WHERE "ID" = %s
            """, (part_id,))
            row = cur.fetchone()
            cur.close()
            conn.close()
            if row is None:
                return None
            # Map to the same keys used in old parts.csv
            return {
                'part_id': part_id,
                'cell_count': row[0],
                'voltage_upper': row[1],
                'voltage_lower': row[2],
                'resistance_upper': row[3],
                'resistance_lower': row[4],
                'duration': row[5],
                'voltage_range_threshold': row[6],
                'voltage_sd_threshold': row[7],
                'voltage_cv_threshold': row[8],
                'resistance_range_threshold': row[9],
                'resistance_sd_threshold': row[10],
                'resistance_cv_threshold': row[11]
            }
        except Exception as e:
            self.activity_occurred.emit("Product param load error", str(e))
            return None

    # ---------------- Work Order / Product Order Helpers ----------------
    def get_product_remaining(self, wo_id, product_id):
        """Get remaining quantity for a specific WO+Product combination."""
        try:
            conn = psycopg2.connect(**self.db_config)
            cur = conn.cursor()
            cur.execute(
                'SELECT "Remaining" FROM product_order WHERE "WO_ID" = %s AND "Product_ID" = %s',
                (wo_id, product_id)
            )
            row = cur.fetchone()
            cur.close()
            conn.close()
            return row[0] if row else 0
        except Exception:
            return 0

    def update_product_remaining(self, cur, po_id, delta=-1):
        """Decrement (or increment) remaining quantity for a WO+Product combination."""
        try:
            cur.execute(
                'SELECT "Remaining" FROM product_order WHERE "ID" = %s',
                (po_id,)
            )
            row = cur.fetchone()
            if row:
                new_rem = max(0, row[0] + delta)
                cur.execute(
                    'UPDATE product_order SET "Remaining" = %s WHERE "ID" = %s',
                    (new_rem, po_id)
                )
        except Exception as e:
            self.activity_occurred.emit("Product order update error", str(e))

    def create_battery_unit(self, cur, serial_number, po_id):
        try:
            
            cur.execute(
                'INSERT INTO battery_unit ("ID", "PO_ID") VALUES (%s, %s)',
                (serial_number, po_id)
            )
        except Exception as e:
            self.activity_occurred.emit("Battery unit creation error", str(e))
            raise e
    # ------------------------ Save Result to DB ------------------------
    def save_result_to_db(self, cur, part_data, serial_number, employee_id, work_order_id,
                          final_result, voltage_list, v_max, v_min, v_mean, v_range, v_sd, v_cv,
                          resistance_list, r_max, r_min, r_mean, r_range, r_sd, r_cv):
        """
        Insert a test result into `bs_result` table.
        The table does not include part_id or work_order_id directly, but we store
        Employee_ID, Unit_ID (serial), and timestamp.
        """
        try:
            # Use current timestamp for Produced_Time
            now = QDateTime.currentDateTime().toString("yyyy-MM-dd HH:mm:ss")
            # We'll treat Voltage and Resistance as the mean values
            insert_sql = """
                INSERT INTO bs_result (
                    "Employee_ID", "Unit_ID", "Produced_Time",
                    "Voltage", "Voltage_Max", "Voltage_Min", "Voltage_Mean",
                    "Voltage_Range", "Voltage_SD", "Voltage_CV",
                    "Resistance", "Resistance_Max", "Resistance_Min", "Resistance_Mean",
                    "Resistance_Range", "Resistance_SD", "Resistance_CV"
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """
            cur.execute(insert_sql, (
                employee_id, serial_number, now,
                v_mean, v_max, v_min, v_mean,   # Voltage and Voltage_Mean both set to mean
                v_range, v_sd, v_cv,
                r_mean, r_max, r_min, r_mean,
                r_range, r_sd, r_cv
            ))
        except Exception as e:
            self.activity_occurred.emit("Save result DB error", str(e))
            raise e

    # ------------------------ UI Updates ------------------------------
    def update_time_display(self):
        now = QDateTime.currentDateTime()
        self.time_display.setText(now.toString("yyyy-MM-dd HH:mm:ss"))

    def update_status(self, connected, msg):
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
        self.current_voltage = voltage
        self.current_resistance = resistance
        if abs(voltage) > 1e10 or abs(resistance) > 1e10:
            self.voltage_display.setText("NO SIGNAL")
            self.resistance_display.setText("NO SIGNAL")
        else:
            self.voltage_display.setText(f"{voltage:.4f} V")
            self.resistance_display.setText(f"{resistance:.4f} Ω")
        if self.test_running:
            self.evaluate_cell(voltage, resistance)

    def set_status(self, text, color="black"):
        self.status_big_label.setText(text)
        self.status_big_label.setStyleSheet(f"font-size: 16pt; font-weight: bold; color: {color};")

    # ------------------------ Test Logic ------------------------------
    def is_no_battery(self, voltage, resistance):
        if abs(voltage) > 1e10 or abs(resistance) > 1e10:
            return True
        if abs(voltage) < 0.5 and abs(resistance) < 0.05:
            return True
        return False

    def on_start(self):

        if not self.connected:
            self.activity_occurred.emit("Test start rejected", "Device not connected.")
            QMessageBox.warning(self, "Warning", "Not connected to device.")
            return
        if self.test_running:
            return

        # Check if Serial Number exists in battery_unit table

        # Gather inputs
        self.serial_number = self.serial_edit.text().strip()
        self.employee_id = self.employee_combo.currentData()        # stored employee ID (int)
        self.work_order_id = self.work_order_combo.currentData()  # WO ID (str)

        # Part selection is a (Product_ID, PO_ID) tuple, or None when nothing is selected.
        part_selection = self.part_combo.currentData()
        self.part_id = part_selection[0] if part_selection else None
        self.product_order_id = part_selection[1] if part_selection else None

        # --- Validations ---
        if not self.work_order_id:
            self.activity_occurred.emit("Test start rejected", "No work order selected.")
            QMessageBox.warning(self, "Warning", "Please select a valid Work Order.")
            return
        
        if not self.serial_number:
            self.activity_occurred.emit("Test start rejected", "No serial number entered.")
            QMessageBox.warning(self, "Warning", "Please enter a valid Serial Number.")
            return

        # Verify if serial number already exists in battery_unit table
        try:
            conn = psycopg2.connect(**self.db_config)
            cur = conn.cursor()
            cur.execute('SELECT "ID" FROM battery_unit WHERE "ID" = %s', (self.serial_number,))
            exists = cur.fetchone() is not None
            cur.close()
            conn.close()
            if exists:
                self.activity_occurred.emit("Test start rejected", "Serial number already exist.")
                QMessageBox.warning(self, "Warning", "Serial number already exist.")
                return
        except Exception as e:
            self.activity_occurred.emit("Serial check error", str(e))
            QMessageBox.critical(self, "Error", "Failed to validate serial number.")
            return

        if not self.employee_id:
            self.activity_occurred.emit("Test start rejected", "No employee selected.")
            QMessageBox.warning(self, "Warning", "Please select a valid Employee.")
            return

        if not self.part_id:
            self.activity_occurred.emit("Test start rejected", "No part selected.")
            QMessageBox.warning(self, "Warning", "Please select a valid Part ID.")
            return

        # Check remaining quantity for this WO+Product
        remaining = self.get_product_remaining(self.work_order_id, self.part_id)
        if remaining <= 0:
            self.activity_occurred.emit("Test start rejected", f"Product {self.part_id} out of stock.")
            QMessageBox.warning(self, "Warning", f"No remaining units for Part {self.part_id}.")
            return

        # Load product parameters from `product` table
        self.part_data = self.load_product_params(self.part_id)
        if self.part_data is None:
            self.activity_occurred.emit("Test start rejected", f"Product {self.part_id} not found.")
            QMessageBox.warning(self, "Warning", f"Product {self.part_id} not found in database.")
            return

        # Display remaining
        self.remaining_label.setText(f"Remaining: {remaining}")

        # Initialize test
        self.total_cells = self.part_data['cell_count']
        self.cell_index = 0
        self.voltage = []
        self.resistance = []
        self.voltage_within_duration = []
        self.resistance_within_duration = []
        self.test_running = True
        self.record_pass_timer = 0.0
        self.record_in_range = False
        self.waiting_for_battery_removal = False

        # Disable controls
        self.work_order_combo.setEnabled(False)
        self.part_combo.setEnabled(False)
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.serial_edit.setEnabled(False)
        self.employee_combo.setEnabled(False)

        self.create_progress_bars()
        self.start_next_cell()

        self.activity_occurred.emit(
            "Test started",
            f"Part: {self.part_id}; Serial: {self.serial_number}; Employee: {self.employee_id}; "
            f"WO: {self.work_order_id}; Cells: {self.total_cells}"
        )

    # ---------- Progress Bars ----------
    def delete_progress_bars(self):
        for bar in self.progress_bars:
            self.scroll_layout.removeWidget(bar)
            bar.deleteLater()
        self.progress_bars.clear()

    def create_progress_bars(self):
        self.delete_progress_bars()

        for i in range(self.total_cells):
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
            row = i // 14
            col = i % 14
            self.scroll_layout.addWidget(bar, row, col)
            self.progress_bars.append(bar)

    def update_progress_bar(self, index, status, value=0):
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

    def start_next_cell(self):
        if self.cell_index >= self.total_cells:
            self.finish_test(all_passed=True)
            return
        self.record_pass_timer = 0.0
        self.record_in_range = False
        self.waiting_for_battery_removal = False
        self.set_status(f"Cell {self.cell_index+1}/{self.total_cells} - Place battery", "orange")
        self.update_progress_bar(self.cell_index, 'waiting', 0)

    def evaluate_cell(self, voltage, resistance):
        if not self.test_running:
            return

        th = self.part_data
        in_range = (th['voltage_lower'] <= voltage <= th['voltage_upper']) and \
                   (th['resistance_lower'] <= resistance <= th['resistance_upper'])
        no_battery = self.is_no_battery(voltage, resistance)

        if self.waiting_for_battery_removal:
            if no_battery:
                self.waiting_for_battery_removal = False
                self.start_next_cell()
            else:
                self.set_status(f"Cell {self.cell_index+1} - Remove battery", "orange")
            return

        if no_battery:
            self.record_pass_timer = 0.0
            self.record_in_range = False
            self.set_status(f"Cell {self.cell_index+1} - Waiting for battery", "orange")
            self.update_progress_bar(self.cell_index, 'waiting', 0)
            self.voltage_within_duration = []
            self.resistance_within_duration = []
            return

        if in_range:
            self.voltage_within_duration.append(voltage)
            self.resistance_within_duration.append(resistance)
            self.record_pass_timer += MEASURE_INTERVAL
            progress = min(100, int((self.record_pass_timer / float(th['duration'])) * 100))
            self.update_progress_bar(self.cell_index, 'testing', progress)
            self.set_status(f"Cell {self.cell_index+1} - Holding {self.record_pass_timer:.1f}s", "orange")

            if self.record_pass_timer >= th['duration']:
                cell_number = self.cell_index + 1
                avg_v = np.mean(self.voltage_within_duration).item()
                avg_r = np.mean(self.resistance_within_duration).item()
                self.voltage.append(avg_v)
                self.resistance.append(avg_r)
                self.voltage_within_duration = []
                self.resistance_within_duration = []
                self.set_status(f"Cell {cell_number} PASS", "green")
                self.update_progress_bar(self.cell_index, 'pass', 100)
                self.activity_occurred.emit(
                    "Cell passed",
                    f"Cell: {cell_number}/{self.total_cells}; Avg V: {avg_v:.4f} V; Avg R: {avg_r:.4f} Ohm"
                )
                self.cell_index += 1
                self.waiting_for_battery_removal = True
                self.set_status(f"Cell {self.cell_index} - Remove battery", "orange")
        else:
            self.record_pass_timer = 0.0
            self.record_in_range = False
            self.set_status(f"Cell {self.cell_index+1} - Values out of range", "red")
            self.update_progress_bar(self.cell_index, 'waiting', 0)

    def finish_test(self, all_passed=False):
        self.test_running = False
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.work_order_combo.setEnabled(True)
        self.part_combo.setEnabled(True)
        self.serial_edit.setEnabled(True)
        self.serial_edit.clear()
        self.employee_combo.setEnabled(True)

        # Temporarily store the part_id and work_order_id before clearing them
        temp_woid = self.work_order_combo.currentData()
        temp_poinfo = self.part_combo.currentData()

        # Calculate statistics
        voltage_max = max(self.voltage)
        voltage_min = min(self.voltage)
        voltage_mean = np.mean(self.voltage).item()
        voltage_range = voltage_max - voltage_min
        voltage_sd = np.std(self.voltage).item()
        voltage_cv = (voltage_sd / voltage_mean) if voltage_mean != 0 else 0

        resistance_max = max(self.resistance)
        resistance_min = min(self.resistance)
        resistance_mean = np.mean(self.resistance).item()
        resistance_range = resistance_max - resistance_min
        resistance_sd = np.std(self.resistance).item()
        resistance_cv = (resistance_sd / resistance_mean) if resistance_mean != 0 else 0

        # Determine PASS/FAIL
        if not all_passed or self.cell_index != self.total_cells:
            final_result = 'FAIL'
        else:
            final_result = 'PASS'
            # Check thresholds
            if self.part_data['voltage_range_threshold'] and voltage_range > self.part_data['voltage_range_threshold']:
                final_result = 'FAIL'
            if self.part_data['voltage_sd_threshold'] and voltage_sd > self.part_data['voltage_sd_threshold']:
                final_result = 'FAIL'
            if self.part_data['voltage_cv_threshold'] and voltage_cv > self.part_data['voltage_cv_threshold']:
                final_result = 'FAIL'
            if self.part_data['resistance_range_threshold'] and resistance_range > self.part_data['resistance_range_threshold']:
                final_result = 'FAIL'
            if self.part_data['resistance_sd_threshold'] and resistance_sd > self.part_data['resistance_sd_threshold']:
                final_result = 'FAIL'
            if self.part_data['resistance_cv_threshold'] and resistance_cv > self.part_data['resistance_cv_threshold']:
                final_result = 'FAIL'

        # Update status message
        if all_passed and final_result == 'PASS':
            self.set_status("All cells passed with acceptable variability. Test completed.", "green")
        elif all_passed:
            self.set_status("All cells passed, but with variability issues. Test failed.", "red")
        else:
            self.set_status("Test stopped by user or error.", "orange")

        # Persist the result in a single transaction, rolling back on failure.
        conn = None
        try:
            conn = psycopg2.connect(**self.db_config)
            cur = conn.cursor()

            # Create battery unit that mapped with product order
            self.create_battery_unit(cur, self.serial_number, self.product_order_id)

            # Save result to bs_result table
            self.save_result_to_db(
                cur,
                self.part_data, self.serial_number, self.employee_id, self.work_order_id,
                final_result,
                self.voltage, voltage_max, voltage_min, voltage_mean, voltage_range, voltage_sd, voltage_cv,
                self.resistance, resistance_max, resistance_min, resistance_mean, resistance_range, resistance_sd, resistance_cv
            )

            # Decrement remaining quantity in product_order
            self.update_product_remaining(cur, self.product_order_id, delta=-1)

            conn.commit()
        except Exception as e:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
            self.activity_occurred.emit("Test result save failed", str(e))
            QMessageBox.critical(self, "Error", f"Failed to save results: {e}")
            return
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

        # Refresh the UI now that the result has been persisted.
        self.load_work_orders()  # refresh WO list in case of changes

        # Restore the previous selection if still available
        if temp_woid:
            if temp_woid in [self.work_order_combo.itemData(i) for i in range(self.work_order_combo.count())]:
                index = self.work_order_combo.findData(temp_woid)
                self.work_order_combo.setCurrentIndex(index)
            else:
                self.work_order_combo.setCurrentIndex(0)  # default to first item if previous WO not found

        if temp_poinfo:
            temp_poinfo_list = [self.part_combo.itemData(i) for i in range(self.part_combo.count())]
            if temp_poinfo in temp_poinfo_list:
                self.part_combo.setCurrentIndex(temp_poinfo_list.index(temp_poinfo))

        # Update remaining display
        remaining = self.get_product_remaining(self.work_order_id, self.part_id)
        self.remaining_label.setText(f"Remaining: {remaining}")

        self.activity_occurred.emit(
            "Test result saved",
            f"Result: {final_result}; Part: {self.part_id}; Serial: {self.serial_number}; "
            f"WO: {self.work_order_id}; Remaining: {remaining}"
        )

        if remaining == 0:
            QMessageBox.information(self, "Product Completed",
                                    f"Product {self.part_id} in Work Order {self.work_order_id} is completed!")

        # After test finishes, set focus back to Serial Number input and select all text
        self.serial_edit.setFocus()
        self.serial_edit.selectAll()

    def on_stop(self, reason=None):
        if self.test_running:
            self.test_running = False
            self.start_btn.setEnabled(True)
            self.stop_btn.setEnabled(False)
            self.work_order_combo.setEnabled(True)
            self.part_combo.setEnabled(True)
            self.serial_edit.setEnabled(True)
            self.employee_combo.setEnabled(True)
            self.delete_progress_bars()
            msg = "Test stopped by user." if (reason is None or reason is False) else str(reason)
            self.set_status(msg, "red")
            self.activity_occurred.emit("Test stopped", msg)