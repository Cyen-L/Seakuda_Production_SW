"""The Log page: the station's activity log, one CSV row per entry.

The page owns the log file - it is the only writer - so every event the station
reports lands in `data/activity_log.csv` once, and the table shows it straight
away.
"""
import csv
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView,
                             QPushButton, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)

from logger import LOG_FILE, HEADERS


class LogTab(QWidget):
    """Show the activity log, with a Clear button and a bounded table."""

    MAX_ENTRIES = 2000

    def __init__(self):
        """Build the page, then fill the table with whatever the log holds."""
        super().__init__()
        # The ActivityLogger is created lazily: the widget can be built (and shown by
        # a test) without the logger module being importable yet.
        self._logger = None
        self.init_ui()
        self.load_entries()

    def init_ui(self):
        """Create the Clear button and the read-only log table."""
        layout = QVBoxLayout()

        button_row = QHBoxLayout()
        button_row.addStretch()
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(self.clear_entries)
        button_row.addWidget(self.clear_btn)
        layout.addLayout(button_row)

        self.table = QTableWidget()
        self.table.setColumnCount(len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)

        layout.addWidget(self.table)
        self.setLayout(layout)

    def _get_logger(self):
        """The shared ActivityLogger, created on first use."""
        if self._logger is None:
            from logger import ActivityLogger
            self._logger = ActivityLogger()
        return self._logger

    def add_entry(self, category, event, details=""):
        """Write one entry to the log file and show it."""
        entry = self._get_logger().add_entry(category, event, details)
        self._add_entry_to_table(entry)

    def load_entries(self):
        """Load the existing log into the table."""
        try:
            with LOG_FILE.open("r", newline="", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                entries = [tuple(row.get(header, "") for header in HEADERS) for row in reader]
        except (OSError, csv.Error):
            return

        # One batch, not one row at a time: every insert made the header re-measure
        # the whole table for the ResizeToContents columns, and 2000 rows took about
        # 30 seconds before the window appeared.
        entries = entries[-self.MAX_ENTRIES:]
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(entries))
            for row, entry in enumerate(entries):
                self._set_row(row, entry)
        finally:
            self.table.setUpdatesEnabled(True)
        self.table.scrollToBottom()

    def _add_entry_to_table(self, entry):
        """Append one entry, keeping the table bounded to MAX_ENTRIES."""
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._set_row(row, entry)

        while self.table.rowCount() > self.MAX_ENTRIES:
            self.table.removeRow(0)
        self.table.scrollToBottom()

    def _set_row(self, row, entry):
        """Drop one tuple of CSV values into `row`, timestamp centred."""
        for column, value in enumerate(entry):
            item = QTableWidgetItem(str(value))
            if column == 0:
                item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, column, item)

    def clear_entries(self):
        """Clear the table and truncate the log file back to its header."""
        self.table.setRowCount(0)
        self._get_logger().clear()
