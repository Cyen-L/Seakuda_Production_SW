import sys
import serial
import serial.tools.list_ports
import csv
import time
import threading
from datetime import datetime
from collections import deque
import numpy as np

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QTabWidget, QWidget, QVBoxLayout, QHBoxLayout,
    QGroupBox, QLabel, QComboBox, QPushButton, QLineEdit, QFormLayout,
    QGridLayout, QMessageBox, QTextEdit, QProgressBar, QSpinBox, QDoubleSpinBox
)
from PyQt5.QtCore import QThread, pyqtSignal, QTimer, Qt, QDateTime
from PyQt5.QtGui import QFont

import matplotlib
matplotlib.use('Qt5Agg')
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure


# =========================== 常量定义 ===========================
# 串口参数选项
BAUDRATES = [4800, 9600, 19200, 38400, 115200]
BYTESIZES = [5, 6, 7, 8]  # 对应 FIVEBITS... 但显示数值
PARITIES = ['NONE', 'EVEN', 'ODD', 'MARK', 'SPACE']  # 对应 pyserial 常量
STOPBITS = [1, 1.5, 2]  # 对应 STOPBITS_ONE, ONE_POINT_FIVE, TWO

# CSV 列名（固定）
PARTS_CSV = 'parts.csv'
RESULT_CSV = 'result.csv'
PARTS_HEADER = ['part_id', 'cell_count', 'voltage_upper', 'voltage_lower',
                'resistance_upper', 'resistance_lower', 'duration']
RESULT_HEADER = ['date', 'time', 'part_id', 'serial_number', 'employee_id',
                 'voltage_upper', 'voltage_lower', 'resistance_upper',
                 'resistance_lower', 'duration', 'result']

# 测量间隔（秒）
MEASURE_INTERVAL = 0.5
# 图表显示时长（秒）
CHART_DURATION = 60
MAX_POINTS = int(CHART_DURATION / MEASURE_INTERVAL)


# =========================== 串口读取线程 ===========================
class SerialReaderThread(QThread):
    """独立线程，定时读取串口数据，并发出信号"""
    data_received = pyqtSignal(float, float)  # voltage, resistance
    connection_status = pyqtSignal(bool, str)  # connected, message
    error_occurred = pyqtSignal(str)

    def __init__(self, port, baudrate, bytesize, parity, stopbits, timeout):
        super().__init__()
        self.port = port
        self.baudrate = baudrate
        self.bytesize = bytesize
        self.parity = parity
        self.stopbits = stopbits
        self.timeout = timeout
        self.serial = None
        self.running = False
        self.connected = False

    def run(self):
        self.running = True
        # 打开串口
        try:
            self.serial = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                bytesize=self.bytesize,
                parity=self._get_parity(),
                stopbits=self._get_stopbits(),
                timeout=self.timeout
            )
            self.connected = True
            self.connection_status.emit(True, f"Connected to {self.port}")
            # 发送 *IDN? 验证
            self.serial.write(b"*IDN?\n")
            time.sleep(0.2)
            response = self.serial.readline().decode('ascii').strip()
            if "Applent Instruments,AT526B" in response:
                self.connection_status.emit(True, response)
            else:
                self.connection_status.emit(False, "Unexpected response: " + response)
                self.connected = False
                self.serial.close()
                return
        except Exception as e:
            self.connection_status.emit(False, str(e))
            self.connected = False
            return

        # 循环读取
        while self.running and self.connected:
            try:
                self.serial.write(b"FETC?\n")
                time.sleep(0.05)  # 等待设备响应
                line = self.serial.readline().decode('ascii').strip()
                if line:
                    # 解析格式：+2.9284e+01,+1.40430e+00  => 电阻,电压
                    parts = line.split(',')
                    if len(parts) == 2:
                        resistance = float(parts[0])
                        voltage = float(parts[1])
                        self.data_received.emit(voltage, resistance)
                # 按照间隔等待
                time.sleep(MEASURE_INTERVAL - 0.05)  # 减去已等待时间
            except Exception as e:
                self.error_occurred.emit(f"Read error: {e}")
                self.connected = False
                self.connection_status.emit(False, "Read error")
                break

    def _get_parity(self):
        mapping = {'NONE': serial.PARITY_NONE, 'EVEN': serial.PARITY_EVEN,
                   'ODD': serial.PARITY_ODD, 'MARK': serial.PARITY_MARK,
                   'SPACE': serial.PARITY_SPACE}
        return mapping.get(self.parity, serial.PARITY_NONE)

    def _get_stopbits(self):
        mapping = {1: serial.STOPBITS_ONE, 1.5: serial.STOPBITS_ONE_POINT_FIVE,
                   2: serial.STOPBITS_TWO}
        return mapping.get(self.stopbits, serial.STOPBITS_ONE)

    def stop(self):
        self.running = False
        if self.serial and self.serial.is_open:
            self.serial.close()
        self.connected = False
        self.connection_status.emit(False, "Disconnected")


