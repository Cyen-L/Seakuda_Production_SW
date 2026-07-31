# Import libraries
import numpy as np
from collections import deque
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGroupBox,
                             QFormLayout, QLabel, QLineEdit)
from PyQt5.QtCore import Qt
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure

# Import local modules
from utils import MEASURE_INTERVAL, MAX_POINTS, CHART_DURATION

class MeasurementTab(QWidget):
    """
    Displays real-time voltage and resistance measurements, evaluates them against user-defined thresholds, and provides a live trend chart for visualization.
    """

    def __init__(self):
        super().__init__()

        # Initialize the serial connection status and measurement values
        self.connected = False
        self.current_voltage = 0.0
        self.current_resistance = 0.0
        self.voltage_history = deque(maxlen=MAX_POINTS)
        self.resistance_history = deque(maxlen=MAX_POINTS)

        # These values track how long the current reading remains within all limits.
        self.pass_timer = 0.0
        self.is_in_range = False
        self.last_result = "FAIL"

        # Initialize the user interface for the measurement tab
        self.init_ui()

    def init_ui(self):
        """
        Create threshold inputs, live result indicators, and the trend chart.
        """

        # Initialize the main layout for the measurement tab
        layout = QVBoxLayout()

        # Initialize the top group box for threshold settings and live readings
        top_group = QGroupBox("Thresholds & Real-time")
        top_layout = QHBoxLayout()

        # Initialize the left subgroup box for threshold settings, allowing users to set voltage and resistance limits and hold time.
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

        # Initialize the right subgroup box for live readings, displaying the most recent voltage, resistance, hold time, and result.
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

        # Set the layout for the top group box and add it to the main layout
        top_group.setLayout(top_layout)
        layout.addWidget(top_group)

        # Initialize the bottom group box for the 1-minute trend chart, displaying voltage and resistance over time.
        bottom_group = QGroupBox("1-Minute Trend")
        bottom_layout = QVBoxLayout()
        self.figure = Figure(figsize=(8, 3), dpi=100)
        self.canvas = FigureCanvas(self.figure)
        self.ax1 = self.figure.add_subplot(111)
        self.ax1.set_xlabel("Time (s)")
        self.ax1.set_ylabel("Voltage (V)", color='blue')
        self.ax2 = self.ax1.twinx()
        self.ax2.set_ylabel("Resistance (Ω)", color='red')

        # Keep the horizontal axis fixed from the oldest retained sample to now.
        self.ax1.set_xlim(-CHART_DURATION, 0)

        # Semi-transparent lines make overlapping voltage and resistance changes visible.
        self.line_v, = self.ax1.plot([], [], 'b-', alpha=0.5, label='Voltage')
        self.line_r, = self.ax2.plot([], [], 'r-', alpha=0.5, label='Resistance')
        self.ax1.legend(loc='upper left')
        self.ax2.legend(loc='upper right')
        self.ax1.grid(True)
        self.canvas.draw()

        # Add the trend chart canvas to the bottom layout and set the layout for the bottom group box
        bottom_layout.addWidget(self.canvas)
        bottom_group.setLayout(bottom_layout)

        # Add the top and bottom group boxes to the main layout and set their stretch factors for proper resizing
        layout.addWidget(bottom_group)
        layout.setStretchFactor(top_group, 3)
        layout.setStretchFactor(bottom_group, 7)

        # Set the main layout for the measurement tab to the constructed layout containing threshold settings, live readings, and the trend chart.
        self.setLayout(layout)

    def update_data(self, voltage, resistance):
        """
        Update the live readings and trend chart with new voltage and resistance measurements.
        """

        # Initialize a string to store the signal status
        signal_str = ""

        # Handle the case where the voltage or resistance readings are extremely high, indicating a "NO SIGNAL" condition.
        if abs(voltage) > 1e10 or abs(resistance) > 1e10:
            voltage = 0.0
            resistance = 0.0
            signal_str = "NO SIGNAL"

        # Update the current voltage and resistance values
        self.current_voltage = voltage
        self.current_resistance = resistance

        # Update the live readings displayed in the user interface, based on whether a "NO SIGNAL" condition is detected or not.
        if signal_str:
            self.voltage_val.setText(f"{voltage:.4f} V (NO SIGNAL)")
            self.resistance_val.setText(f"{resistance:.4f} Ω (NO SIGNAL)")
        else:
            self.voltage_val.setText(f"{voltage:.4f} V")
            self.resistance_val.setText(f"{resistance:.4f} Ω")

        # Append the new voltage and resistance measurements to their respective history deques for trend chart visualization.
        self.voltage_history.append(voltage)
        self.resistance_history.append(resistance)

        try:

            # Retrieve and convert the user-defined threshold values for voltage, resistance, and hold time from the input fields.
            v_low = float(self.voltage_lower.text())
            v_high = float(self.voltage_upper.text())
            r_high = float(self.resistance_upper.text())
            r_low = float(self.resistance_lower.text())
            duration = float(self.duration_edit.text())

        # Handle the case where the user-defined threshold values are invalid (e.g., non-numeric input) by returning early without updating the result or chart.
        except ValueError:
            return

        # Evaluate whether the current voltage and resistance readings are within the specified thresholds
        if signal_str:
            in_range = False
        else:
            in_range = (v_low <= voltage <= v_high) and (r_low <= resistance <= r_high)

        # If the readings are within range, increment the pass timer and update the result to "PASS" or "HOLDING" based on whether the hold time has been met. If the readings are out of range, reset the pass timer and update the result to "FAIL".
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

        # If the readings are out of range, reset the pass timer and update the result to "FAIL".
        else:
            self.pass_timer = 0.0
            self.is_in_range = False
            self.last_result = "FAIL"
            self.result_val.setText("FAIL")
            self.result_val.setStyleSheet("color: red; font-weight: bold; font-size: 16pt")

        # Update the hold time display
        self.hold_time_val.setText(f"{self.pass_timer:.1f} s")

        # Redraw the trend chart with the updated voltage and resistance history
        self.update_chart()

    def update_chart(self):
        """
        Redraw the dual-axis chart using the retained, normalized samples.
        """

        # If there are no voltage history samples, return early without updating the chart to avoid errors.
        if not self.voltage_history:
            return

        # Generate a time axis for the chart based on the number of retained samples and the measurement interval, and update the voltage and resistance line data for plotting.
        t = np.linspace(-len(self.voltage_history) * MEASURE_INTERVAL, 0, len(self.voltage_history))
        self.line_v.set_data(t, list(self.voltage_history))
        self.line_r.set_data(t, list(self.resistance_history))

        # Adjust the y-axis limits for both voltage and resistance based on the current data, ensuring that the chart scales appropriately to display the full range of measurements.
        self.ax1.relim()
        self.ax1.autoscale_view(scalex=False, scaley=True)
        self.ax2.relim()
        self.ax2.autoscale_view(scalex=False, scaley=True)

        # Redraw the canvas to reflect the updated chart data and axis limits
        self.canvas.draw_idle()

    def update_status(self, connected, msg):
        """
        Update the connection status and reset readings
        """

        # Retrieve the current connection status
        self.connected = connected

        # Reset the live readings and trend chart if the device is disconnected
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