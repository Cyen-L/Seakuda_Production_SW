# tab_log.py
"""Log page: shows and filters the activity log, fed by every other page's log_signal.

The entries are held in activity_log.csv (see logger.ActivityLogger); this page keeps
the last MAX_ENTRIES in a grid and can filter them by category or text.
"""
import csv
from pathlib import Path
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableWidget,
                             QTableWidgetItem, QPushButton, QHeaderView,
                             QAbstractItemView, QComboBox, QLabel, QLineEdit)

from logger import LOG_FILE, HEADERS

class LogTab(QWidget):
    """
    Display activity logs, supports clearing and auto-refresh.
    """

    MAX_ENTRIES = 2000

    def __init__(self):
        """Build the page and show the entries already in the log file."""
        super().__init__()
        self._logger = None
        self.init_ui()
        self.load_entries()

    def init_ui(self):
        """Lay out the Clear button, the category/text filter row and the log grid."""
        layout = QVBoxLayout()

        # Clear button
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(self.clear_entries)
        btn_layout.addWidget(self.clear_btn)
        layout.addLayout(btn_layout)

        filter_layout = QHBoxLayout()
        filter_layout.addWidget(QLabel("Category:"))
        self.category_combo = QComboBox()
        self.category_combo.addItem("All categories", None)
        self.category_combo.currentIndexChanged.connect(self._apply_filter)
        filter_layout.addWidget(self.category_combo)
        filter_layout.addWidget(QLabel("Filter:"))
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Any text")
        self.filter_edit.textChanged.connect(self._apply_filter)
        filter_layout.addWidget(self.filter_edit, 1)
        layout.addLayout(filter_layout)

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
        """The CSV logger, created on first use so opening the window only reads the file."""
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
        self._refresh_categories()
        self._apply_filter()
        self.table.scrollToBottom()

    def _add_entry_to_table(self, entry):
        """Append one entry at the bottom, dropping the oldest when MAX_ENTRIES is reached."""
        if self.table.rowCount() >= self.MAX_ENTRIES:
            self.table.removeRow(0)
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._set_row(row, entry)
        self._refresh_categories()
        self._apply_filter()
        self.table.scrollToBottom()

    def _refresh_categories(self):
        """Offer the categories present in the log, keeping the chosen one if it remains."""
        current = self.category_combo.currentData()
        categories = sorted({
            self.table.item(row, 1).text()
            for row in range(self.table.rowCount())
            if self.table.item(row, 1) is not None})
        self.category_combo.blockSignals(True)
        self.category_combo.clear()
        self.category_combo.addItem("All categories", None)
        for category in categories:
            self.category_combo.addItem(category, category)
        index = self.category_combo.findData(current)
        self.category_combo.setCurrentIndex(index if index >= 0 else 0)
        self.category_combo.blockSignals(False)

    def _apply_filter(self, *_args):
        """Hide rows whose category does not match the dropdown or whose text lacks the filter."""
        category = self.category_combo.currentData()
        needle = self.filter_edit.text().strip().lower()
        for row in range(self.table.rowCount()):
            texts = [self.table.item(row, col).text().lower()
                     if self.table.item(row, col) is not None else ''
                     for col in range(self.table.columnCount())]
            keep = ((category is None or texts[1] == str(category).lower())
                    and (not needle or any(needle in text for text in texts)))
            self.table.setRowHidden(row, not keep)

    def _set_row(self, row, entry):
        """Write one entry's cells into an existing row of the grid."""
        for col, value in enumerate(entry):
            item = QTableWidgetItem(str(value))
            if col == 0:  # Center the time column
                item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, col, item)

    def clear_entries(self):
        """Clear the table and the CSV file."""
        self.table.setRowCount(0)
        self._refresh_categories()
        self._get_logger().clear()