# =========================== 主窗口 ===========================
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AT526B Battery Tester")
        self.setGeometry(100, 100, 1000, 700)

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)

        # 创建三个标签页
        self.conn_widget = ConnectionWidget()
        self.meas_widget = MeasurementWidget()
        self.record_widget = RecordWidget(self.meas_widget)  # 传递测量部件引用

        self.tabs.addTab(self.conn_widget, "Connection")
        self.tabs.addTab(self.meas_widget, "Measurement")
        self.tabs.addTab(self.record_widget, "Record")

        # 连接串口线程的更新信号
        self.conn_widget.connect_signal.connect(self.start_serial_thread)
        self.conn_widget.disconnect_signal.connect(self.stop_serial_thread)

        # 测量数据信号传递到记录部件
        self.conn_widget.data_updated.connect(self.meas_widget.update_data)
        self.conn_widget.data_updated.connect(self.record_widget.update_data)

        # 状态更新
        self.conn_widget.status_updated.connect(self.meas_widget.update_status)
        self.conn_widget.status_updated.connect(self.record_widget.update_status)

        # 关闭事件
        self.serial_thread = None

    def start_serial_thread(self, params):
        """启动串口读取线程"""
        if self.serial_thread and self.serial_thread.isRunning():
            self.stop_serial_thread()
        self.serial_thread = SerialReaderThread(**params)
        self.serial_thread.data_received.connect(self.conn_widget.on_data_received)
        self.serial_thread.connection_status.connect(self.conn_widget.on_connection_status)
        self.serial_thread.error_occurred.connect(self.conn_widget.on_error)
        self.serial_thread.start()

    def stop_serial_thread(self):
        if self.serial_thread and self.serial_thread.isRunning():
            self.serial_thread.stop()
            self.serial_thread.wait()
            self.serial_thread = None

    def closeEvent(self, event):
        self.stop_serial_thread()
        event.accept()


