# tab_log.py
"""Log tab of the polarity checker: shows the shared activity_log.csv and can clear it."""
import csv
from pathlib import Path
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableWidget,
                             QTableWidgetItem, QPushButton, QHeaderView,
                             QAbstractItemView)

from logger import LOG_FILE, HEADERS

class LogTab(QWidget):
    """
    Display activity logs, support clearing and auto-refresh.
    """

    MAX_ENTRIES = 2000

    def __init__(self):
        super().__init__()
        self.init_ui()
        self.load_entries()

    def init_ui(self):
        """Build the table view and the Clear button."""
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

    def add_entry(self, category, event, details=""):
        """Add a new log entry (called externally) and refresh the table display."""
        # Import the global logger instance from the logger module (defined later)
        from logger import ActivityLogger
        logger = ActivityLogger()
        entry = logger.add_entry(category, event, details)
        self._add_entry_to_table(entry)

    def load_entries(self):
        """Load existing logs from the CSV file into the table."""
        try:
            with LOG_FILE.open("r", newline="", encoding="utf-8") as f:
                # Skip the header
                reader = csv.DictReader(f)
                entries = [tuple(row.get(h, "") for h in HEADERS) for row in reader]
        except (OSError, csv.Error):
            return

        # Only display the most recent MAX_ENTRIES entries
        for entry in entries[-self.MAX_ENTRIES:]:
            self._add_entry_to_table(entry)

    def _add_entry_to_table(self, entry):
        """Append one entry as a table row, trimming the oldest rows past MAX_ENTRIES."""
        row = self.table.rowCount()
        self.table.insertRow(row)
        for col, value in enumerate(entry):
            item = QTableWidgetItem(str(value))
            if col == 0:  # Time column centered
                item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, col, item)

        # Limit the number of rows
        while self.table.rowCount() > self.MAX_ENTRIES:
            self.table.removeRow(0)

        self.table.scrollToBottom()

    def clear_entries(self):
        """Clear all log entries from the table and the CSV file."""
        self.table.setRowCount(0)
        try:
            with LOG_FILE.open("w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(HEADERS)
        except OSError:
            pass