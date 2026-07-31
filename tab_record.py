# Import libraries
import numpy as np
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QGridLayout,
                             QGroupBox, QLabel, QLineEdit, QPushButton,
                             QProgressBar, QMessageBox, QComboBox, QScrollArea)
from PyQt5.QtCore import QTimer, QDateTime, pyqtSignal, Qt

# Import local modules
from utils import load_part_params, save_test_result, get_all_part_ids, MEASURE_INTERVAL, load_work_orders, update_work_order

class RefreshableComboBox(QComboBox):
    """
    ComboBox that refreshes its items before showing the popup
    """

    def __init__(self, refresh_func=None, parent=None):
        super().__init__(parent)

        # Store the refresh function to be called before showing the popup
        self._refresh_func = refresh_func

    def showPopup(self):
        """
        Override the showPopup method to refresh the items in the combo box before displaying the dropdown list
        """

        # If a refresh function is provided, call it to update the items in the combo box before showing the popup
        if self._refresh_func is not None:
            self._refresh_func()

        # Call the base class implementation to show the popup after refreshing the items
        super().showPopup()

class RecordTab(QWidget):
    """
    Provides the user interface and logic for managing test records, including starting and stopping tests, displaying live readings, and saving test results.
    """

    # Define signals to communicate with other parts of the application
    request_thresholds = pyqtSignal()
    activity_occurred = pyqtSignal(str, str)

    def __init__(self):
        super().__init__()

        # Initialize the connection status
        self.connected = False

        # Initialize test state variables
        self.test_running = False
        self.part_data = None
        self.cell_index = 0
        self.total_cells = 0
        self.part_id = ""
        self.serial_number = ""
        self.employee_id = ""
        self.work_order_id = ""
        self.current_voltage = 0.0
        self.current_resistance = 0.0
        self.record_pass_timer = 0.0
        self.record_in_range = False
        self.waiting_for_battery_removal = False

        # Initialize lists to hold voltage and resistance readings for the current test
        self.progress_bars = []

        # Initialize the user interface
        self.init_ui()

        # Initialize a timer and connect it to the update_time_display method to update the current time display every second
        self.time_timer = QTimer()
        self.time_timer.timeout.connect(self.update_time_display)
        self.time_timer.start(1000)

        # Load part IDs and work orders to populate the corresponding combo boxes
        self.load_part_ids()
        self.load_work_orders()

    def init_ui(self):
        """
        Initializes the user interface for the Record tab.
        """

        # Create the main layout for the Record tab
        layout = QVBoxLayout()

        # Initialize the top panel for test information input
        top_group = QGroupBox("Test Information")
        top_form = QFormLayout()

        # Create input fields for serial number, employee ID, work order ID, part ID, and current time display
        self.serial_edit = QLineEdit()
        self.employee_edit = QLineEdit()
        self.work_order_combo = RefreshableComboBox(refresh_func=self.load_work_orders)
        self.work_order_combo.currentIndexChanged.connect(self.on_work_order_changed)
        self.part_combo = RefreshableComboBox(refresh_func=self.load_part_ids)
        self.time_display = QLineEdit()
        self.time_display.setReadOnly(True)

        # Add the input fields to the form layout
        top_form.addRow("Serial Number:", self.serial_edit)
        top_form.addRow("Employee ID:", self.employee_edit)
        top_form.addRow("Work Order ID:", self.work_order_combo)
        top_form.addRow("Part ID:", self.part_combo)
        top_form.addRow("Current Time:", self.time_display)
        top_group.setLayout(top_form)
        layout.addWidget(top_group)

        # 下 panel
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

        # -------------------- 显眼的实时读数区域（状态左，电压电阻右） --------------------
        live_group = QGroupBox("Live Readings")
        live_layout = QHBoxLayout()

        # 状态显示（左侧，大号粗体）
        self.status_big_label = QLabel("Ready")
        self.status_big_label.setStyleSheet("font-size: 16pt; font-weight: bold; color: gray;")
        live_layout.addWidget(self.status_big_label)

        # 弹性空间，将电压和电阻推到右侧
        live_layout.addStretch()

        # 电压显示（右侧）
        self.voltage_display = QLabel("0.000 V")
        self.voltage_display.setStyleSheet("font-size: 18pt; font-weight: bold; color: blue;")
        live_layout.addWidget(self.voltage_display)

        # 电阻显示（右侧）
        self.resistance_display = QLabel("0.000 Ω")
        self.resistance_display.setStyleSheet("font-size: 18pt; font-weight: bold; color: red;")
        live_layout.addWidget(self.resistance_display)

        # 剩余计数显示（放在电阻右侧）
        self.remaining_label = QLabel("Remaining: 0")
        self.remaining_label.setStyleSheet("font-size: 16pt; font-weight: bold; color: purple;")
        live_layout.addWidget(self.remaining_label)

        live_group.setLayout(live_layout)
        bottom_layout.addWidget(live_group)
        # ----------------------------------------------------------------

        # 滚动区域用于横向排列多个纵向进度条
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

    def load_part_ids(self):
        part_ids = get_all_part_ids()
        self.part_combo.clear()
        self.part_combo.addItems(part_ids)
        if part_ids:
            self.part_combo.setCurrentIndex(0)

    def get_work_order(self):
        return {wo: cnt for wo, cnt in load_work_orders()}
    
    def load_work_orders(self):
        """从 work_order.csv 读取工作订单列表，并更新下拉框"""
        orders = self.get_work_order()
        current_text = self.work_order_combo.currentText()
        self.work_order_combo.clear()
        if orders:
            for wo, cnt in orders.items():
                self.work_order_combo.addItem(f"{wo} ({cnt})", wo)   # 显示带计数，存储 id
            # 尽量保持之前选中的项
            index = self.work_order_combo.findData(current_text) if current_text else -1
            if index >= 0:
                self.work_order_combo.setCurrentIndex(index)
            else:
                self.work_order_combo.setCurrentIndex(0)
        else:
            self.work_order_combo.addItem("No orders available")
        # 更新剩余计数显示
        self.on_work_order_changed()

    def on_work_order_changed(self):
        """当工作订单选择改变时，更新剩余计数显示"""
        if not self.test_running:
            wo_id = self.work_order_combo.currentData()
            orders = self.get_work_order()
            if wo_id and wo_id in orders:
                self.remaining_label.setText(f"Remaining: {orders[wo_id]}")
            else:
                self.remaining_label.setText("Remaining: 0")
        # 如果测试正在运行，不更新剩余计数（但可禁用下拉框，见 on_start）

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

        # 更新电压电阻显示（处理异常值）
        if abs(voltage) > 1e10 or abs(resistance) > 1e10:
            self.voltage_display.setText("NO SIGNAL")
            self.resistance_display.setText("NO SIGNAL")
        else:
            self.voltage_display.setText(f"{voltage:.4f} V")
            self.resistance_display.setText(f"{resistance:.4f} Ω")

        if self.test_running:
            self.evaluate_cell(voltage, resistance)

    def is_no_battery(self, voltage, resistance):
        if abs(voltage) > 1e10 or abs(resistance) > 1e10:
            return True
        if abs(voltage) < 0.5 and abs(resistance) < 0.05:
            return True
        return False

    # ---------- 辅助方法：设置状态文本和颜色 ----------
    def set_status(self, text, color="black"):
        self.status_big_label.setText(text)
        self.status_big_label.setStyleSheet(f"font-size: 16pt; font-weight: bold; color: {color};")

    def on_start(self):

        orders = self.get_work_order()

        if not self.connected:
            self.activity_occurred.emit("Test start rejected", "Device is not connected.")
            QMessageBox.warning(self, "Warning", "Not connected to device.")
            return
        if self.test_running:
            return

        self.serial_number = self.serial_edit.text().strip()
        self.employee_id = self.employee_edit.text().strip()
        # 获取选中的工作订单 ID
        self.work_order_id = self.work_order_combo.currentData()
        if not self.work_order_id:
            self.activity_occurred.emit("Test start rejected", "No valid work order selected.")
            QMessageBox.warning(self, "Warning", "Please select a valid Work Order.")
            return
        # 获取对应计数，并设置剩余计数
        if self.work_order_id not in orders:
            self.activity_occurred.emit("Test start rejected", "Selected work order was not found.")
            QMessageBox.warning(self, "Warning", "Work order not found in list.")
            return
        self.remaining_label.setText(f"Remaining: {orders[self.work_order_id]}")
 
        self.part_id = self.part_combo.currentText().strip()
        if not self.serial_number or not self.employee_id or not self.part_id:
            self.activity_occurred.emit("Test start rejected", "Serial number, employee ID, or part ID is missing.")
            QMessageBox.warning(self, "Warning", "Please fill all fields.")
            return

        self.part_data = load_part_params(self.part_id)
        if self.part_data is None:
            self.activity_occurred.emit("Test start rejected", f"Part ID {self.part_id} was not found.")
            QMessageBox.warning(self, "Warning", f"Part ID {self.part_id} not found in parts.csv.")
            return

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

        # 禁止在测试期间更改工作订单
        self.work_order_combo.setEnabled(False)

        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.create_progress_bars()
        self.start_next_cell()
        self.activity_occurred.emit(
            "Test started",
            f"Part: {self.part_id}; Serial: {self.serial_number}; Employee: {self.employee_id}; "
            f"Work order: {self.work_order_id}; Cells: {self.total_cells}"
        )

    def create_progress_bars(self):
        for bar in self.progress_bars:
            self.scroll_layout.removeWidget(bar)
            bar.deleteLater()
        self.progress_bars.clear()

        for i in range(self.total_cells):
            bar = QProgressBar()
            bar.setOrientation(Qt.Vertical)
            bar.setInvertedAppearance(False)
            bar.setRange(0, 100)
            bar.setValue(0)
            bar.setFormat(f"Cell {i+1}")
            bar.setStyleSheet("""
                QProgressBar {
                    text-align: center;
                }
                QProgressBar::chunk {
                    background-color: gray;
                }
            """)
            bar.setFixedWidth(71)
            bar.setFixedHeight(200)
            bar.update()
            row = i // 14
            col = i % 14
            self.scroll_layout.addWidget(bar, row, col)
            self.progress_bars.append(bar)

    def update_progress_bar(self, index, status, value=0):
        if index >= len(self.progress_bars):
            return
        bar = self.progress_bars[index]
        bar.setValue(value)
        bar.setFormat(f"Cell {index+1}")
        if status == 'waiting':
            color = "gray"
        elif status == 'testing':
            color = "orange"
        elif status == 'pass':
            color = "green"
        else:
            color = "gray"
        if color == "green":
            bar.setFormat(f"Cell {index+1}")
        else:
            bar.setFormat(f"Cell {index+1}")
        bar.setStyleSheet(f"""
        QProgressBar {{
            border: 1px solid grey;
            border-radius: 5px;
            text-align: center;
        }}
        QProgressBar::chunk {{
            background-color: {color};
        }}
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

        # 如果正在等待移除电池（上一个电芯已PASS）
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
            self.record_in_range = True
            progress = min(100, int((self.record_pass_timer / th['duration']) * 100))
            self.update_progress_bar(self.cell_index, 'testing', progress)
            self.set_status(f"Cell {self.cell_index+1} - Holding {self.record_pass_timer:.1f}s", "orange")


            if self.record_pass_timer >= th['duration']:
                cell_number = self.cell_index + 1
                average_voltage = np.mean(self.voltage_within_duration).item()
                self.voltage.append(average_voltage)
                self.voltage_within_duration = []
                average_resistance = np.mean(self.resistance_within_duration).item()
                self.resistance.append(average_resistance)
                self.resistance_within_duration = []
                self.set_status(f"Cell {self.cell_index+1} PASS", "green")
                self.update_progress_bar(self.cell_index, 'pass', 100)
                self.activity_occurred.emit(
                    "Cell passed",
                    f"Cell: {cell_number}/{self.total_cells}; Average voltage: {average_voltage:.4f} V; "
                    f"Average resistance: {average_resistance:.4f} Ohm"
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
        self.work_order_combo.setEnabled(True)   # 测试结束恢复下拉框

        try:

            voltage_max = max(self.voltage)
            voltage_min = min(self.voltage)
            voltage_mean = np.mean(self.voltage).item()
            voltage_range = voltage_max - voltage_min
            voltage_sd = np.std(self.voltage).item()
            voltage_cv = (voltage_sd / voltage_mean)
            resistance_max = max(self.resistance)
            resistance_min = min(self.resistance)
            resistance_mean = np.mean(self.resistance).item()
            resistance_range = resistance_max - resistance_min
            resistance_sd = np.std(self.resistance).item()
            resistance_cv = (resistance_sd / resistance_mean)

            if not all_passed and self.cell_index < self.total_cells:
                final_results = 'FAIL'
            else:
                final_results = 'PASS'
                if self.part_data['voltage_range_threshold'] and voltage_range > self.part_data['voltage_range_threshold']:
                    final_results = 'FAIL'
                if self.part_data['voltage_sd_threshold'] and voltage_sd > self.part_data['voltage_sd_threshold']:
                    final_results = 'FAIL'
                if self.part_data['voltage_cv_threshold'] and voltage_cv > self.part_data['voltage_cv_threshold']:
                    final_results = 'FAIL'
                if self.part_data['resistance_range_threshold'] and resistance_range > self.part_data['resistance_range_threshold']:
                    final_results = 'FAIL'
                if self.part_data['resistance_sd_threshold'] and resistance_sd > self.part_data['resistance_sd_threshold']:
                    final_results = 'FAIL'
                if self.part_data['resistance_cv_threshold'] and resistance_cv > self.part_data['resistance_cv_threshold']:
                    final_results = 'FAIL'

            if all_passed:
                if final_results == 'PASS':
                    status_msg = "All cells passed with acceptable variability. Test completed."
                    self.set_status(status_msg, "green")
                else:
                    status_msg = "All cells passed, but with variability issues. Test failed."
                    self.set_status(status_msg, "red")
            else:
                status_msg = "Test stopped by user or error."
                self.set_status(status_msg, "orange")
            
            save_test_result(self.part_data, 
                             self.serial_number, 
                             self.employee_id,
                             self.work_order_id, 
                             final_results, 
                             self.voltage, 
                             voltage_max, 
                             voltage_min, 
                             voltage_mean, 
                             voltage_range, 
                             voltage_sd, 
                             voltage_cv,
                             self.resistance, 
                             resistance_max, 
                             resistance_min, 
                             resistance_mean, 
                             resistance_range, 
                             resistance_sd, 
                             resistance_cv)
            # 结果保存成功，不额外覆盖状态

            # ---------- 减少工作订单剩余计数 ----------
            update_work_order(self.work_order_id)
            orders = self.get_work_order()
            remaining_count = orders.get(self.work_order_id, 0)
            self.remaining_label.setText(f"Remaining: {remaining_count}")
            self.activity_occurred.emit(
                "Test result saved",
                f"Result: {final_results}; Part: {self.part_id}; Serial: {self.serial_number}; "
                f"Work order: {self.work_order_id}; Remaining: {remaining_count}"
            )
            if remaining_count == 0:
                QMessageBox.information(self, "Work Order Completed", f"Work Order {self.work_order_id} has been completed!")
            # ----------------------------------------
        except Exception as e:
            self.activity_occurred.emit("Test result save failed", str(e))
            QMessageBox.critical(self, "Error", f"Failed to save results: {e}")

    def on_stop(self, reason=None):
        if self.test_running:
            self.test_running = False
            self.start_btn.setEnabled(True)
            self.stop_btn.setEnabled(False)
            self.work_order_combo.setEnabled(True)
            msg = "Test stopped by user." if reason is None else str(reason)
            self.set_status(msg, "red")
            self.activity_occurred.emit("Test stopped", msg)
            self.finish_test(all_passed=False)
            # 移除弹窗