# =========================== Connection Tab ===========================
class ConnectionWidget(QWidget):
    connect_signal = pyqtSignal(dict)
    disconnect_signal = pyqtSignal()
    data_updated = pyqtSignal(float, float)
    status_updated = pyqtSignal(bool, str)

    def __init__(self):
        super().__init__()
        self.init_ui()
        self.update_ports()

    def init_ui(self):
        layout = QVBoxLayout()

        # 状态面板（上）
        status_group = QGroupBox("Status")
        status_layout = QGridLayout()
        self.status_labels = {
            'Port': QLabel("N/A"),
            'Baudrate': QLabel("N/A"),
            'Bytesize': QLabel("N/A"),
            'Parity': QLabel("N/A"),
            'Stopbits': QLabel("N/A"),
            'Timeout': QLabel("N/A"),
            'Device': QLabel("Not connected")
        }
        row = 0
        for key, label in self.status_labels.items():
            status_layout.addWidget(QLabel(key + ":"), row, 0)
            status_layout.addWidget(label, row, 1)
            row += 1
        status_group.setLayout(status_layout)
        layout.addWidget(status_group)

        # 设置面板（下）
        setting_group = QGroupBox("Connection Settings")
        setting_layout = QFormLayout()

        # Port
        self.port_combo = QComboBox()
        self.port_combo.setEditable(True)
        setting_layout.addRow("Port:", self.port_combo)

        # Baudrate
        self.baud_combo = QComboBox()
        self.baud_combo.addItems([str(b) for b in BAUDRATES])
        self.baud_combo.setCurrentText("9600")
        setting_layout.addRow("Baudrate:", self.baud_combo)

        # Bytesize
        self.bytesize_combo = QComboBox()
        self.bytesize_combo.addItems([str(b) for b in BYTESIZES])
        self.bytesize_combo.setCurrentText("8")
        setting_layout.addRow("Bytesize:", self.bytesize_combo)

        # Parity
        self.parity_combo = QComboBox()
        self.parity_combo.addItems(PARITIES)
        self.parity_combo.setCurrentText("NONE")
        setting_layout.addRow("Parity:", self.parity_combo)

        # Stopbits
        self.stopbits_combo = QComboBox()
        self.stopbits_combo.addItems([str(s) for s in STOPBITS])
        self.stopbits_combo.setCurrentText("1")
        setting_layout.addRow("Stopbits:", self.stopbits_combo)

        # Timeout (seconds)
        self.timeout_edit = QLineEdit("0.2")
        setting_layout.addRow("Timeout (s):", self.timeout_edit)

        # Buttons
        btn_layout = QHBoxLayout()
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.clicked.connect(self.on_connect)
        self.disconnect_btn = QPushButton("Disconnect")
        self.disconnect_btn.clicked.connect(self.on_disconnect)
        self.disconnect_btn.setEnabled(False)
        btn_layout.addWidget(self.connect_btn)
        btn_layout.addWidget(self.disconnect_btn)
        setting_group.addRow(btn_layout)

        layout.addWidget(setting_group)
        self.setLayout(layout)

    def update_ports(self):
        ports = [port.device for port in serial.tools.list_ports.comports()]
        self.port_combo.clear()
        self.port_combo.addItems(ports)
        if ports:
            self.port_combo.setCurrentText(ports[0])

    def on_connect(self):
        port = self.port_combo.currentText().strip()
        if not port:
            QMessageBox.warning(self, "Error", "Please select a port.")
            return
        try:
            baud = int(self.baud_combo.currentText())
            bytesize = int(self.bytesize_combo.currentText())
            parity = self.parity_combo.currentText()
            stopbits = float(self.stopbits_combo.currentText())
            timeout = float(self.timeout_edit.text())
        except ValueError:
            QMessageBox.warning(self, "Error", "Invalid parameter value.")
            return

        params = {
            'port': port,
            'baudrate': baud,
            'bytesize': bytesize,
            'parity': parity,
            'stopbits': stopbits,
            'timeout': timeout
        }
        self.connect_signal.emit(params)

    def on_disconnect(self):
        self.disconnect_signal.emit()

    def on_data_received(self, voltage, resistance):
        self.data_updated.emit(voltage, resistance)

    def on_connection_status(self, connected, message):
        if connected:
            self.connect_btn.setEnabled(False)
            self.disconnect_btn.setEnabled(True)
            # 更新状态显示
            self.status_labels['Port'].setText(self.port_combo.currentText())
            self.status_labels['Baudrate'].setText(self.baud_combo.currentText())
            self.status_labels['Bytesize'].setText(self.bytesize_combo.currentText())
            self.status_labels['Parity'].setText(self.parity_combo.currentText())
            self.status_labels['Stopbits'].setText(self.stopbits_combo.currentText())
            self.status_labels['Timeout'].setText(self.timeout_edit.text())
            self.status_labels['Device'].setText(message)
        else:
            self.connect_btn.setEnabled(True)
            self.disconnect_btn.setEnabled(False)
            self.status_labels['Device'].setText("Disconnected: " + message)
        self.status_updated.emit(connected, message)

    def on_error(self, err_msg):
        QMessageBox.critical(self, "Serial Error", err_msg)


