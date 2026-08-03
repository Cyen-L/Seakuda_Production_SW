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

        # Initialize the bottom panel for test control and live readings
        bottom_group = QGroupBox("Test Control")
        bottom_layout = QVBoxLayout()

        # Create a horizontal layout for the Start and Stop buttons
        btn_layout = QHBoxLayout()

        # Create Start and Stop buttons and connect them to their respective event handlers
        self.start_btn = QPushButton("Start")
        self.start_btn.clicked.connect(self.on_start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.on_stop)

        # Disable the Stop button initially, as no test is running at the start
        self.stop_btn.setEnabled(False)

        # Add the Start and Stop buttons to the button layout, along with a stretch to push them to the left
        btn_layout.addWidget(self.start_btn)
        btn_layout.addWidget(self.stop_btn)
        btn_layout.addStretch()
        bottom_layout.addLayout(btn_layout)

        # Create a group box for live readings, including status, voltage, resistance, and remaining count displays
        live_group = QGroupBox("Live Readings")
        live_layout = QHBoxLayout()

        # Create a label to display the current status of the test (e.g., Ready, Testing, PASS, FAIL)
        self.status_big_label = QLabel("Ready")
        self.status_big_label.setStyleSheet("font-size: 16pt; font-weight: bold; color: gray;")
        live_layout.addWidget(self.status_big_label)

        # Add a stretch to push the status label to the left and the voltage/resistance displays to the right
        live_layout.addStretch()

        # Create a label to display the current voltage reading, with a larger font size and blue color for emphasis
        self.voltage_display = QLabel("0.000 V")
        self.voltage_display.setStyleSheet("font-size: 18pt; font-weight: bold; color: blue;")
        live_layout.addWidget(self.voltage_display)

        # Create a label to display the current resistance reading, with a larger font size and red color for emphasis
        self.resistance_display = QLabel("0.000 Ω")
        self.resistance_display.setStyleSheet("font-size: 18pt; font-weight: bold; color: red;")
        live_layout.addWidget(self.resistance_display)

        # Create a label to display the remaining count, placed to the right of the resistance display
        self.remaining_label = QLabel("Remaining: 0")
        self.remaining_label.setStyleSheet("font-size: 16pt; font-weight: bold; color: purple;")
        live_layout.addWidget(self.remaining_label)

        # Set the layout for the live readings group box and add it to the bottom layout
        live_group.setLayout(live_layout)
        bottom_layout.addWidget(live_group)

        # Create a scroll area to hold the progress bars for each cell being tested, allowing for scrolling if there are many cells
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        # Create a widget and layout to hold the progress bars, and set it as the widget for the scroll area
        self.scroll_widget = QWidget()
        self.scroll_layout = QGridLayout(self.scroll_widget)
        self.scroll_layout.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.scroll_layout.setSpacing(10)
        self.scroll_layout.setColumnStretch(14, 1)
        self.scroll_area.setWidget(self.scroll_widget)
        bottom_layout.addWidget(self.scroll_area)

        # Set the layout for the bottom group box and add it to the main layout
        bottom_group.setLayout(bottom_layout)
        layout.addWidget(bottom_group)
        self.setLayout(layout)

    def load_part_ids(self):
        """
        * Loads part IDs from the parts.csv file and updates the part ID combo box with the available options
        * If no part IDs are found, the combo box will be cleared and no items will be added.
        """

        # Load part IDs from the parts.csv file using the get_all_part_ids function
        part_ids = get_all_part_ids()

        # Clear the existing items in the part ID combo box and add the loaded part IDs as new items
        self.part_combo.clear()
        self.part_combo.addItems(part_ids)

        # Set the current index of the combo box to the first item if part IDs are available
        if part_ids:
            self.part_combo.setCurrentIndex(0)

    def get_work_order(self):
        """
        Retrieves the work orders from the work_order.csv file as a dictionary
        """

        # Returns a dictionary where the keys are work order IDs and the values are the remaining counts.
        return {wo: cnt for wo, cnt in load_work_orders()}
    
    def load_work_orders(self):
        """
        Loads work orders from the work_order.csv file and updates the work order combo box with the available options.
        """

        # Retrieve the work orders as a dictionary where the keys are work order IDs and the values are the remaining counts.
        orders = self.get_work_order()

        # Store the currently selected work order text to attempt to preserve the selection after reloading
        current_text = self.work_order_combo.currentText()

        # Clear the existing items in the work order combo box
        self.work_order_combo.clear()

        # Add the work orders to the combo box, displaying the work order ID along with its remaining count in parentheses
        if orders:
            for wo, cnt in orders.items():
                self.work_order_combo.addItem(f"{wo} ({cnt})", wo)

            # Attempt to restore the previously selected work order if it still exists in the updated list
            index = self.work_order_combo.findData(current_text) if current_text else -1
            if index >= 0:
                self.work_order_combo.setCurrentIndex(index)
            else:
                self.work_order_combo.setCurrentIndex(0)

        # If no work orders are available, add a placeholder item to indicate this to the user
        else:
            self.work_order_combo.addItem("No orders available")

        # Call the on_work_order_changed method to update the remaining count display based on the newly loaded work orders
        self.on_work_order_changed()

    def on_work_order_changed(self):
        """
        Updates the remaining count display when the selected work order changes
        """

        # Update the remaining count display if a test is not currently running
        if not self.test_running:
            wo_id = self.work_order_combo.currentData()
            orders = self.get_work_order()
            if wo_id and wo_id in orders:
                self.remaining_label.setText(f"Remaining: {orders[wo_id]}")
            else:
                self.remaining_label.setText("Remaining: 0")

    def update_time_display(self):
        """
        Updates the time display with the current date and time
        """

        # Retrieve the current date and time using QDateTime
        now = QDateTime.currentDateTime()

        # Format it as a string to display in the time display field
        self.time_display.setText(now.toString("yyyy-MM-dd HH:mm:ss"))

    def update_status(self, connected, msg):
        """
        Updates the connection status and displays a message if the connection is lost.
        """

        # Update the connection status
        self.connected = connected

        # Display a message if the connection is lost.
        if not connected and self.test_running:
            self.on_stop("Connection lost")
            QMessageBox.critical(self, "Error", "Connection lost. Test stopped.")

        # Update the status label to reflect the current connection status, changing its color accordingly.
        if connected:
            self.set_status("Connected", "green")
        else:
            self.set_status("Disconnected", "gray")
            self.voltage_display.setText("0.000 V")
            self.resistance_display.setText("0.000 Ω")

    def update_data(self, voltage, resistance):
        """
        Updates the current voltage and resistance readings, and updates the display accordingly.
        """

        # Retrieve the current voltage and resistance readings and update the display accordingly.
        self.current_voltage = voltage
        self.current_resistance = resistance

        # Handle cases where the readings are extremely high, indicating no signal, and update the display accordingly.
        if abs(voltage) > 1e10 or abs(resistance) > 1e10:
            self.voltage_display.setText("NO SIGNAL")
            self.resistance_display.setText("NO SIGNAL")
        else:
            self.voltage_display.setText(f"{voltage:.4f} V")
            self.resistance_display.setText(f"{resistance:.4f} Ω")

        # Evaluate the current cell if a test is running
        if self.test_running:
            self.evaluate_cell(voltage, resistance)

    def is_no_battery(self, voltage, resistance):
        """
        Determines if the readings indicate that no battery is present based on extreme values or very low readings
        """

        # Return True if the readings indicate that no battery is present based on extreme values
        if abs(voltage) > 1e10 or abs(resistance) > 1e10:
            return True
        if abs(voltage) < 0.5 and abs(resistance) < 0.05:
            return True

        # Otherwise, return False to indicate that a battery is likely present
        return False

    def set_status(self, text, color="black"):
        """
        Updates the status label with the provided text and color.
        """

        # Set the text and color of the status label to reflect the current status of the test or connection.
        self.status_big_label.setText(text)
        self.status_big_label.setStyleSheet(f"font-size: 16pt; font-weight: bold; color: {color};")

    def on_start(self):
        """
        Handles the logic for starting a test, including validating inputs, loading part parameters, and initializing test state.
        """

        # Retrieve the current work orders
        orders = self.get_work_order()

        # Validate that the device is connected and that a test is not already running before proceeding to start a new test.
        if not self.connected:
            self.activity_occurred.emit("Test start rejected", "Device is not connected.")
            QMessageBox.warning(self, "Warning", "Not connected to device.")
            return
        if self.test_running:
            return

        # Retrieve the serial number, employee ID, and selected work order ID from the input fields.
        self.serial_number = self.serial_edit.text().strip()
        self.employee_id = self.employee_edit.text().strip()
        self.work_order_id = self.work_order_combo.currentData()

        # Validate that a valid work order is selected before proceeding to start the test.
        if not self.work_order_id:
            self.activity_occurred.emit("Test start rejected", "No valid work order selected.")
            QMessageBox.warning(self, "Warning", "Please select a valid Work Order.")
            return
        
        # Validate that the selected work order exists in the loaded work orders before proceeding to start the test.
        if self.work_order_id not in orders:
            self.activity_occurred.emit("Test start rejected", "Selected work order was not found.")
            QMessageBox.warning(self, "Warning", "Work order not found in list.")
            return

        # Update the remaining count display for the selected work order
        self.remaining_label.setText(f"Remaining: {orders[self.work_order_id]}")

        # Retrieve the selected part ID from the part combo box and validate that all required fields are filled before starting the test.
        self.part_id = self.part_combo.currentText().strip()
        if not self.serial_number or not self.employee_id or not self.part_id:
            self.activity_occurred.emit("Test start rejected", "Serial number, employee ID, or part ID is missing.")
            QMessageBox.warning(self, "Warning", "Please fill all fields.")
            return

        # Load the part parameters for the selected part ID and validate that they were successfully loaded before starting the test.
        self.part_data = load_part_params(self.part_id)
        if self.part_data is None:
            self.activity_occurred.emit("Test start rejected", f"Part ID {self.part_id} was not found.")
            QMessageBox.warning(self, "Warning", f"Part ID {self.part_id} not found in parts.csv.")
            return

        # Initialize test state variables for the new test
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

        # Disable the work order combo box to prevent changes during the test
        self.work_order_combo.setEnabled(False)

        # Disable the Start button and enable the Stop button to reflect the current test state
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)

        # Create progress bars for each cell and start the first cell test
        self.create_progress_bars()
        self.start_next_cell()

        # Emit a signal to indicate that the test has started, including relevant information such as part ID, serial number, employee ID, work order ID, and total cell count.
        self.activity_occurred.emit(
            "Test started",
            f"Part: {self.part_id}; Serial: {self.serial_number}; Employee: {self.employee_id}; "
            f"Work order: {self.work_order_id}; Cells: {self.total_cells}"
        )

    def create_progress_bars(self):
        """
        Creates and initializes progress bars for each cell in the test, arranging them in a grid layout
        """

        # Loop through existing progress bars and remove them before creating new ones to ensure that the display is updated correctly for the new test.
        for bar in self.progress_bars:
            self.scroll_layout.removeWidget(bar)
            bar.deleteLater()
        self.progress_bars.clear()

        # Create and initialize progress bars for each cell in the test, arranging them in a grid layout with 14 columns.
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
        """
        Updates the progress bar for a specific cell based on its index, status, and value.
        """

        # Check if the index is valid before attempting to update the progress bar to avoid index errors.
        if index >= len(self.progress_bars):
            return

        # Retrieve the progress bar for the specified cell index and update its value, format, and color based on the provided status.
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

        # Update the progress bar to reflect the changes made to its value, format, and color.
        bar.update()

    def start_next_cell(self):
        """
        Starts the test for the next cell in the sequence.
        """

        # Finish the test if all cells have been tested
        if self.cell_index >= self.total_cells:
            self.finish_test(all_passed=True)
            return

        # If there are more cells to test, reset the relevant state variables and update the status and progress bar for the next cell.
        self.record_pass_timer = 0.0
        self.record_in_range = False
        self.waiting_for_battery_removal = False
        self.set_status(f"Cell {self.cell_index+1}/{self.total_cells} - Place battery", "orange")
        self.update_progress_bar(self.cell_index, 'waiting', 0)

    def evaluate_cell(self, voltage, resistance):
        """
        Evaluates the current cell's voltage and resistance readings to determine if they are within the acceptable range and updates the test state accordingly.
        """

        # Verify if a test is currently running before evaluating the cell's readings
        if not self.test_running:
            return

        # Retrieve the threshold values for voltage and resistance and check if the current readings are within the acceptable range
        th = self.part_data
        in_range = (th['voltage_lower'] <= voltage <= th['voltage_upper']) and \
                   (th['resistance_lower'] <= resistance <= th['resistance_upper'])

        # Check if the readings indicate that no battery is present based on extreme values or very low readings
        no_battery = self.is_no_battery(voltage, resistance)

        # Check if the system is waiting for the battery to be removed before proceeding with the next cell test
        if self.waiting_for_battery_removal:

            # Reset the waiting flag and start the next cell test if no battery is detected, otherwise prompt the user to remove the battery
            if no_battery:
                self.waiting_for_battery_removal = False
                self.start_next_cell()
            else:
                self.set_status(f"Cell {self.cell_index+1} - Remove battery", "orange")
            return

        # Reset the record pass timer and update the status and progress bar if no battery is detected
        if no_battery:
            self.record_pass_timer = 0.0
            self.record_in_range = False
            self.set_status(f"Cell {self.cell_index+1} - Waiting for battery", "orange")
            self.update_progress_bar(self.cell_index, 'waiting', 0)
            self.voltage_within_duration = []
            self.resistance_within_duration = []
            return

        # Accumulate voltage and resistance readings if they are within the acceptable range
        if in_range:
            self.voltage_within_duration.append(voltage)
            self.resistance_within_duration.append(resistance)
            self.record_pass_timer += MEASURE_INTERVAL
            self.record_in_range = True

            # Update the progress bar and status to reflect the current test state
            progress = min(100, int((self.record_pass_timer / th['duration']) * 100))
            self.update_progress_bar(self.cell_index, 'testing', progress)
            self.set_status(f"Cell {self.cell_index+1} - Holding {self.record_pass_timer:.1f}s", "orange")

            # Calculate the average voltage and resistance over the duration and finalize the cell test if the required duration has been met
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

        # Reset the record pass timer and update the status and progress bar if the readings are out of range
        else:
            self.record_pass_timer = 0.0
            self.record_in_range = False
            self.set_status(f"Cell {self.cell_index+1} - Values out of range", "red")
            self.update_progress_bar(self.cell_index, 'waiting', 0)

    def finish_test(self, all_passed=False):
        """
        Finalizes the test, calculates statistics, saves results, and updates the UI accordingly.
        """

        # Finalize the test by stopping the test state, enabling/disabling buttons, and restoring the work order combo box
        self.test_running = False
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.work_order_combo.setEnabled(True)

        try:

            # Calculate statistics for voltage and resistance readings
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

            # Determine the final test result based on whether all cells passed and whether any variability thresholds were exceeded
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

            # Update the status message based on the final test result and whether all cells passed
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

            # Save the test results to the results.csv file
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

            # Update the work order to reflect the completed test and update the remaining count display
            update_work_order(self.work_order_id)

            # Retrieve the updated work orders and update the remaining count display for the current work order
            orders = self.get_work_order()
            remaining_count = orders.get(self.work_order_id, 0)
            self.remaining_label.setText(f"Remaining: {remaining_count}")
            self.activity_occurred.emit(
                "Test result saved",
                f"Result: {final_results}; Part: {self.part_id}; Serial: {self.serial_number}; "
                f"Work order: {self.work_order_id}; Remaining: {remaining_count}"
            )

            # Notify the user if the work order has been completed
            if remaining_count == 0:
                QMessageBox.information(self, "Work Order Completed", f"Work Order {self.work_order_id} has been completed!")

        # Handle any exceptions that occur during the test finalization process, including saving results and updating the work order, and notify the user of the error
        except Exception as e:
            self.activity_occurred.emit("Test result save failed", str(e))
            QMessageBox.critical(self, "Error", f"Failed to save results: {e}")

    def on_stop(self, reason=None):
        """
        Handles the logic for stopping a test, including updating the UI and emitting signals to indicate that the test has been stopped.
        """

        # Check if a test is currently running before proceeding to stop it
        if self.test_running:

            # Update the test state to indicate that the test is no longer running, enable/disable buttons accordingly, and restore the work order combo box
            self.test_running = False
            self.start_btn.setEnabled(True)
            self.stop_btn.setEnabled(False)
            self.work_order_combo.setEnabled(True)
            msg = "Test stopped by user." if reason is None else str(reason)
            self.set_status(msg, "red")
            self.activity_occurred.emit("Test stopped", msg)
            self.finish_test(all_passed=False)