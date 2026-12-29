"""The Log page loads its history in one batch, newest entries last.

Offscreen Qt, no station, a temporary log file. Loading the CSV one row at a time
made the header re-measure the whole table for its ResizeToContents columns, which
put 2000 rows at about 30 seconds of FT start-up.

    env\\Scripts\\python.exe -m unittest discover -s apps/SkSB_FT/tests
"""
import csv
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt5.QtWidgets import QApplication

    import ui.log_tab as log_tab_module
    from ui.log_tab import LogTab

    QT_AVAILABLE = True
except Exception:                                   # pragma: no cover - no Qt here
    QT_AVAILABLE = False


@unittest.skipUnless(QT_AVAILABLE, "PyQt5 is not available")
class LogTabLoadTests(unittest.TestCase):
    """Loading the activity log: order, the entry cap and how long a full log takes."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        # The module's LOG_FILE is swapped for a temp file, and MAX_ENTRIES is
        # restored in tearDown in case a test lowered it.
        self.log_file = Path(self._tmp.name) / "activity_log.csv"
        self._original_log_file = log_tab_module.LOG_FILE
        self._original_max_entries = LogTab.MAX_ENTRIES
        log_tab_module.LOG_FILE = self.log_file

    def tearDown(self):
        log_tab_module.LOG_FILE = self._original_log_file
        LogTab.MAX_ENTRIES = self._original_max_entries
        self._tmp.cleanup()

    def write_log(self, rows):
        """Write an activity log with the real header and the given data rows."""
        with self.log_file.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(log_tab_module.HEADERS)
            writer.writerows(rows)

    @staticmethod
    def rows(count):
        """`count` log rows whose event text is numbered, so their order is checkable."""
        return [(f"2026-11-06 10:00:{index:02d}", "Station", f"event {index}", "")
                for index in range(count)]

    def test_it_shows_every_entry_in_order(self):
        self.write_log(self.rows(4))

        tab = LogTab()

        self.assertEqual(tab.table.rowCount(), 4)
        self.assertEqual([tab.table.item(row, 1).text() for row in range(4)],
                         ["Station"] * 4)
        self.assertEqual([tab.table.item(row, 2).text() for row in range(4)],
                         ["event 0", "event 1", "event 2", "event 3"])
        self.assertTrue(tab.table.updatesEnabled())

    def test_it_keeps_only_the_newest_entries(self):
        LogTab.MAX_ENTRIES = 3
        self.write_log(self.rows(6))

        tab = LogTab()

        self.assertEqual(tab.table.rowCount(), 3)
        self.assertEqual([tab.table.item(row, 2).text() for row in range(3)],
                         ["event 3", "event 4", "event 5"])

    def test_a_full_log_does_not_hold_up_the_window(self):
        # One row at a time took about 30 seconds for this many; the batch takes
        # milliseconds. The ceiling is loose so a slow machine cannot fail it.
        self.write_log(self.rows(LogTab.MAX_ENTRIES))

        started = time.perf_counter()
        tab = LogTab()
        elapsed = time.perf_counter() - started

        self.assertEqual(tab.table.rowCount(), LogTab.MAX_ENTRIES)
        self.assertLess(elapsed, 5.0)

    def test_a_missing_log_leaves_the_table_empty(self):
        tab = LogTab()

        self.assertEqual(tab.table.rowCount(), 0)


if __name__ == "__main__":
    unittest.main()
