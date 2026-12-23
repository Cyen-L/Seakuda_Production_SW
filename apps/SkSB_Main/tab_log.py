# tab_log.py
import csv
from pathlib import Path
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableWidget,
                             QTableWidgetItem, QPushButton, QHeaderView,
                             QAbstractItemView)

from logger import LOG_FILE, HEADERS

class LogTab(QWidget):
    """
    Display activity logs, supports clearing and auto-refresh.
    """

    MAX_ENTRIES = 2000

    def __init__(self):
        super().__init__()
        self._logger = None
        self.init_ui()
        self.load_entries()

    def init_ui(self):
        layout = QVBoxLayout()

        # Clear button
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(self.clear_entries)
        btn_layout.addWidget(self.clear_btn)
        layout.addLayout(btn_layout)

        # Table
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
        if self._logger is None:
            from logger import ActivityLogger
            self._logger = ActivityLogger()
        return self._logger

    def add_entry(self, category, event, details=""):
        """Add a new log entry (called externally) and refresh the table display."""
        entry = self._get_logger().add_entry(category, event, details)
        self._add_entry_to_table(entry)

    def load_entries(self):
        """Load existing logs from CSV into the table in one batch.

        Inserting row by row made the ResizeToContents columns re-measure the whole
        table on every insert; a full log of 2000 entries held the window up for
        seconds. The rows are laid out with repainting off and the row count set once.
        """
        try:
            with LOG_FILE.open("r", newline="", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                entries = [tuple(row.get(h, "") for h in HEADERS) for row in reader]
        except (OSError, csv.Error):
            return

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
        if self.table.rowCount() >= self.MAX_ENTRIES:
            self.table.removeRow(0)
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._set_row(row, entry)
        self.table.scrollToBottom()

    def _set_row(self, row, entry):
        for col, value in enumerate(entry):
            item = QTableWidgetItem(str(value))
            if col == 0:  # Center the time column
                item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, col, item)

    def clear_entries(self):
        """Clear the table and the CSV file."""
        self.table.setRowCount(0)
        self._get_logger().clear()