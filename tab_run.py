# tab_run.py
import datetime
import logging
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                             QGroupBox, QLabel, QLineEdit, QComboBox,
                             QPushButton, QMessageBox, QFrame)
from PyQt5.QtCore import QTimer, pyqtSignal, Qt

from database import (fetch_active_employees, check_unit_exists,
                      check_unit_passed, save_result)

logger = logging.getLogger(__name__)

class RefreshableComboBox(QComboBox):
    """A ComboBox that automatically refreshes its options when clicked."""
    def __init__(self, refresh_func=None, parent=None):
        super().__init__(parent)
        self._refresh_func = refresh_func

    def showPopup(self):
        if self._refresh_func is not None:
            self._refresh_func()
        super().showPopup()


class RunTab(QWidget):
    """Visual Inspection Run Tab."""

    # Define log signal, received by the main window
    log_signal = pyqtSignal(str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.employee_map = {}  # {display text: employee ID}
        self.init_ui()

        # Timer to update the timestamp
        self.timer = QTimer()
        self.timer.timeout.connect(self.update_timestamp)
        self.timer.start(1000)
        self.update_timestamp()  # Update immediately once

        # Initial load of employees
        self.load_employees()

    def init_ui(self):
        main_layout = QVBoxLayout()

        # ---- Top Panel: Input Area ----
        top_group = QGroupBox("Inspection Data")
        form_layout = QFormLayout()
        form_layout.setVerticalSpacing(10)
        form_layout.setContentsMargins(20, 10, 20, 10)
        top_group.setLayout(form_layout)

        # Serial Number
        self.serial_edit = QLineEdit()
        form_layout.addRow("Serial Number:", self.serial_edit)

        # Employee (using a refreshable combo box)
        self.employee_combo = RefreshableComboBox(refresh_func=self.load_employees)
        self.employee_combo.setEditable(False)
        form_layout.addRow("Employee:", self.employee_combo)

        # Timestamp (read-only)
        self.timestamp_edit = QLineEdit()
        self.timestamp_edit.setReadOnly(True)
        form_layout.addRow("Timestamp:", self.timestamp_edit)

        top_group.setLayout(form_layout)
        main_layout.addWidget(top_group, 0)

        # ---- Bottom Panel: Camera Placeholder + Buttons ----
        bottom_group = QGroupBox("Camera Preview")
        bottom_layout = QVBoxLayout()

        # Camera placeholder area (a framed QFrame)
        self.camera_frame = QFrame()
        self.camera_frame.setFrameShape(QFrame.StyledPanel)
        self.camera_frame.setFrameShadow(QFrame.Sunken)
        self.camera_frame.setMinimumHeight(250)
        # Place a label in the middle of the frame
        camera_label = QLabel("Camera Preview Placeholder")
        camera_label.setAlignment(Qt.AlignCenter)
        camera_label.setStyleSheet("font-size: 16pt; color: gray;")
        # Use a layout to center the label
        frame_layout = QVBoxLayout(self.camera_frame)
        frame_layout.addWidget(camera_label)
        bottom_layout.addWidget(self.camera_frame)

        # Button row
        btn_layout = QHBoxLayout()
        self.pass_btn = QPushButton("PASS")
        self.pass_btn.clicked.connect(lambda: self.on_button("Pass"))
        self.fail_btn = QPushButton("FAIL")
        self.fail_btn.clicked.connect(lambda: self.on_button("Fail"))
        btn_layout.addStretch()

        pass_btn_style = """
                    QPushButton {
                        height: 80px;
                        font-size: 28pt;
                        font-weight: bold;
                        color: Black;
                        border: 2px solid Black;
                        border-radius: 8px;
                        padding: 10px 0;
                        background-color: #dfffdf;
                    }
                """
        fail_btn_style = """
                    QPushButton {
                        height: 80px;
                        font-size: 28pt;
                        font-weight: bold;
                        color: Black;
                        border: 2px solid Black;
                        border-radius: 8px;
                        padding: 10px 0;
                        background-color: #ffdfdf;
                    }
                """
        self.pass_btn.setStyleSheet(pass_btn_style)
        self.fail_btn.setStyleSheet(fail_btn_style)

        btn_layout.addWidget(self.pass_btn, 1)
        btn_layout.addWidget(self.fail_btn, 1)
        btn_layout.setSpacing(10)
        btn_layout.addStretch()
        bottom_layout.addLayout(btn_layout)

        bottom_group.setLayout(bottom_layout)
        main_layout.addWidget(bottom_group, 1)

        self.setLayout(main_layout)

    # -------------------- Load Employees --------------------
    def load_employees(self):
        """Load the list of employees from the database and update the combo box options."""
        try:
            rows = fetch_active_employees()
            current_selection = self.employee_combo.currentText()
            self.employee_combo.clear()
            self.employee_map.clear()
            display_list = []
            for emp_id, name in rows:
                display = name   # Only display the name, can be changed to name (ID) if needed
                self.employee_map[display] = emp_id
                display_list.append(display)
            self.employee_combo.addItems(display_list)

            # Restore the previously selected item (if it still exists)
            if current_selection and current_selection in display_list:
                self.employee_combo.setCurrentText(current_selection)
            elif display_list:
                self.employee_combo.setCurrentIndex(0)
            else:
                self.employee_combo.setCurrentText("")
                self.log_signal.emit("Warning", "No employees found", "PC_Access=True")
        except Exception as e:
            error_msg = f"Failed to load employee list: {e}"
            self.log_signal.emit("Error", "Employee load error", error_msg)
            QMessageBox.critical(self, "Error", error_msg)

    # -------------------- Update Timestamp --------------------
    def update_timestamp(self):
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.timestamp_edit.setText(now)

    # -------------------- Pass Button Logic --------------------
    def on_button(self, result):
        serial = self.serial_edit.text().strip()
        if not serial:
            QMessageBox.warning(self, "Warning", "Please enter the Serial Number.")
            self.log_signal.emit("User action", "Pass rejected", "No Serial Number entered.")
            return

        # 1. Check if the Serial Number exists
        try:
            if not check_unit_exists(serial):
                msg = f"Serial number does not exist: {serial}."
                QMessageBox.warning(self, "Warning", msg)
                self.log_signal.emit("Pass rejected", "Unit not found", serial)
                return
        except Exception as e:
            error_msg = f"Failed to check if Serial number exists: {e}"
            self.log_signal.emit("Error", "Database error", error_msg)
            QMessageBox.critical(self, "Database Error", error_msg)
            return

        # 2. Check if it has already passed
        try:
            if check_unit_passed(serial):
                msg = f"Serial number has already passed the Polarity Check: {serial}"
                QMessageBox.information(self, "Info", msg)
                self.log_signal.emit("Pass rejected", "Already passed", serial)
                return
        except Exception as e:
            error_msg = f"Failed to check Pass record: {e}"
            self.log_signal.emit("Error", "Database error", error_msg)
            QMessageBox.critical(self, "Database Error", error_msg)
            return

        # 3. Get employee information
        selected = self.employee_combo.currentText()
        if not selected:
            QMessageBox.warning(self, "Warning", "Please select an employee.")
            self.log_signal.emit("Pass rejected", "No employee selected", "")
            return

        employee_id = self.employee_map.get(selected)
        if employee_id is None:
            error_msg = "Invalid employee selection, please select another employee."
            QMessageBox.critical(self, "Error", error_msg)
            self.log_signal.emit("Error", "Invalid employee", selected)
            return

        check_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # 4. Save the result to the database
        try:
            save_result(employee_id, serial, check_time, result)
            success_msg = f"{result} record saved: Employee ID={employee_id}, Serial Number={serial}, Time={check_time}"
            self.log_signal.emit("Pass saved", success_msg, "")
            self.serial_edit.clear()
            QMessageBox.information(self, "Success", f"Record saved.")
        except Exception as e:
            error_msg = f"Failed to save Pass record: {e}"
            self.log_signal.emit("Error", "Save failed", error_msg)
            QMessageBox.critical(self, "Database Error", error_msg)
