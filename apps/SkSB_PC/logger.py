# logger.py
import csv

from PyQt5.QtCore import QDateTime

import paths

LOG_FILE = paths.data_dir() / "activity_log.csv"
HEADERS = ("Time", "Category", "Event", "Details")

class ActivityLogger:
    """Manages writing logs to a CSV file and provides an interface for adding entries."""

    def __init__(self):
        # Ensure the file exists and contains headers
        if not LOG_FILE.exists():
            self._write_header()

    def _write_header(self):
        try:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(HEADERS)
        except OSError:
            pass

    def add_entry(self, category, event, details=""):
        """Add a log entry with the current timestamp."""
        timestamp = QDateTime.currentDateTime().toString("yyyy-MM-dd HH:mm:ss")
        entry = (timestamp, str(category), str(event), str(details))
        try:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("a", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(entry)
        except OSError:
            pass
        return entry  # Return the tuple for display purposes