# =========================== Measurement Tab ===========================
class MeasurementWidget(QWidget):
    def __init__(self):
        super().__init__()
        self.connected = False
        self.current_voltage = 0.0
        self.current_resistance = 0.0
        self.voltage_history = deque(maxlen=MAX_POINTS)
        self.resistance_history = deque(maxlen=MAX_POINTS)

        # 计时相关
        self.pass_timer = 0.0  # 持续满足条件的时间（秒）
        self.is_in_range = False
        self.last_result = "FAIL"

        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout()

        # 上 panel: 左侧阈值设置 + 右侧实时值
        top_group = QGroupBox("Thresholds & Real-time")
        top_layout = QHBoxLayout()

        # 左侧阈值设置
        left_group = QGroupBox("Threshold Settings")
        left_form = QFormLayout()
        self.voltage_upper = QLineEdit("4.2")
        self.voltage_lower = QLineEdit("3.0")
        self.resistance_upper = QLineEdit("0.5")
        self.resistance_lower = QLineEdit("0.01")
        self.duration_edit = QLineEdit("2.0")
        left_form.addRow("Voltage Upper (V):", self.voltage_upper)
        left_form.addRow("Voltage Lower (V):", self.voltage_lower)
        left_form.addRow("Resistance Upper (Ω):", self.resistance_upper)
        left_form.addRow("Resistance Lower (Ω):", self.resistance_lower)
        left_form.addRow("Hold Time (s):", self.duration_edit)
        left_group.setLayout(left_form)
        top_layout.addWidget(left_group)

        # 右侧实时值
        right_group = QGroupBox("Live Readings")
        right_form = QFormLayout()
        self.voltage_val = QLabel("0.000 V")
        self.resistance_val = QLabel("0.000 Ω")
        self.hold_time_val = QLabel("0.0 s")
        self.result_val = QLabel("FAIL")
        self.result_val.setStyleSheet("color: red; font-weight: bold; font-size: 16pt")
        right_form.addRow("Voltage:", self.voltage_val)
        right_form.addRow("Resistance:", self.resistance_val)
        right_form.addRow("Hold Time:", self.hold_time_val)
        right_form.addRow("Result:", self.result_val)
        right_group.setLayout(right_form)
        top_layout.addWidget(right_group)

        top_group.setLayout(top_layout)
        layout.addWidget(top_group)

        # 下 panel: 图表
        bottom_group = QGroupBox("1-Minute Trend")
        bottom_layout = QVBoxLayout()
        self.figure = Figure(figsize=(8, 3), dpi=100)
        self.canvas = FigureCanvas(self.figure)
        self.ax1 = self.figure.add_subplot(111)
        self.ax1.set_xlabel("Time (s)")
        self.ax1.set_ylabel("Voltage (V)", color='blue')
        self.ax2 = self.ax1.twinx()
        self.ax2.set_ylabel("Resistance (Ω)", color='red')
        self.line_v, = self.ax1.plot([], [], 'b-', label='Voltage')
        self.line_r, = self.ax2.plot([], [], 'r-', label='Resistance')
        self.ax1.legend(loc='upper left')
        self.ax2.legend(loc='upper right')
        self.ax1.grid(True)
        self.canvas.draw()
        bottom_layout.addWidget(self.canvas)
        bottom_group.setLayout(bottom_layout)
        layout.addWidget(bottom_group)

        self.setLayout(layout)

    def update_data(self, voltage, resistance):
        self.current_voltage = voltage
        self.current_resistance = resistance
        self.voltage_val.setText(f"{voltage:.4f} V")
        self.resistance_val.setText(f"{resistance:.4f} Ω")

        # 添加历史数据（时间轴以最新点为0，向前推）
        self.voltage_history.append(voltage)
        self.resistance_history.append(resistance)

        # 判断是否在阈值内
        try:
            v_high = float(self.voltage_upper.text())
            v_low = float(self.voltage_lower.text())
            r_high = float(self.resistance_upper.text())
            r_low = float(self.resistance_lower.text())
            duration = float(self.duration_edit.text())
        except ValueError:
            return

        in_range = (v_low <= voltage <= v_high) and (r_low <= resistance <= r_high)

        if in_range:
            self.pass_timer += MEASURE_INTERVAL
            self.is_in_range = True
            if self.pass_timer >= duration:
                self.last_result = "PASS"
                self.result_val.setText("PASS")
                self.result_val.setStyleSheet("color: green; font-weight: bold; font-size: 16pt")
            else:
                self.last_result = "HOLDING"
                self.result_val.setText("HOLDING")
                self.result_val.setStyleSheet("color: orange; font-weight: bold; font-size: 16pt")
        else:
            self.pass_timer = 0.0
            self.is_in_range = False
            self.last_result = "FAIL"
            self.result_val.setText("FAIL")
            self.result_val.setStyleSheet("color: red; font-weight: bold; font-size: 16pt")

        self.hold_time_val.setText(f"{self.pass_timer:.1f} s")

        # 更新图表
        self.update_chart()

    def update_chart(self):
        if not self.voltage_history:
            return
        # 时间轴：最新点为0，向前推
        t = np.linspace(-len(self.voltage_history) * MEASURE_INTERVAL, 0, len(self.voltage_history))
        self.line_v.set_data(t, list(self.voltage_history))
        self.line_r.set_data(t, list(self.resistance_history))
        self.ax1.relim()
        self.ax1.autoscale_view(scalex=False)
        self.ax2.relim()
        self.ax2.autoscale_view(scalex=False)
        self.canvas.draw_idle()

    def update_status(self, connected, msg):
        self.connected = connected
        if not connected:
            # 断开时重置显示
            self.voltage_val.setText("0.000 V")
            self.resistance_val.setText("0.000 Ω")
            self.hold_time_val.setText("0.0 s")
            self.result_val.setText("DISCONNECTED")
            self.result_val.setStyleSheet("color: gray; font-weight: bold; font-size: 16pt")
            self.voltage_history.clear()
            self.resistance_history.clear()
            self.pass_timer = 0.0
            self.update_chart()

    def get_thresholds(self):
        """供Record获取当前阈值"""
        try:
            return {
                'v_high': float(self.voltage_upper.text()),
                'v_low': float(self.voltage_lower.text()),
                'r_high': float(self.resistance_upper.text()),
                'r_low': float(self.resistance_lower.text()),
                'duration': float(self.duration_edit.text())
            }
        except:
            return None


