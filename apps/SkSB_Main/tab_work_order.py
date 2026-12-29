# tab_work_order.py
"""The Work Order tab: every serial a work order covers, one column per station.

The rows are the serials the work order registered - the batteries BS sorted for it and
the units BC linked to it - followed by the components fitted inside those units. A board
is tested at PCBA before it is fitted, and that run is written against the board, which
has no work order of its own; listing the components is what makes those runs visible here.

A station column shows its latest run: the verdict, when it ran, and the one measurement
worth reading at a glance. Unticking a station drops its column without going back to the
database, because every row already carries all six stations.
"""
from datetime import datetime
from pathlib import Path

from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
                             QCheckBox, QGroupBox, QPushButton, QTableWidget,
                             QTableWidgetItem, QHeaderView, QAbstractItemView,
                             QMessageBox, QFileDialog, QLineEdit)
from PyQt5.QtCore import pyqtSignal

import database
from change_work_order import open_change_work_order_dialog
from paths import APP_DIR
from prefs import last_dir, remember_dir
from tab_data import write_csv

# (key, heading) in the order the columns appear. The key names the fields of one row
# from database.fetch_work_order_serials: 'bs' reads bs_time, bs_runs, ...
STATIONS = (
    ('bs', 'Battery Sorting'),
    ('pc', 'Polarity Check'),
    ('wd', 'Welding'),
    ('bc', 'Barcode Linking'),
    ('ft', 'Functional Test'),
    ('pcba', 'PCBA Test'),
)

SERIAL_COLUMN = 'Serial Number'


def stamp(value):
    """`11-30 10:22` - the day and minute a run was written, or '' when there is none."""
    return value.strftime('%m-%d %H:%M') if value else ''


def verdict(passed):
    """PASS / FAIL from a nullable pass column; None stays empty rather than FAIL."""
    if passed is None:
        return ''
    return 'PASS' if passed else 'FAIL'


def cell(verdict_text, when, *details, **kwargs):
    """`PASS 11-30 10:22  41 steps, 0 failed, 4 runs`, or '' when the station has no run.

    The time is what says the station was reached at all, so a run without it is no run.
    `runs` is only worth the space once a unit has been tested more than once.
    """
    if when is None:
        return ''
    text = f'{verdict_text} {stamp(when)}'
    parts = [part for part in details if part]
    runs = kwargs.get('runs') or 0
    if runs > 1:
        parts.append(f'{runs} runs')
    if parts:
        text += '  ' + ', '.join(parts)
    return text


def measurement(value, unit, places):
    """A stored number with its unit, or '' when the row carries none."""
    if value is None:
        return ''
    return f'{float(value):.{places}f} {unit}'


def milliohm(value):
    """BS stores ohms; the cell reads better in milliohms (0.0153 -> 15.3 mOhm)."""
    if value is None:
        return ''
    return f'{float(value) * 1000:.1f} mOhm'


def station_cell(row, station):
    """What one station says about one serial, as the grid shows it."""
    if station == 'bs':
        # BS has no verdict: the row itself is the evidence that the battery was sorted.
        detail = ' / '.join(part for part in
                            (measurement(row['bs_voltage'], 'V', 4),
                             milliohm(row['bs_resistance'])) if part)
        return cell('OK', row['bs_time'], detail, runs=row['bs_runs'])

    if station == 'pc':
        # force_pass keeps the row: the operator overrode a reading the checker refused,
        # so the cell says so instead of claiming a clean pass.
        return cell('FORCED' if row['pc_forced'] else 'PASS', row['pc_time'],
                    runs=row['pc_runs'])

    if station == 'wd':
        welds = f"{row['wd_welds']} welds" if row['wd_welds'] else ''
        return cell(verdict(row['wd_pass']), row['wd_time'], welds,
                    runs=row['wd_runs'])

    if station == 'bc':
        # A component was linked to its unit; the unit itself was linked to the work
        # order. A battery carries neither - BS registered it.
        if row['parent_serial']:
            return cell('LINKED', row['installed_at'], f"into {row['parent_serial']}")
        if row['kind'] == 'product' and row['registered_at'] is not None:
            parts = row['parts_inside'] or 0
            detail = f"{parts} part" + ('' if parts == 1 else 's') if parts else ''
            return cell('LINKED', row['registered_at'], detail)
        return ''

    if station in ('ft', 'pcba'):
        steps = row[station + '_steps']
        detail = ''
        if steps:
            failed = row[station + '_failed'] or 0
            detail = f'{steps} steps, {failed} failed'
        return cell(verdict(row[station + '_pass']), row[station + '_time'], detail,
                    runs=row[station + '_runs'])

    return ''


