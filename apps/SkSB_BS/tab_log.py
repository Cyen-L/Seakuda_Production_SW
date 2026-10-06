# Import libraries
import csv
from pathlib import Path
from PyQt5.QtCore import QDateTime, Qt
from PyQt5.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

# Import local modules
from utils import data_dir

class LogTab(QWidget):
    """
    Displays recent user actions and application events.
    """

    # Define maximum number of log entries to display, path to the log file, and the headers for the log table.
    MAX_ENTRIES = 2000
    LOG_FILE = Path(data_dir()) / "activity_log.csv"
    HEADERS = ("Time", "Category", "Event", "Details")

    def __init__(self):
        super().__init__()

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

        # Retrieve the current timestamp
        timestamp = QDateTime.currentDateTime().toString("yyyy-MM-dd HH:mm:ss")

        # Generate a new log entry as a tuple
        entry = (timestamp, str(category), str(event), str(details))

        # Add the new log entry to the table and append it to the CSV file for persistence
        self._add_entry_to_table(entry)
        self._append_entry(entry)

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

    def _append_entry(self, entry):
        """
        Append a new log entry to the CSV file for persistence.
        """

        try:

            # Check if the log file exists
            file_exists = self.LOG_FILE.exists()

            # Read the existing log entries from the CSV file and append the new entry, creating the file if it does not exist.
            with self.LOG_FILE.open("a", newline="", encoding="utf-8") as file:
                writer = csv.writer(file)
                if not file_exists:
                    writer.writerow(self.HEADERS)
                writer.writerow(entry)

        # Handle the case where the log file cannot be written to by simply passing, avoiding raising an exception.
        except OSError:
            pass

    def clear_entries(self):
        """
        Clear all log entries from the table and reset the log file.
        """

        # Clear all rows from the table widget to remove displayed log entries
        self.table.setRowCount(0)

        try:

            # Overwrite the log file with only the headers, effectively clearing all previous log entries.
            with self.LOG_FILE.open("w", newline="", encoding="utf-8") as file:
                csv.writer(file).writerow(self.HEADERS)

        # Handle the case where the log file cannot be cleared by simply passing, avoiding raising an exception.
        except OSError:
            pass