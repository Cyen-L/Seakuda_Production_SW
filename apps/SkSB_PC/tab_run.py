# tab_run.py
"""Run tab of the polarity checker: serial entry, live camera preview and pass capture."""
import datetime
import logging
from collections import Counter

from PyQt5.QtCore import QRect, QTimer, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPixmap
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                             QGroupBox, QLabel, QLineEdit, QComboBox,
                             QPushButton, QMessageBox, QFrame, QSizePolicy)

import archive
import config
import detector
import tasks
from hold_timer import HoldTimer

logger = logging.getLogger(__name__)

DEFAULT_HOLD_SECONDS = 3.0
DEFAULT_CAMERA_INDEX = 1

# The run state drives both the preview border and the word drawn over the
# image: (word, border width, colour). The border is wider once the detection
# has something to say, so the state reads at a glance from across the station.
STATE_IDLE = ("", 3, "#bdbdbd")
STATE_FAIL = ("FAIL", 6, "#e53935")   # wrong layout, or not a full pack
STATE_HOLD = ("HOLD", 6, "#f9a825")   # layout OK, still counting
STATE_OK = ("OK", 6, "#2e7d32")       # hold time reached / forced pass

# Fonts used for the state drawn over the camera image: the word itself and the
# reason line under it.
STATE_FONT = QFont("Arial", 40, QFont.Bold)
REASON_FONT = QFont("Arial", 14)
REASON_COLOUR = "#ffffff"

# START and STOP keep a short fixed size instead of sharing the column height.
BUTTON_WIDTH = 240
BUTTON_HEIGHT = 110

# Why a serial number cannot start a run (DataStore.check_units) and what the
# operator is told about it: (Log event, message shown in the dialog).
START_PROBLEMS = {
    "not_found": ("Unit not found", "Serial number does not exist: {unit}"),
    "wrong_product": ("Wrong product code",
                      "Wrong product code for this Serial Number: {unit} "
                      f"(expected {config.EXPECTED_BATTERY_MODEL})"),
    "wrong_status": ("Work order not open",
                     "Serial Number {unit} is not on a "
                     f"{config.EXPECTED_WORK_ORDER_STATUS} work order"),
    "wrong_cell_count": ("Cell count mismatch",
                         "Serial Number {unit} belongs to a product whose cell "
                         f"count does not match the checker's "
                         f"{config.EXPECTED_CELL_COUNT} cells"),
    "no_battery_product": ("Work order without a battery",
                           "The work order of {unit} is not built from a battery: "
                           "the polarity check only covers batteries"),
    "no_bs_result": ("No BS result", "No BS result for this Serial Number: {unit}"),
    "already_passed": ("Already passed", "Serial number has already passed: {unit}"),
}