def column_plan(ticked):
    """The stations to show, in the fixed station order whatever order they were ticked."""
    return [(key, label) for key, label in STATIONS if key in ticked]


class WorkOrderTab(QWidget):
    """Work order overview: one row per serial, one column per station."""

    log_signal = pyqtSignal(str, str, str)

    def __init__(self, parent=None):
        """Build the page; the work order list is read on the first refresh()."""
        super().__init__(parent)
        self.rows = []
        self._statuses = {}
        self.init_ui()
        # The work order list is read when the page is first opened (see TraceTab).

    # ----------------------------------------------------------------- layout --

    def init_ui(self):
        """Lay out the toolbar, the station ticks and the grid."""
        layout = QVBoxLayout()

        top = QHBoxLayout()
        top.addWidget(QLabel("Work order:"))
        self.work_order_combo = QComboBox()
        self.work_order_combo.setMinimumWidth(300)
        self.work_order_combo.currentIndexChanged.connect(self.load_rows)
        top.addWidget(self.work_order_combo)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh)
        top.addWidget(self.refresh_btn)
        self.export_btn = QPushButton("Export CSV...")
        self.export_btn.clicked.connect(self.export_csv)
        top.addWidget(self.export_btn)
        self.complete_btn = QPushButton("Complete")
        self.complete_btn.clicked.connect(self.complete_work_order)
        top.addWidget(self.complete_btn)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setToolTip("Cancel this work order (it accepts no more units)")
        self.cancel_btn.clicked.connect(self.cancel_work_order)
        top.addWidget(self.cancel_btn)
        self.change_wo_btn = QPushButton("Change WO...")
        self.change_wo_btn.setToolTip(
            "Move the selected unit (with its fitted batteries) to another PROCESSING work order")
        self.change_wo_btn.clicked.connect(self.change_work_order)
        top.addWidget(self.change_wo_btn)
        top.addStretch()
        top.addWidget(QLabel("Serial:"))
        self.serial_filter = QLineEdit()
        self.serial_filter.setPlaceholderText("Filter serials")
        self.serial_filter.setMaximumWidth(180)
        self.serial_filter.textChanged.connect(self._apply_serial_filter)
        top.addWidget(self.serial_filter)
        self.count_label = QLabel('')
        top.addWidget(self.count_label)
        layout.addLayout(top)

        stations = QGroupBox("Stations")
        station_row = QHBoxLayout()
        self.station_ticks = {}
        for key, label in STATIONS:
            tick = QCheckBox(label)
            tick.setChecked(True)
            tick.toggled.connect(self._apply_column_visibility)
            station_row.addWidget(tick)
            self.station_ticks[key] = tick
        stations.setLayout(station_row)
        layout.addWidget(stations)

        self.table = QTableWidget()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.verticalHeader().setVisible(False)
        layout.addWidget(self.table, 1)

        self.setLayout(layout)
        self.render()

    # ------------------------------------------------------------------- data --

    def current_work_order(self):
        """The work order the operator picked, or None while the box shows its hint."""
        return self.work_order_combo.currentData()

    def reload_work_orders(self):
        """Refill the dropdown, keeping the choice when that work order still exists."""
        try:
            work_orders = database.fetch_work_orders()
        except Exception as e:
            self.log_signal.emit("Error", "Work order list failed", str(e))
            QMessageBox.critical(self, "Work order", f"Failed to load work orders: {e}")
            return

        chosen = self.current_work_order()
        self._statuses = {}
        self.work_order_combo.blockSignals(True)
        self.work_order_combo.clear()
        self.work_order_combo.addItem("Select a work order", None)
        for wo_id, model_id, name, status in work_orders:
            self._statuses[wo_id] = status
            text = f"{wo_id} - {name or model_id}"
            if status:
                text += f" ({status})"
            self.work_order_combo.addItem(text, wo_id)
        index = self.work_order_combo.findData(chosen) if chosen is not None else 0
        self.work_order_combo.setCurrentIndex(index if index >= 0 else 0)
        self.work_order_combo.blockSignals(False)
        self._update_status_buttons()

    def refresh(self):
        """Reload the work order list and the serials of the one on screen.

        Called when the tab is opened: the work order list is what changes while the
        operator is on another tab, and the selected table is rebuilt with it.
        """
        self.reload_work_orders()
        self.load_rows()

    def load_rows(self, *_args):
        """Read every serial of the selected work order and lay the grid out again."""
        self._update_status_buttons()
        work_order = self.current_work_order()
        if work_order is None:
            self.rows = []
            self.render()
            return
        try:
            self.rows = database.fetch_work_order_serials(work_order)
        except Exception as e:
            self.rows = []
            self.render()
            self.log_signal.emit("Error", "Work order load failed", str(e))
            QMessageBox.critical(self, "Work order", f"Failed to load {work_order}: {e}")
            return
        self.log_signal.emit("Info", "Work order",
                             f"{work_order}: {len(self.rows)} serials listed")
        self.render()

    # ------------------------------------------------------------------ grid --

    def render(self, *_args):
        """Draw every station column for the loaded rows; no database read.

        The rows already carry all six stations, so the grid is built once and a tick
        only hides or shows a column. Rebuilding every row per tick was noticeable on a
        work order with hundreds of serials.
        """
        headers = [SERIAL_COLUMN] + [label for _key, label in STATIONS]
        self.table.setUpdatesEnabled(False)
        try:
            self.table.clear()
            self.table.setColumnCount(len(headers))
            self.table.setHorizontalHeaderLabels(headers)
            self.table.setRowCount(len(self.rows))

            for row_index, row in enumerate(self.rows):
                self.table.setItem(row_index, 0, QTableWidgetItem(row['serial']))
                row_note = f"{row['model_id']} {row['model_name']} ({row['kind']})"
                if row['parent_serial']:
                    row_note += f", fitted in {row['parent_serial']}"
                for column, (key, _label) in enumerate(STATIONS, start=1):
                    item = QTableWidgetItem(station_cell(row, key))
                    item.setToolTip(row_note)
                    self.table.setItem(row_index, column, item)
        finally:
            self.table.setUpdatesEnabled(True)

        if self.rows:
            self.table.resizeColumnsToContents()
        if not self.rows:
            self.table.setToolTip("No serials for this work order"
                                  if self.current_work_order() else
                                  "Select a work order to list its serials")
        else:
            self.table.setToolTip('')
        self._apply_column_visibility()
        self._apply_serial_filter()

    def _apply_column_visibility(self, *_args):
        """Show the station columns whose tick is on; the rest stay loaded but hidden."""
        for column, (key, _label) in enumerate(STATIONS, start=1):
            self.table.setColumnHidden(column, not self.station_ticks[key].isChecked())

    def _apply_serial_filter(self, *_args):
        """Hide the serials that do not contain the filter text; say how many remain."""
        needle = self.serial_filter.text().strip().lower()
        shown = 0
        for row_index in range(self.table.rowCount()):
            item = self.table.item(row_index, 0)
            serial = item.text().lower() if item is not None else ''
            keep = not needle or needle in serial
            self.table.setRowHidden(row_index, not keep)
            if keep:
                shown += 1
        if not self.rows:
            self.count_label.setText('')
        elif needle:
            self.count_label.setText(f"{shown} of {len(self.rows)} serials")
        else:
            self.count_label.setText(f"{len(self.rows)} serials")

    def _update_status_buttons(self):
        """Complete / Cancel only apply to a work order that is still PROCESSING."""
        status = self._statuses.get(self.current_work_order())
        can_close = status == 'PROCESSING'
        self.complete_btn.setEnabled(can_close)
        self.cancel_btn.setEnabled(can_close)

    def change_work_order(self):
        """Move the selected serial (a unit, or a standalone battery) to another work order."""
        selected = self.table.currentRow()
        if selected < 0 or selected >= len(self.rows):
            QMessageBox.information(self, "Change Work Order", "Select a row first.")
            return
        serial = self.rows[selected]['serial']
        try:
            item = database.fetch_item(serial)
        except Exception as e:
            self.log_signal.emit("Error", "Change WO failed", str(e))
            QMessageBox.critical(self, "Change Work Order", str(e))
            return
        if item is None:
            QMessageBox.warning(self, "Change Work Order",
                                f"{serial} is not in the item table.")
            return
        summary = open_change_work_order_dialog(self, item[0], self.log_signal)
        if summary:
            self.refresh()

    def complete_work_order(self):
        """Complete button: close the selected PROCESSING work order as COMPLETED."""
        self._close_work_order('COMPLETED')

    def cancel_work_order(self):
        """Cancel button: close the selected PROCESSING work order as CANCELLED."""
        self._close_work_order('CANCELLED')

    def _close_work_order(self, status):
        """Move a PROCESSING work order to COMPLETED or CANCELLED, after a confirmation."""
        work_order = self.current_work_order()
        if work_order is None:
            return
        reply = QMessageBox.question(
            self, "Work order",
            f"Mark work order {work_order} as {status}?",
            QMessageBox.Yes | QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        try:
            affected = database.set_work_order_status(work_order, status)
        except Exception as e:
            self.log_signal.emit("Error", "Work order status failed", str(e))
            QMessageBox.critical(self, "Work order", f"Failed to update {work_order}: {e}")
            return
        if affected != 1:
            self.log_signal.emit("Warning", "Work order status rejected", work_order)
            QMessageBox.warning(
                self, "Work order",
                f"{work_order} is no longer PROCESSING; refresh and try again.")
        else:
            self.log_signal.emit("Update", "Success",
                                 f"Work order {work_order} -> {status}")
            QMessageBox.information(self, "Work order",
                                    f"Work order {work_order} is now {status}.")
        self.refresh()

    def export_csv(self):
        """Write the grid as shown - the ticked stations only - to a CSV file."""
        work_order = self.current_work_order()
        if work_order is None:
            QMessageBox.information(self, "Export", "Select a work order first.")
            return
        if not self.rows:
            QMessageBox.information(self, "Export", "No serials to export.")
            return
        stations = column_plan([key for key, tick in self.station_ticks.items()
                                if tick.isChecked()])
        headers = [SERIAL_COLUMN] + [label for _key, label in stations]
        rows = [[row['serial']] + [station_cell(row, key) for key, _label in stations]
                for row in self.rows]
        base = last_dir('export_csv') or str(APP_DIR)
        default = str(Path(base) /
                      f"work_order_{work_order}_{datetime.now():%Y%m%d_%H%M%S}.csv")
        path, _selected = QFileDialog.getSaveFileName(
            self, "Export work order", default, "CSV files (*.csv)")
        if not path:
            return
        try:
            write_csv(path, headers, rows)
        except OSError as e:
            self.log_signal.emit("Error", "Export failed", str(e))
            QMessageBox.critical(self, "Export", f"Export failed: {e}")
            return
        remember_dir('export_csv', str(Path(path).parent))
        self.log_signal.emit(
            "Export", "Success", f"Work order {work_order}, {len(rows)} serial(s) -> {path}")
        QMessageBox.information(
            self, "Export", f"Exported {len(rows)} serial(s) to:\n{path}")