# =========================== Record Tab ===========================
class RecordWidget(QWidget):
    def __init__(self, measurement_widget):
        super().__init__()
        self.measurement = measurement_widget
        self.connected = False

        # 记录相关状态
        self.test_running = False
        self.part_data = None          # 当前Part的参数字典
        self.cell_index = 0            # 当前电芯编号（从0开始）
        self.total_cells = 0
        self.results = []              # 每个电芯的结果 ['PASS', ...] 或 ['FAIL', ...]
        self.part_id = ""
        self.serial_number = ""
        self.employee_id = ""
        self.current_voltage = 0.0
        self.current_resistance = 0.0
        self.record_pass_timer = 0.0   # 用于Record测试的计时
        self.record_in_range = False
        self.record_result = "WAITING"
        self.test_stopped = False

        self.init_ui()
        self.update_time_timer = QTimer()
        self.update_time_timer.timeout.connect(self.update_time_display)
        self.update_time_timer.start(1000)

    def init_ui(self):
        layout = QVBoxLayout()

        # 上 panel: 输入信息
        top_group = QGroupBox("Test Information")
        top_form = QFormLayout()
        self.serial_edit = QLineEdit()
        self.employee_edit = QLineEdit()
        self.part_edit = QLineEdit()
        self.time_display = QLineEdit()
        self.time_display.setReadOnly(True)
        top_form.addRow("Serial Number:", self.serial_edit)
        top_form.addRow("Employee ID:", self.employee_edit)
        top_form.addRow("Part ID:", self.part_edit)
        top_form.addRow("Current Time:", self.time_display)
        top_group.setLayout(top_form)
        layout.addWidget(top_group)

        # 下 panel: 控制与状态
        bottom_group = QGroupBox("Test Control")
        bottom_layout = QVBoxLayout()

        self.start_btn = QPushButton("Start")
        self.start_btn.clicked.connect(self.on_start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.on_stop)
        self.stop_btn.setEnabled(False)

        btn_layout = QHBoxLayout()
        btn_layout.addWidget(self.start_btn)
        btn_layout.addWidget(self.stop_btn)
        bottom_layout.addLayout(btn_layout)

        self.status_label = QLabel("Ready")
        bottom_layout.addWidget(self.status_label)

        self.progress = QProgressBar()
        self.progress.setValue(0)
        bottom_layout.addWidget(self.progress)

        bottom_group.setLayout(bottom_layout)
        layout.addWidget(bottom_group)

        self.setLayout(layout)

    def update_time_display(self):
        now = QDateTime.currentDateTime()
        self.time_display.setText(now.toString("yyyy-MM-dd HH:mm:ss"))

    def update_status(self, connected, msg):
        self.connected = connected
        if not connected and self.test_running:
            self.on_stop("Connection lost")
            QMessageBox.critical(self, "Error", "Connection lost. Test stopped.")

    def update_data(self, voltage, resistance):
        self.current_voltage = voltage
        self.current_resistance = resistance
        if self.test_running and not self.test_stopped:
            self.evaluate_cell(voltage, resistance)

    def on_start(self):
        if not self.connected:
            QMessageBox.warning(self, "Warning", "Not connected to device.")
            return
        if self.test_running:
            return

        # 读取输入
        self.serial_number = self.serial_edit.text().strip()
        self.employee_id = self.employee_edit.text().strip()
        self.part_id = self.part_edit.text().strip()
        if not self.serial_number or not self.employee_id or not self.part_id:
            QMessageBox.warning(self, "Warning", "Please fill all fields.")
            return

        # 从 parts.csv 读取参数
        try:
            with open(PARTS_CSV, 'r') as f:
                reader = csv.DictReader(f)
                found = False
                for row in reader:
                    if row['part_id'] == self.part_id:
                        self.part_data = {
                            'part_id': row['part_id'],
                            'cell_count': int(row['cell_count']),
                            'voltage_upper': float(row['voltage_upper']),
                            'voltage_lower': float(row['voltage_lower']),
                            'resistance_upper': float(row['resistance_upper']),
                            'resistance_lower': float(row['resistance_lower']),
                            'duration': float(row['duration'])
                        }
                        found = True
                        break
                if not found:
                    QMessageBox.warning(self, "Warning", f"Part ID {self.part_id} not found in {PARTS_CSV}.")
                    return
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to read {PARTS_CSV}: {e}")
            return

        # 初始化测试
        self.total_cells = self.part_data['cell_count']
        self.cell_index = 0
        self.results = []
        self.test_running = True
        self.test_stopped = False
        self.record_pass_timer = 0.0
        self.record_in_range = False
        self.record_result = "WAITING"

        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.progress.setMaximum(self.total_cells)
        self.progress.setValue(0)
        self.status_label.setText(f"Testing cell 1/{self.total_cells} - Place battery")

        # 开始第一个电芯
        self.start_next_cell()

    def start_next_cell(self):
        """进入下一个电芯的测试，等待电池连接"""
        if self.cell_index >= self.total_cells:
            self.finish_test()
            return
        self.record_pass_timer = 0.0
        self.record_in_range = False
        self.record_result = "WAITING"
        self.status_label.setText(f"Testing cell {self.cell_index+1}/{self.total_cells} - Place battery")

    def evaluate_cell(self, voltage, resistance):
        """在测试运行中，每次收到数据调用"""
        if not self.test_running or self.test_stopped:
            return

        # 判断当前电芯是否已达到 PASS 或 是否应该 FAIL
        th = self.part_data
        in_range = (th['voltage_lower'] <= voltage <= th['voltage_upper']) and \
                   (th['resistance_lower'] <= resistance <= th['resistance_upper'])

        # 检测是否无电池（电压和电阻都为0，或者极低）
        # 这里假设电压<0.1且电阻<0.001视为无电池
        no_battery = (abs(voltage) < 0.1) and (abs(resistance) < 0.001)

        if no_battery:
            # 无电池，视为等待状态
            self.record_pass_timer = 0.0
            self.record_in_range = False
            self.record_result = "WAITING"
            self.status_label.setText(f"Cell {self.cell_index+1} - Waiting for battery")
            return

        if in_range:
            self.record_pass_timer += MEASURE_INTERVAL
            self.record_in_range = True
            if self.record_pass_timer >= th['duration']:
                # PASS
                self.results.append("PASS")
                self.progress.setValue(self.cell_index + 1)
                self.status_label.setText(f"Cell {self.cell_index+1} PASS")
                QMessageBox.information(self, "Cell PASS", f"Cell {self.cell_index+1} passed.")
                self.cell_index += 1
                # 自动进入下一个
                self.start_next_cell()
            else:
                self.record_result = "HOLDING"
                self.status_label.setText(f"Cell {self.cell_index+1} - Holding {self.record_pass_timer:.1f}s")
        else:
            # 电池在位但数值超出限值 -> FAIL，停止整个流程
            self.record_result = "FAIL"
            self.results.append("FAIL")
            self.status_label.setText(f"Cell {self.cell_index+1} FAIL - Values out of range")
            QMessageBox.critical(self, "Test FAIL", f"Cell {self.cell_index+1} failed. Test stopped.")
            self.test_stopped = True
            self.finish_test()
            # 直接停止，不再继续

    def finish_test(self):
        """测试完成（所有电芯PASS或提前停止）"""
        self.test_running = False
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.progress.setValue(self.cell_index if not self.test_stopped else self.cell_index+1)

        # 保存结果到 result.csv
        try:
            now = datetime.now()
            date_str = now.strftime("%Y-%m-%d")
            time_str = now.strftime("%H:%M:%S")
            result_str = str(self.results)  # list 转为字符串存储

            row = {
                'date': date_str,
                'time': time_str,
                'part_id': self.part_data['part_id'],
                'serial_number': self.serial_number,
                'employee_id': self.employee_id,
                'voltage_upper': self.part_data['voltage_upper'],
                'voltage_lower': self.part_data['voltage_lower'],
                'resistance_upper': self.part_data['resistance_upper'],
                'resistance_lower': self.part_data['resistance_lower'],
                'duration': self.part_data['duration'],
                'result': result_str
            }

            # 写入CSV（如果文件不存在则写入表头）
            try:
                with open(RESULT_CSV, 'r') as f:
                    pass
                file_exists = True
            except FileNotFoundError:
                file_exists = False

            with open(RESULT_CSV, 'a', newline='') as f:
                writer = csv.DictWriter(f, fieldnames=RESULT_HEADER)
                if not file_exists:
                    writer.writeheader()
                writer.writerow(row)
            self.status_label.setText(f"Test completed. Results saved to {RESULT_CSV}")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to save results: {e}")

    def on_stop(self, reason=None):
        if self.test_running:
            self.test_running = False
            self.test_stopped = True
            self.start_btn.setEnabled(True)
            self.stop_btn.setEnabled(False)
            msg = "Test stopped by user." if reason is None else reason
            self.status_label.setText(msg)
            QMessageBox.information(self, "Stopped", msg)


# =========================== 启动程序 ===========================
if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())