# tab_run.py
import datetime
import logging

from PyQt5.QtCore import QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QImage, QPixmap
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                             QGroupBox, QLabel, QLineEdit, QComboBox,
                             QPushButton, QMessageBox, QFrame, QSizePolicy)

import config
from hold_timer import HoldTimer

logger = logging.getLogger(__name__)

DEFAULT_HOLD_SECONDS = 3.0
DEFAULT_CAMERA_INDEX = 1

# Camera preview border colours.
BORDER_IDLE = "3px solid #bdbdbd"
BORDER_RED = "6px solid #e53935"      # wrong layout, or not a full pack
BORDER_YELLOW = "6px solid #f9a825"   # layout OK, still counting
BORDER_GREEN = "6px solid #2e7d32"    # hold time reached / forced pass

class RefreshableComboBox(QComboBox):
    """A ComboBox that automatically refreshes its options when clicked."""
    def __init__(self, refresh_func=None, parent=None):
        super().__init__(parent)
        self._refresh_func = refresh_func

    def showPopup(self):
        if self._refresh_func is not None:
            self._refresh_func()
        super().showPopup()


class StartButton(QPushButton):
    """START button that also reports double clicks, used to force a pass."""

    double_clicked = pyqtSignal()

    def mouseDoubleClickEvent(self, event):
        # Deliberately do NOT call super(): QAbstractButton would turn the
        # second press into yet another "clicked" signal.
        self.double_clicked.emit()
        event.accept()


