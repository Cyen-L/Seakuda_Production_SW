"""Engineer window smoke tests: BTS page order, buttons and inputs."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

import config  # noqa: E402
import paths  # noqa: E402
from engineer.window import EngineerWindow  # noqa: E402


class EngineerWindowTests(unittest.TestCase):
    """The engineer window's pages, as a BTS engineer would look for them."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        # Results in a temp folder and no device bindings from the real config.ini;
        # the window is shown so its widgets have laid themselves out.
        self._result_dir = paths.result_dir
        paths.result_dir = lambda: self.root / 'result'
        self._patch = mock.patch.object(config, 'load_device_bindings',
                                        return_value=[])
        self._patch.start()
        self.window = EngineerWindow()
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self._patch.stop()
        paths.result_dir = self._result_dir
        self._tmp.cleanup()

    def test_page_order_matches_bts(self):
        """The tab order is the BTS one, so a BTS engineer finds each page where expected."""
        tabs = [self.window.tabs.tabText(i)
                for i in range(self.window.tabs.count())]
        self.assertEqual(tabs, ["Connection", "Configuration", "Run", "Status",
                                "Manual", "History", "Log"])

    def test_configuration_page_previews_and_loads_programs(self):
        """Picking a file previews it (grey label); Load Config makes it current (green)."""
        panel = self.window.configuration_panel
        self.assertGreater(panel.config_combo.count(), 0)
        name = panel.config_combo.currentText()
        panel._on_config_selected(name)
        self.assertGreater(panel.steps_table.rowCount(), 0)
        self.assertGreater(panel.limits_table.rowCount(), 0)
        self.assertTrue(panel.current_config_label.text().startswith("Previewing:"))

        panel.load_selected_config()
        self.assertEqual(self.window.service.current_program, name)
        self.assertEqual(panel.current_config_label.text(),
                         f"Current config: {name}")

    def test_connection_page_has_bts_buttons_and_columns(self):
        panel = self.window.connection_panel
        self.assertEqual(panel.refresh_ports_btn.text(), "Refresh Ports")
        self.assertEqual(panel.auto_connect_btn.text(), "Auto Connect")
        self.assertEqual(panel.new_btn.text(), "New Connection")
        self.assertEqual(panel.disconnect_btn.text(), "Disconnect")
        self.assertFalse(panel.disconnect_btn.isEnabled())
        self.assertEqual(panel.device_table.columnCount(), 2)
        self.assertEqual(panel.device_table.horizontalHeaderItem(0).text(), "Device")

    def test_run_page_has_bts_fields_and_buttons(self):
        panel = self.window.run_panel
        self.assertEqual(panel.start_btn.text(), "Start Test")
        self.assertEqual(panel.stop_btn.text(), "Stop Test")
        self.assertEqual(panel.selective_btn.text(), "Selective Run")
        self.assertEqual(panel.debug_check.text(), "Debug Mode")
        self.assertEqual(panel.debug_start_edit.text(), "1")
        labels = [label.text() for label in panel.findChildren(QLabel)]
        for expected in ("Product ID", "Work Order", "Employee ID",
                         "Product Serial", "Starting Timestamp", "From Step"):
            self.assertIn(expected, labels)

    def test_manual_page_builds_psu_controls(self):
        """A connected PSU1 produces the PSU control buttons on the Manual page."""
        panel = self.window.manual_panel
        with mock.patch.object(
                self.window.service, 'connected_devices',
                return_value={'PSU1': {'port': 'COM1', 'params': {}, 'info': {}}}):
            panel.refresh_devices()
        self.assertEqual(panel.device_combo.currentText(), "PSU1")
        buttons = [button.text()
                   for button in panel.control_group.findChildren(QPushButton)]
        for expected in ("Set Voltage", "Set Current", "Output ON", "Output OFF",
                         "Read Voltage", "Read Current"):
            self.assertIn(expected, buttons)

    def test_history_page_has_bts_columns_and_button(self):
        panel = self.window.history_panel
        columns = [panel.table.horizontalHeaderItem(i).text()
                   for i in range(panel.table.columnCount())]
        self.assertEqual(columns, ["ProductID", "ProductSerial", "WorkOrder",
                                   "EmployeeID", "StartingTimestamp", "Result",
                                   "CSVPath"])
        self.assertEqual(panel.refresh_btn.text(), "Refresh History")

    def test_status_page_has_bq_and_fg_sections(self):
        panel = self.window.status_panel
        self.assertEqual(panel.refresh_btn.text(), "Refresh Now")
        self.assertIn('status_12', panel.bq_tables)
        self.assertTrue(panel.bq_tables)
        self.assertTrue(panel.fg_tables)


if __name__ == '__main__':
    unittest.main()
