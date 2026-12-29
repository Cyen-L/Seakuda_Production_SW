"""The Log tab: renders the shared activity log and appends new entries to the CSV."""
# Import libraries
import csv
from pathlib import Path
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

# Import local modules
from utils import data_dir
from shared.activity_log import ActivityLogger, HEADERS as LOG_HEADERS

class LogTab(QWidget):
    """
    Displays recent user actions and application events.
    """

    # Define maximum number of log entries to display, path to the log file, and the headers for the log table.
    MAX_ENTRIES = 2000
    LOG_FILE = Path(data_dir()) / "activity_log.csv"
    HEADERS = LOG_HEADERS

    def __init__(self):
        """Open the shared log writer, build the table and load the existing entries."""
        super().__init__()

        # The CSV persistence is handled by the shared writer; this class only renders it.
        self._logger = ActivityLogger(self.LOG_FILE)

        # Initialize the user interface and load existing log entries from the CSV file.
        self.init_ui()

        # Load existing log entries from the CSV file into the table for display.
        self.load_entries()

    def init_ui(self):
        """
        Create the log table and the clear button for user interaction.
        """

        # Initialize the main layout for the log tab
        layout = QVBoxLayout()

        # Create a horizontal layout for the clear button to allow users to clear the log entries
        button_layout = QHBoxLayout()
        button_layout.addStretch()
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(self.clear_entries)
        button_layout.addWidget(self.clear_btn)
        layout.addLayout(button_layout)

        # Create the table widget to display the log entries with appropriate settings for user interaction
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

        # Add the table widget to the main layout and set the layout for the log tab
        layout.addWidget(self.table)

        # Set the layout for the log tab to the main layout containing the clear button and the log table
        self.setLayout(layout)

    def add_entry(self, category, event, details=""):
        """
        Add a new log entry with the specified category, event, and optional details.
        """

        # Persist the entry (the shared writer supplies the timestamp) and show it in the table.
        entry = self._logger.add_entry(category, event, details)
        self._add_entry_to_table(entry)

    def load_entries(self):
        """
        Load existing log entries from the CSV file and display them in the table.
        """

        try:

            # Read the log entries from the CSV file and store them in a list of tuples
            with self.LOG_FILE.open("r", newline="", encoding="utf-8") as file:
                entries = [tuple(row.get(header, "") for header in self.HEADERS)for row in csv.DictReader(file)]

        # Handle the case where the log file does not exist or cannot be read by returning early without raising an exception.
        except (OSError, csv.Error):
            return

        # Populate the table with the most recent log entries, up to the maximum number of entries defined.
        for entry in entries[-self.MAX_ENTRIES:]:
            self._add_entry_to_table(entry)

    def _add_entry_to_table(self, entry):
        """
        Add a new log entry to the table widget for display.
        """

        # Get the current number of rows in the table and insert a new row for the log entry
        row = self.table.rowCount()
        self.table.insertRow(row)

        # Populate the new row with the log entry data, centering the text in each cell for better readability.
        for column, value in enumerate(entry):
            item = QTableWidgetItem(str(value))
            if column == 0:
                item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, column, item)

        # Remove the oldest log entries if the number of rows exceeds the maximum allowed entries
        while self.table.rowCount() > self.MAX_ENTRIES:
            self.table.removeRow(0)

        # Scroll to the bottom of the table to show the most recent log entry
        self.table.scrollToBottom()

    def clear_entries(self):
        """
        Clear all log entries from the table and reset the log file.
        """

        # Clear all rows from the table widget to remove displayed log entries
        self.table.setRowCount(0)

        # Reset the log file back to just its header row.
        self._logger.clear()
