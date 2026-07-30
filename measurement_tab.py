# measurement_tab.py
import numpy as np
from collections import deque
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGroupBox,
                             QFormLayout, QLabel, QLineEdit)
from PyQt5.QtCore import Qt
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from utils import MEASURE_INTERVAL, MAX_POINTS, CHART_DURATION


class MeasurementTab(QWidget):
    def __init__(self):
        super().__init__()
        self.connected = False
        self.current_voltage = 0.0
        self.current_resistance = 0.0
        self.voltage_history = deque(maxlen=MAX_POINTS)
        self.resistance_history = deque(maxlen=MAX_POINTS)

        # 计时相关
        self.pass_timer = 0.0
        self.is_in_range = False
        self.last_result = "FAIL"

        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout()

        # 上 panel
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

        # 下 panel 图表
        bottom_group = QGroupBox("1-Minute Trend")
        bottom_layout = QVBoxLayout()
        self.figure = Figure(figsize=(8, 3), dpi=100)
        self.canvas = FigureCanvas(self.figure)
        self.ax1 = self.figure.add_subplot(111)
        self.ax1.set_xlabel("Time (s)")
        self.ax1.set_ylabel("Voltage (V)", color='blue')
        self.ax2 = self.ax1.twinx()
        self.ax2.set_ylabel("Resistance (Ω)", color='red')

        # 固定 x 轴范围为 -60 到 0 秒
        self.ax1.set_xlim(-CHART_DURATION, 0)

        # 设置透明度 50% 避免重叠
        self.line_v, = self.ax1.plot([], [], 'b-', alpha=0.5, label='Voltage')
        self.line_r, = self.ax2.plot([], [], 'r-', alpha=0.5, label='Resistance')
        self.ax1.legend(loc='upper left')
        self.ax2.legend(loc='upper right')
        self.ax1.grid(True)
        self.canvas.draw()
        bottom_layout.addWidget(self.canvas)
        bottom_group.setLayout(bottom_layout)
        layout.addWidget(bottom_group)

        layout.setStretchFactor(top_group, 3)
        layout.setStretchFactor(bottom_group, 7)
        
        self.setLayout(layout)

    def update_data(self, voltage, resistance):
        """由主窗口调用，更新实时数据和判定"""
        # 检测异常值（设备无读数时返回 +1.0000e+20 之类超大值）
        if abs(voltage) > 1e10 or abs(resistance) > 1e10:
            voltage = 0.0
            resistance = 0.0
            signal_str = "NO SIGNAL"
        else:
            signal_str = ""

        self.current_voltage = voltage
        self.current_resistance = resistance

        if signal_str:
            self.voltage_val.setText(f"{voltage:.4f} V (NO SIGNAL)")
            self.resistance_val.setText(f"{resistance:.4f} Ω (NO SIGNAL)")
        else:
            self.voltage_val.setText(f"{voltage:.4f} V")
            self.resistance_val.setText(f"{resistance:.4f} Ω")

        self.voltage_history.append(voltage)
        self.resistance_history.append(resistance)

        try:
            v_high = float(self.voltage_upper.text())
            v_low = float(self.voltage_lower.text())
            r_high = float(self.resistance_upper.text())
            r_low = float(self.resistance_lower.text())
            duration = float(self.duration_edit.text())
        except ValueError:
            return

        if signal_str:
            in_range = False
        else:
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
        self.update_chart()

    def update_chart(self):
        if not self.voltage_history:
            return
        t = np.linspace(-len(self.voltage_history) * MEASURE_INTERVAL, 0, len(self.voltage_history))
        self.line_v.set_data(t, list(self.voltage_history))
        self.line_r.set_data(t, list(self.resistance_history))

        self.ax1.relim()
        self.ax1.autoscale_view(scalex=False, scaley=True)
        self.ax2.relim()
        self.ax2.autoscale_view(scalex=False, scaley=True)

        self.canvas.draw_idle()

    def update_status(self, connected, msg):
        self.connected = connected
        if not connected:
            self.voltage_val.setText("0.000 V")
            self.resistance_val.setText("0.000 Ω")
            self.hold_time_val.setText("0.0 s")
            self.result_val.setText("DISCONNECTED")
            self.result_val.setStyleSheet("color: gray; font-weight: bold; font-size: 16pt")
            self.voltage_history.clear()
            self.resistance_history.clear()
            self.pass_timer = 0.0
            self.update_chart()