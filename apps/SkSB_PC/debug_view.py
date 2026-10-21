"""A window that shows what the model is actually doing, cell by cell.

Off unless config.ini says `[app] debug = true`. It answers the question the Run tab
cannot: is a run failing because a cell is missing, because the row split went wrong, or
because one cell keeps changing its mind between + and -. The last one is invisible in the
result - the frame is simply NG - and it is what the panel is built for.

One debug session writes three files next to the model, in data/debug/, named with the
time the window opened so two sessions never mix headers:

  frames-<stamp>.csv   one row per frame: timing, counts, confidence spread, focus, status
  cells-<stamp>.csv    one row per *detection*: kept or dropped, its class, confidence and
                       position. Dropped boxes are here on purpose - "which cell fell under
                       the confidence cut, and at what value" is the whole question.
  tracks-<stamp>.csv   one row per tracked cell per frame, with its accumulated votes and
                       flip count (the numbers shown in the table).

The cells file is the evidence; the tracks file is the running interpretation of it. When
the two disagree, trust the cells file.
"""
import csv
import os
import time

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import (QCheckBox, QDialog, QGridLayout, QHBoxLayout, QLabel,
                             QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

import paths
from cell_tracker import CellTracker

# The camera runs at tens of frames per second; painting that often would cost more than
# the detection. The numbers keep updating every frame in the CSV, the window at this rate.
UI_INTERVAL_SEC = 0.2

# Two frames closer together than this are a burst, not a frame rate: dividing by the
# delta would report a nonsense number.
MIN_FRAME_DELTA_SEC = 0.005

# A cell that changed its mind this often is worth marking on screen.
FLIP_WARN = 3

# Cells seen fewer frames than this are still settling, so their share means nothing yet.
MIN_FRAMES_FOR_VERDICT = 10

COLUMNS = ('Cell', 'Verdict', 'Conf', '+', '-', 'Flips', 'Share', 'x', 'y')


class DebugWindow(QDialog):
    """Live model telemetry: timing, detection counts and per-cell votes."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('PC debug - model performance')
        self.resize(820, 620)
        self.setModal(False)

        self.tracker = CellTracker()
        self._frame = 0
        self._last_ui = 0.0
        self._last_frame_at = None
        self._fps = 0.0
        self._model_info = {}
        self._camera_info = {}
        self._last = {}
        self._closed = False
        self._session = None
        self._writers = {}

        self._build_ui()
        self._open_csv()

    # ------------------------------------------------------------------ ui ---
    def _build_ui(self):
        layout = QVBoxLayout(self)

        self.headline = QLabel('waiting for the camera ...')
        self.headline.setWordWrap(True)
        font = QFont('Consolas')
        font.setPointSize(9)
        self.headline.setFont(font)
        layout.addWidget(self.headline)

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        self.fields = {}
        for column, key in enumerate(('model', 'imgsz', 'confidence', 'camera',
                                      'speed', 'boxes', 'conf', 'focus', 'cells')):
            label = QLabel(key)
            value = QLabel('-')
            value.setFont(font)
            grid.addWidget(label, 0, column)
            grid.addWidget(value, 1, column)
            self.fields[key] = value
        layout.addLayout(grid)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table, 1)

        self.summary = QLabel('')
        self.summary.setFont(font)
        layout.addWidget(self.summary)

        buttons = QHBoxLayout()
        self.log_cells = QCheckBox('write CSV')
        self.log_cells.setChecked(True)
        buttons.addWidget(self.log_cells)
        reset = QPushButton('Reset counters')
        reset.clicked.connect(self._reset)
        buttons.addWidget(reset)
        folder = QPushButton('Open debug folder')
        folder.clicked.connect(self._open_folder)
        buttons.addWidget(folder)
        buttons.addStretch(1)
        close = QPushButton('Close')
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    # --------------------------------------------------------------- input ---
    def on_debug(self, payload):
        """One frame of measurements from the camera thread."""
        if payload is None or self._closed:
            return
        if payload.get('camera'):
            self._camera_info = {key: payload.get(key) for key in
                                 ('width', 'height', 'fps', 'model', 'imgsz',
                                  'conf_floor', 'conf_keep', 'classes')}
            self._update_headline()
            return

        now = time.monotonic()
        if self._last_frame_at is not None:
            delta = now - self._last_frame_at
            if delta >= MIN_FRAME_DELTA_SEC:
                instant = 1.0 / delta
                self._fps = instant if not self._fps else (self._fps * 0.9 + instant * 0.1)
        self._last_frame_at = now
        self._frame += 1
        self._last = payload

        tracks = self.tracker.update(payload.get('cells') or [])
        self._write_frame(payload, tracks)
        if now - self._last_ui >= UI_INTERVAL_SEC:
            self._last_ui = now
            self._paint(payload, tracks)

    # --------------------------------------------------------------- paint ---
    def _update_headline(self):
        info = self._camera_info
        if not info:
            return
        self.headline.setText(
            f"{os.path.basename(info.get('model') or '?')}   "
            f"classes {info.get('classes')}   "
            f"imgsz {info.get('imgsz')}   "
            f"conf >= {info.get('conf_keep')} (from {info.get('conf_floor')})   "
            f"camera {info.get('width')}x{info.get('height')} @ {info.get('fps'):.0f} fps")

    def _paint(self, payload, tracks):
        info = self._camera_info
        self.fields['model'].setText(os.path.basename(info.get('model') or '-'))
        self.fields['imgsz'].setText(str(info.get('imgsz') or '-'))
        self.fields['confidence'].setText(f">= {info.get('conf_keep') or '-'}")
        self.fields['camera'].setText(
            f"{info.get('width')}x{info.get('height')} @ {info.get('fps'):.0f}"
            if info.get('width') else '-')
        self.fields['speed'].setText(
            f"{payload.get('infer_ms', 0):.0f} ms | {self._fps:.1f} fps")
        self.fields['boxes'].setText(
            f"{payload.get('boxes_kept', 0)} kept / {payload.get('boxes_raw', 0)} raw"
            f" / {payload.get('boxes_dropped', 0)} dropped")
        conf_mean = payload.get('conf_mean')
        self.fields['conf'].setText(
            f"{payload.get('conf_min', 0):.2f} / {conf_mean:.2f} / {payload.get('conf_max', 0):.2f}"
            if conf_mean is not None else '-')
        blur = payload.get('blur')
        self.fields['focus'].setText(f"{blur:.0f}" if blur is not None else '-')
        self.fields['cells'].setText(str(len(tracks)))

        flickering = [t for t in tracks if t['flips'] >= FLIP_WARN]
        uncertain = [t for t in tracks
                     if t['frames'] >= MIN_FRAMES_FOR_VERDICT
                     and 0.3 <= CellTracker.share(t)[0] <= 0.7]
        self.summary.setText(
            f"frames {self._frame}   cells {len(tracks)}   "
            f"flickering (>= {FLIP_WARN} flips) {len(flickering)}   "
            f"uncertain (30-70% share) {len(uncertain)}   "
            f"status {payload.get('status', '')}")

        self.table.setRowCount(len(tracks))
        for row, track in enumerate(tracks):
            share, _ = CellTracker.share(track)
            values = (track['id'], track['cls'], f"{track['conf']:.2f}",
                      track['plus'], track['minus'], track['flips'],
                      f"{share * 100:.0f}%", f"{track['x']:.0f}", f"{track['y']:.0f}")
            if track['flips'] >= FLIP_WARN:
                colour = QColor('#f8d2d2')
            elif track['frames'] >= MIN_FRAMES_FOR_VERDICT and 0.3 <= share <= 0.7:
                colour = QColor('#fff3cd')
            else:
                colour = None
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if colour is not None:
                    item.setBackground(colour)
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()

    # ----------------------------------------------------------------- csv ---
    def _debug_dir(self):
        folder = paths.data_dir() / 'debug'
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _open_csv(self):
        """One set of files per session, so headers never mix between runs."""
        folder = self._debug_dir()
        self._session = time.strftime('%Y%m%d-%H%M%S')
        specs = {
            'frames': ('frames-%s.csv' % self._session,
                       ('timestamp', 'frame', 'infer_ms', 'fps', 'cam_width', 'cam_height',
                        'cam_fps', 'boxes_raw', 'boxes_kept', 'boxes_dropped',
                        'conf_min', 'conf_mean', 'conf_max', 'blur', 'cells', 'status')),
            'cells': ('cells-%s.csv' % self._session,
                      ('timestamp', 'frame', 'kept', 'cls', 'conf', 'x', 'y')),
            'tracks': ('tracks-%s.csv' % self._session,
                       ('timestamp', 'frame', 'track', 'cls', 'conf', 'plus', 'minus',
                        'flips', 'share', 'x', 'y')),
        }
        for key, (name, header) in specs.items():
            handle = open(folder / name, 'w', newline='', encoding='utf-8')
            writer = csv.writer(handle)
            writer.writerow(header)
            self._writers[key] = (handle, writer)

    def _write_frame(self, payload, tracks):
        if not self.log_cells.isChecked() or self._closed:
            return
        stamp = time.strftime('%Y-%m-%d %H:%M:%S')
        info = self._camera_info
        handle, writer = self._writers['frames']
        writer.writerow((
            stamp, self._frame, f"{payload.get('infer_ms', 0):.1f}", f"{self._fps:.2f}",
            info.get('width'), info.get('height'),
            _num(info.get('fps')),
            payload.get('boxes_raw'), payload.get('boxes_kept'),
            payload.get('boxes_dropped'),
            _num(payload.get('conf_min')), _num(payload.get('conf_mean')),
            _num(payload.get('conf_max')), _num(payload.get('blur')),
            len(tracks), payload.get('status')))
        handle.flush()

        handle, writer = self._writers['cells']
        for cell in payload.get('cells') or []:
            writer.writerow((stamp, self._frame, 1, cell.get('cls'), _num(cell.get('conf')),
                             f"{cell.get('x', 0):.1f}", f"{cell.get('y', 0):.1f}"))
        for cell in payload.get('dropped') or []:
            writer.writerow((stamp, self._frame, 0, cell.get('cls'), _num(cell.get('conf')),
                             f"{cell.get('x', 0):.1f}", f"{cell.get('y', 0):.1f}"))
        handle.flush()

        handle, writer = self._writers['tracks']
        for track in tracks:
            share, _ = CellTracker.share(track)
            writer.writerow((stamp, self._frame, track['id'], track['cls'],
                             _num(track['conf']), track['plus'], track['minus'],
                             track['flips'], f"{share:.3f}",
                             f"{track['x']:.1f}", f"{track['y']:.1f}"))
        handle.flush()

    # ------------------------------------------------------------- actions ---
    def _reset(self):
        self.tracker.reset()
        self._frame = 0
        self._fps = 0.0
        self._last_frame_at = None
        self.table.setRowCount(0)
        self.summary.setText('counters reset')

    def _open_folder(self):
        os.startfile(str(self._debug_dir()))  # noqa: S606 - Windows station, opens Explorer

    def closeEvent(self, event):
        # The camera thread keeps emitting after the operator closes this window, so the
        # handles are closed exactly once and every later frame is dropped.
        self._closed = True
        for handle, _writer in self._writers.values():
            try:
                handle.close()
            except OSError:
                pass
        super().closeEvent(event)


def _num(value):
    """Format a number for the CSV, or an empty cell when it is missing."""
    if value is None:
        return ''
    return f"{value:.4f}"
