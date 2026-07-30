import csv
from pathlib import Path

from PyQt5.QtCore import QDateTime, Qt
from PyQt5.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView,
                             QPushButton, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)


class LogTab(QWidget):
    """Displays recent user actions and application events."""

    MAX_ENTRIES = 2000
    LOG_FILE = Path(__file__).with_name("activity_log.csv")
    HEADERS = ("Time", "Category", "Event", "Details")

    def __init__(self):
        super().__init__()
        self.init_ui()
        self.load_entries()

    def init_ui(self):
        layout = QVBoxLayout()

        button_layout = QHBoxLayout()
        button_layout.addStretch()
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(self.clear_entries)
        button_layout.addWidget(self.clear_btn)
        layout.addLayout(button_layout)

        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(self.HEADERS)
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
        timestamp = QDateTime.currentDateTime().toString("yyyy-MM-dd HH:mm:ss")
        entry = (timestamp, str(category), str(event), str(details))
        self._add_entry_to_table(entry)
        self._append_entry(entry)

    def load_entries(self):
        try:
            with self.LOG_FILE.open("r", newline="", encoding="utf-8") as file:
                entries = [
                    tuple(row.get(header, "") for header in self.HEADERS)
                    for row in csv.DictReader(file)
                ]
        except (OSError, csv.Error):
            return

        for entry in entries[-self.MAX_ENTRIES:]:
            self._add_entry_to_table(entry)

    def _add_entry_to_table(self, entry):
        row = self.table.rowCount()
        self.table.insertRow(row)

        for column, value in enumerate(entry):
            item = QTableWidgetItem(str(value))
            if column == 0:
                item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, column, item)

        while self.table.rowCount() > self.MAX_ENTRIES:
            self.table.removeRow(0)
        self.table.scrollToBottom()

    def _append_entry(self, entry):
        try:
            file_exists = self.LOG_FILE.exists()
            with self.LOG_FILE.open("a", newline="", encoding="utf-8") as file:
                writer = csv.writer(file)
                if not file_exists:
                    writer.writerow(self.HEADERS)
                writer.writerow(entry)
        except OSError:
            pass

    def clear_entries(self):
        self.table.setRowCount(0)
        try:
            with self.LOG_FILE.open("w", newline="", encoding="utf-8") as file:
                csv.writer(file).writerow(self.HEADERS)
        except OSError:
            pass