class RunTab(QWidget):
    """
    Visual Inspection Run Tab.

    The model named in config.ini is loaded and applied to every camera frame
    as soon as the app starts. The operator scans the two serial numbers and
    starts a run; once the detection stays OK for `hold_seconds`, the run is
    recorded as PASS. A double click on START during a run forces the pass.
    """

    # Define log signal, received by the main window
    log_signal = pyqtSignal(str, str, str)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.employee_map = {}  # {display text: employee ID}

        self.camera_worker = None
        self.model_path = None
        self.detection_ready = False
        self.run_active = False
        self.run_serials = ()
        self.run_employee_id = None
        self.hold_timer = HoldTimer(self._hold_seconds())

        self.init_ui()
        self.start_camera()

        # Timer to update the timestamp
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_timestamp)
        self.timer.start(1000)
        self.update_timestamp()

        self._update_buttons()
        self.serial1_edit.setFocus()

    # -------------------- UI --------------------
    def init_ui(self):
        main_layout = QVBoxLayout()

        # ---- Top Panel: Input Area ----
        top_group = QGroupBox("Inspection Data")
        form_layout = QFormLayout()
        form_layout.setVerticalSpacing(10)
        form_layout.setContentsMargins(20, 10, 20, 10)

        # Serial Numbers: Enter moves on to the next box / starts the run
        self.serial1_edit = QLineEdit()
        self.serial1_edit.returnPressed.connect(self.on_serial1_enter)
        form_layout.addRow("Serial Number 1:", self.serial1_edit)
        self.serial2_edit = QLineEdit()
        self.serial2_edit.returnPressed.connect(self.on_start)
        form_layout.addRow("Serial Number 2:", self.serial2_edit)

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

        # ---- Bottom Panel: rectangular image on the left, buttons on the right ----
        bottom_group = QGroupBox("Camera Preview")
        bottom_layout = QHBoxLayout()

        # Left: the rectangular camera image, with the status line beneath it.
        left_layout = QVBoxLayout()
        self.camera_frame = QFrame()
        self.camera_frame.setObjectName("cameraFrame")
        self.camera_frame.setFrameShape(QFrame.StyledPanel)
        self.camera_frame.setFrameShadow(QFrame.Sunken)
        self.camera_frame.setMinimumHeight(250)
        self.preview_label = QLabel("Starting camera...")
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setStyleSheet("font-size: 16pt; color: gray;")
        self.preview_label.setMinimumSize(1, 1)
        self.preview_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        frame_layout = QVBoxLayout(self.camera_frame)
        frame_layout.addWidget(self.preview_label)
        left_layout.addWidget(self.camera_frame, 1)

        self.status_label = QLabel("Status: idle")
        self.status_label.setStyleSheet("font-size: 12pt;")
        self.status_label.setMinimumHeight(24)
        left_layout.addWidget(self.status_label, 0)

        bottom_layout.addLayout(left_layout, 1)

        # Right: START above STOP, each taking half of the column height.
        self.start_btn = StartButton("START")
        self.start_btn.setToolTip("Double-click during a run to force the pass")
        self.start_btn.clicked.connect(self.on_start)
        self.start_btn.double_clicked.connect(self.on_force_pass)
        self.stop_btn = QPushButton("STOP")
        self.stop_btn.setToolTip("Cancel the current run")
        self.stop_btn.clicked.connect(self.on_stop)

        start_btn_style = """
                    QPushButton {
                        font-size: 28pt;
                        font-weight: bold;
                        color: Black;
                        border: 2px solid Black;
                        border-radius: 8px;
                        padding: 10px 0;
                        background-color: #dfffdf;
                    }
                    QPushButton:disabled { background-color: #f0f0f0; color: gray; }
                """
        stop_btn_style = """
                    QPushButton {
                        font-size: 28pt;
                        font-weight: bold;
                        color: Black;
                        border: 2px solid Black;
                        border-radius: 8px;
                        padding: 10px 0;
                        background-color: #ffdfdf;
                    }
                    QPushButton:disabled { background-color: #f0f0f0; color: gray; }
                """
        self.start_btn.setStyleSheet(start_btn_style)
        self.stop_btn.setStyleSheet(stop_btn_style)
        for button in (self.start_btn, self.stop_btn):
            button.setMinimumHeight(80)
            button.setFixedWidth(240)
            # A QPushButton is Fixed vertically by default, which would pin both
            # buttons at their minimum height instead of splitting the column.
            button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)

        right_layout = QVBoxLayout()
        right_layout.addWidget(self.start_btn, 1)
        right_layout.addWidget(self.stop_btn, 1)
        right_layout.setSpacing(10)
        bottom_layout.addLayout(right_layout, 0)

        bottom_layout.setSpacing(10)

        bottom_group.setLayout(bottom_layout)
        main_layout.addWidget(bottom_group, 1)

        self.setLayout(main_layout)
        self._set_border(BORDER_IDLE)

    def _set_border(self, style):
        """Colour the Camera Preview border; the dark background letterboxes the image."""
        self.camera_frame.setStyleSheet(
            f"#cameraFrame {{ border: {style}; background-color: #202020; }}")

    # -------------------- Camera / detection --------------------
    def start_camera(self):
        """Load the configured model and start the background camera thread."""
        try:
            from camera import CameraWorker
        except Exception as e:
            self.detection_ready = False
            self.preview_label.setText("Detection unavailable\n"
                                       "(missing numpy / opencv-python / ultralytics)")
            self.log_signal.emit("Error", "Detection unavailable", str(e))
            return

        self.model_path = config.model_path()
        if self.model_path is None:
            self.detection_ready = False
            self.preview_label.setText("No model configured in config.ini\n"
                                       "[detection]\nweight = <file>.pt")
            self.log_signal.emit("Error", "No model configured", config.CONFIG_FILE)
            return
        if not self.model_path.is_file():
            self.detection_ready = False
            self.preview_label.setText(f"Model file not found:\n{self.model_path}")
            self.log_signal.emit("Error", "Model not found", str(self.model_path))
            return

        self.camera_worker = CameraWorker(self._camera_index(), str(self.model_path), self)
        self.camera_worker.frame_ready.connect(self.on_frame)
        self.camera_worker.status_ready.connect(self.on_status)
        self.camera_worker.error.connect(self.on_camera_error)
        self.camera_worker.start()
        self.detection_ready = True
        self.log_signal.emit("Application", "Model loaded", str(self.model_path))

    def shutdown(self):
        """Stop the camera thread so the program can exit cleanly."""
        if self.camera_worker is not None:
            self.camera_worker.stop()
            self.camera_worker.wait(3000)
            self.camera_worker = None

    def on_frame(self, frame):
        height, width = frame.shape[:2]
        fmt = getattr(QImage, "Format_BGR888", None)
        if fmt is not None:
            image = QImage(frame.data, width, height, 3 * width, fmt)
        else:
            image = QImage(frame.data, width, height, 3 * width, QImage.Format_RGB888).rgbSwapped()
        pixmap = QPixmap.fromImage(image)
        self.preview_label.setPixmap(pixmap.scaled(self.preview_label.size(),
                                                   Qt.KeepAspectRatio,
                                                   Qt.SmoothTransformation))

    def on_status(self, status, is_ok):
        if not self.run_active:
            self.status_label.setText(f"Status: {status}")
            return

        if self.hold_timer.update(is_ok):
            self._set_border(BORDER_GREEN)
            self.finish_pass(force=False)
            return

        self._set_border(BORDER_YELLOW if is_ok else BORDER_RED)
        self.status_label.setText(
            f"Status: {status}    hold {self.hold_timer.elapsed:.1f}/"
            f"{self.hold_timer.hold_seconds:.1f} s")

    def on_camera_error(self, message):
        self.log_signal.emit("Error", "Camera error", message)
        self.preview_label.setPixmap(QPixmap())
        self.preview_label.setText(message)

    # -------------------- Load Employees --------------------
    def load_employees(self):
        """Load employees from the database, or from the local cache when offline."""
        try:
            rows = self.store.fetch_employees()
        except Exception as e:
            error_msg = f"Failed to load employee list: {e}"
            self.log_signal.emit("Error", "Employee load error", error_msg)
            QMessageBox.critical(self, "Error", error_msg)
            return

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
            source = "pc_access=True" if self.store.online else "employee.csv"
            self.log_signal.emit("Warning", "No employees found", source)

    # -------------------- Update Timestamp --------------------
    def update_timestamp(self):
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.timestamp_edit.setText(now)

    # -------------------- Run control --------------------
    def on_serial1_enter(self):
        """Enter in the first box moves the cursor to the second one."""
        self.serial2_edit.setFocus()

    def on_start(self):
        if self.run_active:
            return

        serial1 = self.serial1_edit.text().strip()
        serial2 = self.serial2_edit.text().strip()
        if not serial1 or not serial2:
            QMessageBox.warning(self, "Warning", "Please enter both Serial Numbers.")
            self.log_signal.emit("Start rejected", "Missing serial number", f"{serial1} / {serial2}")
            return
        if serial1 == serial2:
            QMessageBox.warning(self, "Warning", "The two Serial Numbers must be different.")
            self.log_signal.emit("Start rejected", "Duplicate serial number", serial1)
            return
        if not self.employee_combo.currentText():
            QMessageBox.warning(self, "Warning", "Please select an employee.")
            self.log_signal.emit("Start rejected", "No employee selected", "")
            return
        if not self.detection_ready or self.camera_worker is None:
            QMessageBox.warning(self, "Warning", "Detection is not available.")
            self.log_signal.emit("Start rejected", "Detection unavailable", "")
            return

        # Validate both serial numbers (skipped while offline)
        for serial in (serial1, serial2):
            try:
                if not self.store.unit_exists(serial):
                    QMessageBox.warning(self, "Warning", f"Serial number does not exist: {serial}")
                    self.log_signal.emit("Start rejected", "Unit not found", serial)
                    return
                if not self.store.unit_product_ok(serial):
                    QMessageBox.warning(
                        self, "Warning",
                        f"Wrong product code for this Serial Number: {serial} "
                        f"(expected {config.EXPECTED_PRODUCT_ID})")
                    self.log_signal.emit("Start rejected", "Wrong product code", serial)
                    return
                if not self.store.unit_has_bs_result(serial):
                    QMessageBox.warning(self, "Warning",
                                        f"No BS result for this Serial Number: {serial}")
                    self.log_signal.emit("Start rejected", "No BS result", serial)
                    return
                if self.store.unit_passed(serial):
                    QMessageBox.information(self, "Info",
                                            f"Serial number has already passed: {serial}")
                    self.log_signal.emit("Start rejected", "Already passed", serial)
                    return
            except Exception as e:
                error_msg = f"Failed to check Serial Number: {e}"
                self.log_signal.emit("Error", "Database error", error_msg)
                QMessageBox.critical(self, "Database Error", error_msg)
                return

        self.run_serials = (serial1, serial2)
        self.run_employee_id = self.employee_map.get(self.employee_combo.currentText())
        self.hold_timer = HoldTimer(self._hold_seconds())
        self.run_active = True
        self._set_border(BORDER_IDLE)
        self._update_buttons()
        self.log_signal.emit("User action", "Start", f"{serial1}, {serial2}")

    def on_stop(self):
        """Cancel the current run without recording anything."""
        if not self.run_active:
            return
        serials = self.run_serials
        self.run_active = False
        self.run_serials = ()
        self.run_employee_id = None
        self.hold_timer.reset()
        self._set_border(BORDER_IDLE)
        self.status_label.setText("Status: run cancelled")
        self.log_signal.emit("User action", "Stop", f"{serials}")
        self._update_buttons()

    def on_force_pass(self):
        """Double-clicking START while a run is counting forces the pass."""
        if not self.run_active:
            return
        self._set_border(BORDER_GREEN)
        self.finish_pass(force=True)

    def finish_pass(self, force):
        """Record the run for both serial numbers, then reset for the next one."""
        serials = self.run_serials
        employee_id = self.run_employee_id
        self.run_active = False
        check_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        image_bytes = None
        if self.camera_worker is not None:
            try:
                image_bytes = self.camera_worker.snapshot_jpeg()
            except Exception as e:
                self.log_signal.emit("Error", "Snapshot failed", str(e))

        try:
            for serial in serials:
                self.store.save_result(employee_id, serial, check_time, force, image_bytes)
        except Exception as e:
            error_msg = f"Failed to save the record: {e}"
            self.log_signal.emit("Error", "Save failed", error_msg)
            QMessageBox.critical(self, "Database Error", error_msg)
        else:
            mode = "online" if self.store.online else "offline"
            forced = " FORCED" if force else ""
            self.log_signal.emit(
                "Pass saved",
                f"PASS{forced} ({mode}): serials={serials} Employee ID={employee_id} "
                f"Time={check_time} image={'yes' if image_bytes else 'no'}", "")
            self.serial1_edit.clear()
            self.serial2_edit.clear()
            self.serial1_edit.setFocus()
        finally:
            self.run_serials = ()
            self.run_employee_id = None
            self.hold_timer.reset()
            self._update_buttons()

    def _update_buttons(self):
        # START stays enabled during a run so it can be double-clicked to force.
        self.start_btn.setEnabled(self.detection_ready and self.camera_worker is not None)
        self.stop_btn.setEnabled(self.run_active)

    # -------------------- Config helpers --------------------
    def _hold_seconds(self):
        try:
            return float(config.load_detection_config().get('hold_seconds', DEFAULT_HOLD_SECONDS))
        except (TypeError, ValueError):
            return DEFAULT_HOLD_SECONDS

    def _camera_index(self):
        try:
            return int(config.load_detection_config().get('camera_index', DEFAULT_CAMERA_INDEX))
        except (TypeError, ValueError):
            return DEFAULT_CAMERA_INDEX