class PreviewLabel(QLabel):
    """
    Camera image with the run state drawn over it.

    The state word is painted in the middle of the image over a translucent
    panel, so it stays readable whatever the camera sees. A failure that the
    image itself cannot show (a wrong number of cells, say) adds a reason line
    under the word; failures that are marked on the image, like the red boxes
    around wrongly poled cells, need no text. The frame is drawn by QLabel, so a
    new state only needs a repaint.
    """

    PADDING = 16
    LINE_GAP = 8

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._state = ("", "", "")

    def set_state(self, text, colour, reason=""):
        """Draw `text` in `colour`, with `reason` under it; empty text draws
        nothing."""
        state = (text, colour, reason) if text else ("", "", "")
        if state != self._state:
            self._state = state
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        text, colour, reason = self._state
        if not text:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        # The metrics have to come from the painter, not from the font: a
        # QFontMetrics built from the font alone resolves a slightly different
        # scale, and a panel sized from it cuts the sides off the word.
        painter.setFont(STATE_FONT)
        word_metrics = painter.fontMetrics()
        box = QRect(0, 0, word_metrics.horizontalAdvance(text), word_metrics.height())

        reason_height = 0
        if reason:
            painter.setFont(REASON_FONT)
            reason_metrics = painter.fontMetrics()
            # One line fits the image in the normal case, which keeps the panel
            # narrow; a longer reason wraps within the image instead. The height
            # has to be generous: a short rect makes boundingRect report more
            # lines than are actually drawn.
            width = max(160, self.width() - 2 * self.PADDING)
            if reason_metrics.horizontalAdvance(reason) <= width:
                reason_box = reason_metrics.boundingRect(reason)
            else:
                reason_box = reason_metrics.boundingRect(
                    QRect(0, 0, width, 10000), Qt.TextWordWrap, reason)
            reason_height = reason_box.height()
            box = box.united(reason_box.translated(0, box.height() + self.LINE_GAP))

        box = box.adjusted(-self.PADDING, -self.PADDING, self.PADDING, self.PADDING)
        box.moveCenter(self.rect().center())
        painter.fillRect(box, QColor(0, 0, 0, 150))

        word_rect = QRect(box.left() + self.PADDING, box.top() + self.PADDING,
                          box.width() - 2 * self.PADDING,
                          box.height() - 2 * self.PADDING - reason_height
                          - (self.LINE_GAP if reason else 0))
        painter.setFont(STATE_FONT)
        painter.setPen(QColor(colour))
        painter.drawText(word_rect, Qt.AlignHCenter | Qt.AlignTop, text)

        if reason:
            reason_rect = QRect(word_rect.left(), word_rect.bottom() + self.LINE_GAP + 1,
                                word_rect.width(), reason_height)
            painter.setFont(REASON_FONT)
            painter.setPen(QColor(REASON_COLOUR))
            painter.drawText(reason_rect, Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap,
                             reason)
        painter.end()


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
    recorded as PASS. A double click on START during a run forces the pass
    whatever the detection reported.
    """

    # Define log signal, received by the main window
    log_signal = pyqtSignal(str, str, str)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store

        self.camera_worker = None
        self.detection_ready = False
        self.run_active = False
        self.run_serials = ()
        self.run_employee_id = None
        self._busy = False   # a database call is running in the background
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

        # Serial Numbers: Enter moves on to the next box / starts the run.
        # Serial 1 is the pack at the top of the camera image, so the operator
        # scans it first and every stored image keeps its own serial number.
        # Entering only one of them checks a single pack.
        self.serial1_edit = QLineEdit()
        self.serial1_edit.setToolTip("Serial number of the top pack.\n"
                                     "Leave blank to check only the bottom pack.")
        self.serial1_edit.returnPressed.connect(self.on_serial1_enter)
        form_layout.addRow("Serial Number (Top):", self.serial1_edit)
        self.serial2_edit = QLineEdit()
        self.serial2_edit.setToolTip("Serial number of the bottom pack.\n"
                                     "Leave blank to check only the top pack.")
        self.serial2_edit.returnPressed.connect(self.on_start)
        form_layout.addRow("Serial Number (Bottom):", self.serial2_edit)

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

        # ---- Bottom Panel: preview on the left, the two buttons on the right ----
        bottom_group = QGroupBox("Camera Preview")
        bottom_layout = QHBoxLayout()

        # Left: the camera image. The box fills the available area while the
        # camera starts up and is then shrunk to the image itself (see
        # _show_preview), so no empty bars are drawn inside its border.
        self.camera_frame = QFrame()
        self.camera_frame.setObjectName("cameraFrame")
        self.camera_frame.setFrameShape(QFrame.StyledPanel)
        self.camera_frame.setFrameShadow(QFrame.Sunken)
        self.camera_frame.setMinimumHeight(250)
        self.preview_label = PreviewLabel("Starting camera...")
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setStyleSheet("font-size: 16pt; color: gray;")
        self.preview_label.setMinimumSize(1, 1)
        self.preview_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        frame_layout = QVBoxLayout(self.camera_frame)
        frame_layout.setContentsMargins(0, 0, 0, 0)
        frame_layout.addWidget(self.preview_label)

        self.preview_area = QWidget()
        self.preview_layout = QVBoxLayout(self.preview_area)
        self.preview_layout.setContentsMargins(0, 0, 0, 0)
        self.preview_layout.addWidget(self.camera_frame, 1)
        bottom_layout.addWidget(self.preview_area, 1)

        # Right: START above STOP as two short buttons. The run state is shown on
        # the preview itself, so the column holds nothing else.
        self.start_btn = StartButton("START")
        self.start_btn.setToolTip("Double-click during a run to force the pass,\n"
                                  "whatever the detection reported")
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
            button.setFixedSize(BUTTON_WIDTH, BUTTON_HEIGHT)

        right_layout = QVBoxLayout()
        right_layout.addWidget(self.start_btn)
        right_layout.addWidget(self.stop_btn)
        right_layout.addStretch(1)
        right_layout.setSpacing(10)
        bottom_layout.addLayout(right_layout, 0)

        bottom_layout.setSpacing(10)
        bottom_group.setLayout(bottom_layout)
        main_layout.addWidget(bottom_group, 1)

        self.setLayout(main_layout)
        self._set_state(STATE_IDLE)

    def _set_state(self, state, reason=""):
        """
        Colour the preview border and draw the matching state word on it.

        `reason` is an extra line under the word, used for failures the image
        itself cannot show.
        """
        text, width, colour = state
        self.camera_frame.setStyleSheet(
            f"#cameraFrame {{ border: {width}px solid {colour}; "
            f"background-color: #202020; }}")
        self.preview_label.set_state(text, colour, reason)

    # -------------------- Camera / detection --------------------
    def start_camera(self):
        """Start the background camera thread with the configured backend."""
        try:
            from camera import CameraWorker
        except Exception as e:
            self.detection_ready = False
            self.preview_label.setText("Detection unavailable\n"
                                       "(missing numpy / opencv-python / ultralytics)")
            self.log_signal.emit("Error", "Detection unavailable", str(e))
            return

        method = config.detector_method()
        if method not in detector.METHODS:
            self.detection_ready = False
            self.preview_label.setText(f"Unknown detection method:\n{method}\n"
                                       f"[detection] method = {' | '.join(detector.METHODS)}")
            self.log_signal.emit("Error", "Unknown detection method", method)
            return

        frame_size = config.capture_size()
        roi = config.frame_roi()
        self.camera_worker = CameraWorker(self._camera_index(), method,
                                          frame_size=frame_size, roi=roi,
                                          parent=self)
        self.camera_worker.frame_ready.connect(self.on_frame)
        self.camera_worker.status_ready.connect(self.on_status)
        self.camera_worker.error.connect(self.on_camera_error)
        self.log_signal.emit(
            "Application", "Camera configuration",
            f"requested {frame_size or 'driver default'}, roi {roi}, method {method}")
        self.camera_worker.start()
        self.detection_ready = True
        self.log_signal.emit("Application", "Detection started", method)

    def shutdown(self):
        """Stop the camera thread and wait for a database call still running."""
        if self.camera_worker is not None:
            self.camera_worker.stop()
            self.camera_worker.wait(3000)
            self.camera_worker = None
        tasks.wait_for_tasks(self)

    def on_frame(self, frame):
        """Convert one BGR numpy frame from the camera worker into the preview image."""
        height, width = frame.shape[:2]
        # Qt >= 5.14 can read BGR directly; older builds must copy as RGB and swap channels.
        fmt = getattr(QImage, "Format_BGR888", None)
        if fmt is not None:
            image = QImage(frame.data, width, height, 3 * width, fmt)
        else:
            image = QImage(frame.data, width, height, 3 * width, QImage.Format_RGB888).rgbSwapped()
        self._show_preview(QPixmap.fromImage(image))

    def _show_preview(self, pixmap):
        """
        Show one frame at its own aspect ratio.

        The preview box is shrunk onto the scaled image so that the image fills
        the box completely and no empty bars are drawn inside its border. Until
        the first frame arrives the box simply fills the available area, which
        is where the start-up and error messages are shown.
        """
        inset = 2 * self.camera_frame.frameWidth()
        available = self.preview_area.size() - QSize(inset, inset)
        if available.width() < 1 or available.height() < 1:
            available = pixmap.size()
        scaled = pixmap.scaled(available, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        size = QSize(scaled.width() + inset, scaled.height() + inset)
        if self.camera_frame.size() != size:
            self.preview_layout.setAlignment(self.camera_frame, Qt.AlignCenter)
            self.camera_frame.setFixedSize(size)
        self.preview_label.setPixmap(scaled)

    def on_status(self, status, is_ok, pack_count, cell_count, bad_count):
        """Apply one frame's detection verdict to the hold timer and preview state."""
        # Outside a run the preview keeps whatever the last run ended with.
        if not self.run_active:
            return

        # Every serial number entered gets its own pack image, so a frame that
        # holds a different number of packs must never complete the hold. One
        # serial number therefore accepts a single pack (28 cells) and nothing
        # more: a second pack in view is already too many cells.
        expected_packs = len(self.run_serials)
        reason = ""
        if pack_count != expected_packs:
            expected_text = "1 pack" if expected_packs == 1 else f"{expected_packs} packs"
            reason = (f"Expected {expected_text}, detected {pack_count} ")
            is_ok = False
        elif not is_ok and bad_count == 0:
            # Nothing is marked on the image, so the reason has to be written
            # out. A failure with marked cells (their red boxes) needs no text.
            reason = status[len("NG: "):] if status.startswith("NG: ") else status

        if self.hold_timer.update(is_ok):
            if self.finish_pass(force=False):
                self._set_state(STATE_OK)
            return

        self._set_state(STATE_HOLD if is_ok else STATE_FAIL, reason)

    def on_camera_error(self, message):
        """Show a camera/detector failure in the preview and disable START until fixed."""
        # The worker keeps sending frames when only the backend failed to load, so
        # this text is replaced by the next frame; the disabled START is what makes
        # the failure stick.
        self.detection_ready = False
        self._set_state(STATE_IDLE)
        self.log_signal.emit("Error", "Camera error", message)
        self.preview_label.setPixmap(QPixmap())
        self.preview_label.setText(message)
        self._update_buttons()

    # -------------------- Load Employees --------------------
    def load_employees(self):
        """
        Load employees from the database, or from the local cache when offline.

        This runs in the background, so the drop-down stays usable while the
        query is in flight.
        """
        tasks.run_in_background(self.store.fetch_employees,
                                self._employees_loaded,
                                self._employees_failed,
                                self)

    def _employees_loaded(self, rows):
        """
        Fill the drop-down.

        The employee ID travels as the item's data instead of being looked up by
        name, so two employees with the same name stay distinguishable and the
        recorded ID is never guessed from a label. Colliding names get the ID
        added to their label so the operator can still tell them apart.
        """
        current_id = self.employee_combo.currentData()
        names = Counter(name for _, name in rows)

        self.employee_combo.clear()
        for employee_id, name in rows:
            label = f"{name} ({employee_id})" if names[name] > 1 else name
            self.employee_combo.addItem(label, employee_id)

        index = self.employee_combo.findData(current_id)
        if index >= 0:
            self.employee_combo.setCurrentIndex(index)
        elif self.employee_combo.count():
            self.employee_combo.setCurrentIndex(0)
        else:
            source = "pc_access=True active=True" if self.store.online else "employee.csv"
            self.log_signal.emit("Warning", "No employees found", source)

    def _employees_failed(self, error):
        """Log and show the error when the background employee query fails."""
        error_msg = f"Failed to load employee list: {error}"
        self.log_signal.emit("Error", "Employee load error", error_msg)
        QMessageBox.critical(self, "Error", error_msg)

    # -------------------- Update Timestamp --------------------
    def update_timestamp(self):
        """Refresh the read-only timestamp field once per second."""
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.timestamp_edit.setText(now)

    # -------------------- Run control --------------------
    def on_serial1_enter(self):
        """Enter in the first box moves the cursor to the second one."""
        self.serial2_edit.setFocus()

    def on_start(self):
        """Validate the form locally, then check the serials against the database in the background."""
        # Anything read from the database is checked in the background, so this
        # only handles what the window itself knows.
        if self.run_active or self._busy:
            return

        serial1 = self.serial1_edit.text().strip()
        serial2 = self.serial2_edit.text().strip()
        if not serial1 and not serial2:
            QMessageBox.warning(self, "Warning", "Please enter at least one Serial Number.")
            self.log_signal.emit("Start rejected", "Missing serial number", f"{serial1} / {serial2}")
            return
        if serial1 and serial1 == serial2:
            QMessageBox.warning(self, "Warning", "The two Serial Numbers must be different.")
            self.log_signal.emit("Start rejected", "Duplicate serial number", serial1)
            return
        if self.employee_combo.currentData() is None:
            QMessageBox.warning(self, "Warning", "Please select an employee.")
            self.log_signal.emit("Start rejected", "No employee selected", "")
            return
        # The result row has to name the revision it was made under: without one the
        # check cannot be told apart from one made against different detection settings.
        if not config.revision():
            QMessageBox.warning(
                self, "Warning",
                "config.ini does not name a revision number for this station.\n\n"
                "Add the released revision under [app], for example:\n"
                "    revision = 1\n\n"
                "See db/docs/revision_policy.md for when a new revision is released."
            )
            self.log_signal.emit("Start rejected", "No revision configured", "")
            return
        if not self.detection_ready or self.camera_worker is None:
            QMessageBox.warning(self, "Warning", "Detection is not available.")
            self.log_signal.emit("Start rejected", "Detection unavailable", "")
            return

        # One serial number checks a single pack, two check the pair. The order
        # carries the position: the first one is the top pack, the second the
        # bottom one, so a blank field is simply left out.
        entered = tuple(serial for serial in (serial1, serial2) if serial)
        self._set_busy(True)
        tasks.run_in_background(lambda: self._check_start(entered),
                                self._start_checked,
                                self._start_check_failed,
                                self)

    def _check_start(self, serials):
        """
        Runs on a background thread: the database checks for a new run.

        Returns (serials, problem) so the slot on the GUI thread has everything
        it needs, without reading a widget.
        """
        return serials, self.store.check_units(serials)

    def _start_checked(self, outcome):
        """GUI-thread slot for the background start check: begin or reject the run."""
        serials, problem = outcome
        self._set_busy(False)
        if problem is not None:
            self._reject_start(problem)
            return
        self._begin_run(serials)

    def _start_check_failed(self, error):
        """GUI-thread slot for a database error during the start check."""
        self._set_busy(False)
        error_msg = f"Failed to check Serial Number: {error}"
        self.log_signal.emit("Error", "Database error", error_msg)
        QMessageBox.critical(self, "Database Error", error_msg)

    def _reject_start(self, problem):
        """Tell the operator why a serial number cannot run."""
        reason, battery_id = problem
        event, message = START_PROBLEMS[reason]
        text = message.format(unit=battery_id)
        if reason == "already_passed":
            QMessageBox.information(self, "Info", text)
        else:
            QMessageBox.warning(self, "Warning", text)
        self.log_signal.emit("Start rejected", event, battery_id)

    def _begin_run(self, serials):
        """Start counting detections for the checked serial numbers."""
        self.run_serials = tuple(serials)
        self.run_employee_id = self.employee_combo.currentData()
        self.hold_timer = HoldTimer(self._hold_seconds())
        self.run_active = True
        self._set_state(STATE_IDLE)
        self._update_buttons()
        self.log_signal.emit("User action", "Start", ", ".join(self.run_serials))

    def on_stop(self):
        """Cancel the current run without recording anything."""
        if not self.run_active or self._busy:
            return
        serials = self.run_serials
        self.run_active = False
        self.run_serials = ()
        self.run_employee_id = None
        self.hold_timer.reset()
        self._set_state(STATE_IDLE)
        self.log_signal.emit("User action", "Stop", f"{serials}")
        self._update_buttons()

    def on_force_pass(self):
        """Double-clicking START while a run is counting forces the pass."""
        if not self.run_active or self._busy:
            return
        if self.finish_pass(force=True):
            self._set_state(STATE_OK)

    def finish_pass(self, force):
        """
        Accept the run for every entered serial number and save it in the
        background, then reset for the next one.

        A forced pass ignores what the detection reported: when the frame does
        not hold one pack per serial number, the whole frame is stored for every
        serial number instead of a per-pack crop. Without `force` such a frame
        returns False and leaves the run untouched, because a serial number is
        never recorded without its own image.
        """
        serials = self.run_serials

        # The crops are ordered top to bottom, and the operator scans the top
        # serial number first, so crop 1 belongs to serial 1 and crop 2 to serial 2.
        crops = []
        if self.camera_worker is not None:
            try:
                crops = self.camera_worker.snapshot_pack_crops()
            except Exception as e:
                self.log_signal.emit("Error", "Snapshot failed", str(e))

        if len(crops) == len(serials):
            images = crops
        elif force:
            # The fallback image is the whole frame, so it carries no per-pack
            # detail; it is the same for every serial number, and None when no
            # frame has been analysed. `images` must stay as long as `serials`:
            # a shorter list would leave the last serial numbers unrecorded.
            self.log_signal.emit(
                "Pass forced", "Pack count mismatch",
                f"The camera sees {len(crops)} pack(s) but {len(serials)} "
                f"serial number(s) were scanned; storing the full frame instead.")
            frame = None
            if self.camera_worker is not None:
                try:
                    frame = self.camera_worker.snapshot_frame()
                except Exception as e:
                    self.log_signal.emit("Error", "Snapshot failed", str(e))
            images = [frame] * len(serials)
        else:
            message = (f"The camera sees {len(crops)} pack(s) but {len(serials)} "
                       f"serial number(s) were scanned. Nothing was recorded.")
            self.log_signal.emit("Pass rejected", "Pack count mismatch", message)
            QMessageBox.warning(self, "Warning", message)
            return False

        # The full-frame raw and marked images for the local result/ archive.
        raw_frame = marked_frame = None
        if self.camera_worker is not None:
            try:
                raw_frame, marked_frame = self.camera_worker.snapshot_images()
            except Exception as e:
                self.log_signal.emit("Error", "Snapshot failed", str(e))

        employee_id = self.run_employee_id
        check_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.run_active = False
        self.run_serials = ()
        self.run_employee_id = None
        self.hold_timer.reset()
        self._set_busy(True)
        tasks.run_in_background(
            lambda: self._save_pass(employee_id, serials, check_time, force, images,
                                    raw_frame, marked_frame),
            self._pass_saved,
            self._pass_failed,
            self)
        return True

    def _save_pass(self, employee_id, serials, check_time, force, images,
                   raw_frame=None, marked_frame=None):
        """
        Runs on a background thread: the local result/ archive, then one pc_result
        row per serial number.

        Returns the details the Log entry needs, so the slot does not have to
        read anything back from a widget. A failed archive copy is reported but
        never blocks the database (or offline queue) write.
        """
        archive_error = None
        try:
            archive.archive_result(serials, employee_id, check_time,
                                   raw_frame, marked_frame)
        except Exception as e:
            archive_error = f"local archive failed: {type(e).__name__}: {e}"
        for serial, image_bytes in zip(serials, images):
            self.store.save_result(employee_id, serial, check_time, force, image_bytes)
        return serials, employee_id, check_time, force, archive_error

    def _pass_saved(self, outcome):
        serials, employee_id, check_time, force, archive_error = outcome
        self._set_busy(False)
        mode = "online" if self.store.online else "offline"
        forced = " FORCED" if force else ""
        self.log_signal.emit(
            "Pass saved",
            f"PASS{forced} ({mode}): serials={serials} Employee ID={employee_id} "
            f"Time={check_time} images={len(serials)}", "")
        if archive_error:
            self.log_signal.emit("Error", "Archive failed", archive_error)
        self.serial1_edit.clear()
        self.serial2_edit.clear()
        self.serial1_edit.setFocus()

    def _pass_failed(self, error):
        """GUI-thread slot for a failure while saving the pass record."""
        self._set_busy(False)
        error_msg = f"Failed to save the record: {error}"
        self.log_signal.emit("Error", "Save failed", error_msg)
        QMessageBox.critical(self, "Database Error", error_msg)

    def _set_busy(self, busy):
        """Block a new run while a database call is in the background."""
        self._busy = busy
        self._update_buttons()

    def _update_buttons(self):
        """Enable START/STOP according to detection readiness, run state and busy flag."""
        ready = self.detection_ready and self.camera_worker is not None
        # START stays enabled during a run so it can be double-clicked to force.
        self.start_btn.setEnabled(ready and not self._busy)
        self.stop_btn.setEnabled(self.run_active and not self._busy)

    # -------------------- Config helpers --------------------
    def _hold_seconds(self):
        """`[detection] hold_seconds` as a float, falling back to the default."""
        try:
            return float(config.load_detection_config().get('hold_seconds', DEFAULT_HOLD_SECONDS))
        except (TypeError, ValueError):
            return DEFAULT_HOLD_SECONDS

    def _camera_index(self):
        """`[detection] camera_index` as an int, falling back to the default."""
        try:
            return int(config.load_detection_config().get('camera_index', DEFAULT_CAMERA_INDEX))
        except (TypeError, ValueError):
            return DEFAULT_CAMERA_INDEX
