"""The live step table on the Run page.

Ported from BTS's StepTable: one row per executed step, coloured by outcome, so
the operator can see where a run stopped at a glance.
"""
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QAbstractItemView, QHeaderView, QTableWidget,
                             QTableWidgetItem)

COLUMNS = ("Time", "Step", "Test Item", "Description", "Lower Limit",
           "Higher Limit", "Measurement", "Result")

# Row colours: the same language the rest of the line uses - green passed,
# red failed, amber for a step with nothing to judge.
PASS_COLOUR = QColor("#c8e6c9")
FAIL_COLOUR = QColor("#ffcdd2")
NA_COLOUR = QColor("#fff9c4")

_WIDTHS = {
    "Time": 70,
    "Step": 50,
    "Test Item": 200,
    "Description": 260,
    "Lower Limit": 90,
    "Higher Limit": 90,
    "Measurement": 180,
    "Result": 70,
}


class StepTable(QTableWidget):
    """Read-only table of the steps of the current run."""

    def __init__(self, parent=None):
        """Empty table with the fixed column set and per-column widths below."""
        super().__init__(0, len(COLUMNS), parent)
        self.setHorizontalHeaderLabels(COLUMNS)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setAlternatingRowColors(False)
        self.verticalHeader().setVisible(False)
        for index, column in enumerate(COLUMNS):
            self.setColumnWidth(index, _WIDTHS[column])
        self.horizontalHeader().setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.Fixed)

    def clear_rows(self):
        """Drop every row; called when a new run starts on the page."""
        self.setRowCount(0)

    def add_step(self, step_result):
        """Append one executed step and colour the row by its outcome."""
        row = self.rowCount()
        self.insertRow(row)
        for column, value in enumerate(self._values(step_result)):
            item = QTableWidgetItem(str(value))
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            if column in (1, 7):
                item.setTextAlignment(Qt.AlignCenter)
            self.setItem(row, column, item)

        colour = {"PASS": PASS_COLOUR, "FAIL": FAIL_COLOUR}.get(step_result.result, NA_COLOUR)
        for column in range(len(COLUMNS)):
            self.item(row, column).setBackground(colour)
        self.scrollToBottom()

    @staticmethod
    def _values(step_result):
        """The eight display strings for one step result, in COLUMNS order."""
        measurements = ", ".join(
            f"{item}={value}{(' ' + unit) if unit else ''}"
            for item, value, unit in zip(step_result.measurement_items,
                                         step_result.measurement_values,
                                         step_result.measurement_units)
        )
        return (
            step_result.timestamp.split(" ")[-1],
            step_result.step_number,
            step_result.test_item,
            step_result.test_description,
            _join_limits(step_result.lower_limits),
            _join_limits(step_result.upper_limits),
            measurements,
            step_result.result,
        )


def _join_limits(values):
    """Join the per-measurement limits into one cell; a blank limit shows as empty."""
    return ", ".join("" if value is None else str(value) for value in values)
