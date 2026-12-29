"""Shared CSV activity log used by the workstation applications.

Every entry is one row of (Time, Category, Event, Details). The file is created
with its header on first use. The owning application decides where the file
lives by passing its path in, so the same writer serves all workstations.
"""
import csv
from datetime import datetime
from pathlib import Path

HEADERS = ("Time", "Category", "Event", "Details")


class ActivityLogger:
    """Append rows to a CSV activity log, creating the file with its header."""

    def __init__(self, log_file, headers=HEADERS):
        """Bind to log_file and create it with its header row if it does not exist yet."""
        self.log_file = Path(log_file)
        self.headers = headers
        self._ensure_header()

    def _open(self, mode):
        """Open the log for reading/writing, creating the parent folder first."""
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        return self.log_file.open(mode, newline="", encoding="utf-8")

    def _ensure_header(self):
        """Write the header row when the file is new; failures are ignored on purpose."""
        try:
            if not self.log_file.exists():
                with self._open("w") as f:
                    csv.writer(f).writerow(self.headers)
        except OSError:
            pass

    def add_entry(self, category, event, details=""):
        """Append one entry with the current timestamp and return it as a tuple.

        A write failure is swallowed: the log is diagnostic and must never break the
        station action being logged.
        """
        entry = (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                 str(category), str(event), str(details))
        try:
            with self._open("a") as f:
                csv.writer(f).writerow(entry)
        except OSError:
            pass
        return entry

    def clear(self):
        """Truncate the log, leaving only the header row."""
        try:
            with self._open("w") as f:
                csv.writer(f).writerow(self.headers)
        except OSError:
            pass
