"""The Run page in PCBA mode: no operator, no unit lookup, no upload.

Offscreen Qt and no station: a stub stands in for the Station, so the page's own
rules - which fields are offered, what holds Start back, what a run is handed - are
checked on their own.

    env\\Scripts\\python.exe -m unittest discover -s apps/SkSB_FT/tests
"""
import os
import sys
import unittest
from types import SimpleNamespace

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt5.QtCore import QObject, pyqtSignal
    from PyQt5.QtWidgets import QApplication, QLabel

    import ui.run_tab as run_tab_module
    from ui.run_tab import RunTab

    QT_AVAILABLE = True
except Exception:                                   # pragma: no cover - no Qt here
    QT_AVAILABLE = False


if QT_AVAILABLE:
    PROGRAM = {'name': 'test_step/PCBA/410028.csv', 'steps': [], 'tokens': [],
               'missing_limits': []}
    BOARD = {'id': None, 'serial': '4100229999990010', 'model_id': '410028',
             'model_name': '410028', 'work_order_id': ''}

    class StubStation(QObject):
        """What the Run page asks of the Station, and nothing else."""

        program_ready = pyqtSignal(object)
        program_error = pyqtSignal(str)
        connection_changed = pyqtSignal(object)
        employees_ready = pyqtSignal(object)
        unit_resolved = pyqtSignal(object, str)
        step_completed = pyqtSignal(object)
        progress = pyqtSignal(int)
        run_state_changed = pyqtSignal(bool)
        run_finished = pyqtSignal(object, str)
        run_saved = pyqtSignal(bool, str)
        start_refused = pyqtSignal(str)
        wait_message = pyqtSignal(str)

        def __init__(self, offline, bench=False):
            super().__init__()
            self.offline = offline
            self.bench = bench
            self.check_connections = False      # the devices do not hold Start back
            self.start_on_scan = True
            self.health_check_seconds = 5.0
            self.runs = []

        def resolve_unit(self, serial):
            """Answer at once with the fixed board, as a successful lookup would."""
            self.unit_resolved.emit(dict(BOARD, serial=serial), "")

        def start_run(self, employee_id, product_serial, item, work_order, product_id):
            """Record the arguments instead of running, and say it started."""
            self.runs.append({'employee_id': employee_id, 'product_serial': product_serial,
                              'item': item, 'work_order': work_order,
                              'product_id': product_id})
            return True

        def stop_run(self):
            """Nothing to stop in the stub."""
            pass


@unittest.skipUnless(QT_AVAILABLE, "PyQt5 is not available")
class RunTabModeTests(unittest.TestCase):
    """What the Run page offers and sends in PCBA, released and bench modes."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # RunTab reads variant.ini's revision to decide whether Start may be enabled;
        # a fixed number keeps the test independent of the checkout's variant.ini.
        self._revision = run_tab_module.configured_revision
        run_tab_module.configured_revision = lambda: 1

    def tearDown(self):
        run_tab_module.configured_revision = self._revision

    def build(self, offline):
        """A RunTab over a StubStation in the given mode, with PROGRAM loaded."""
        station = StubStation(offline)
        tab = RunTab(station)
        station.program_ready.emit(PROGRAM)
        return station, tab

    def test_the_operator_fields_are_disabled_and_the_serial_is_not(self):
        """PCBA mode greys the operator/product fields but still takes a scan."""
        _station, tab = self.build(offline=True)

        self.assertFalse(tab.employee_combo.isEnabled())
        self.assertFalse(tab.product_id_label.isEnabled())
        self.assertFalse(tab.work_order_label.isEnabled())
        self.assertTrue(tab.serial_edit.isEnabled())

    def test_start_does_not_wait_for_an_operator(self):
        _station, tab = self.build(offline=True)

        self.assertTrue(tab.start_button.isEnabled())
        self.assertEqual(tab._blocking_reason(), "")

    def test_a_released_station_still_needs_an_operator(self):
        _station, tab = self.build(offline=False)

        self.assertTrue(tab.employee_combo.isEnabled())
        self.assertTrue(tab.product_id_label.isEnabled())
        self.assertFalse(tab.start_button.isEnabled())
        self.assertEqual(tab._blocking_reason(), "Select the operator")

    def test_the_page_says_the_database_is_off(self):
        _station, tab = self.build(offline=True)
        labels = [widget.text() for widget in tab.findChildren(QLabel)]

        self.assertTrue(any("PCBA MODE" in text for text in labels))

    def test_a_bench_station_needs_no_operator_and_says_so(self):
        station = StubStation(offline=False, bench=True)
        tab = RunTab(station)
        station.program_ready.emit(PROGRAM)
        labels = [widget.text() for widget in tab.findChildren(QLabel)]

        self.assertTrue(any("CONNECTION CHECK OFF" in text for text in labels))
        self.assertTrue(tab.start_button.isEnabled())
        self.assertEqual(tab._blocking_reason(), "")

    def test_the_idle_hint_uses_the_configured_interval(self):
        station = StubStation(offline=True)
        station.check_connections = True
        station.health_check_seconds = 2.5
        tab = RunTab(station)

        self.assertEqual(tab._idle_hint(),
                         "Checked every 2.5 s - all devices must be green to start")

    def test_a_deferred_device_does_not_hold_start_back(self):
        """LCD_DATA is powered by the run itself, so it cannot be up before Start."""
        station = StubStation(offline=True)
        station.check_connections = True
        tab = RunTab(station)
        station.program_ready.emit(dict(PROGRAM, tokens=["PSU1", "LCD_DATA"],
                                        deferred_tokens=["LCD_DATA"]))

        station.connection_changed.emit({"PSU1": (True, "ok"),
                                         "LCD_DATA": (False, "not connected")})

        self.assertTrue(tab.start_button.isEnabled())
        row = tab._row_for("LCD_DATA")
        self.assertEqual(tab.connection_table.item(row, 1).text(), "Waiting for power")

    def test_a_missing_device_that_is_not_deferred_still_holds_start_back(self):
        station = StubStation(offline=True)
        station.check_connections = True
        tab = RunTab(station)
        station.program_ready.emit(dict(PROGRAM, tokens=["PSU1", "LCD_DATA"],
                                        deferred_tokens=["LCD_DATA"]))

        station.connection_changed.emit({"PSU1": (False, "not connected"),
                                         "LCD_DATA": (False, "not connected")})

        self.assertFalse(tab.start_button.isEnabled())
        self.assertEqual(tab._blocking_reason(), "Not every device is connected")

    def test_a_run_names_the_scanned_serial_and_no_operator(self):
        """Start hands the station the scans' serial and no operator in PCBA mode."""
        station, tab = self.build(offline=True)
        station.unit_resolved.emit(BOARD, "")
        tab.on_start()

        self.assertEqual(station.runs[0]['product_serial'], BOARD['serial'])
        self.assertIsNone(station.runs[0]['employee_id'])
        self.assertEqual(tab.product_id_label.text(), "-")
        self.assertEqual(tab.work_order_label.text(), "-")

    def test_a_finished_run_does_not_reuse_the_previous_units_serial(self):
        """The next Start runs the serial in the box, not the one the last run used."""
        station, tab = self.build(offline=True)
        station.unit_resolved.emit(BOARD, "")
        tab.on_start()
        station.run_state_changed.emit(True)
        station.run_state_changed.emit(False)
        station.run_finished.emit(SimpleNamespace(metadata={}), "PASS")

        tab.serial_edit.setText("NEXT-UNIT-0001")
        tab.on_start()

        self.assertEqual(station.runs[-1]['product_serial'], "NEXT-UNIT-0001")

    def test_a_finished_run_clears_the_resolved_unit(self):
        station, tab = self.build(offline=True)
        station.unit_resolved.emit(BOARD, "")
        tab.on_start()
        station.run_state_changed.emit(True)
        station.run_state_changed.emit(False)
        station.run_finished.emit(SimpleNamespace(metadata={}), "PASS")

        tab.on_start()

        self.assertEqual(len(station.runs), 1)
        self.assertEqual(tab.status_label.text(), "Scan a unit serial to start")

    def test_a_finished_run_hands_the_focus_back_to_the_scan_box(self):
        """The next unit is scanned on its own, so a FAIL must not leave focus on Start."""
        station, tab = self.build(offline=True)
        tab.show()
        tab.activateWindow()
        QApplication.processEvents()
        tab.start_button.setFocus()
        QApplication.processEvents()

        station.run_state_changed.emit(True)
        station.run_state_changed.emit(False)
        station.run_finished.emit(SimpleNamespace(metadata={}), "FAIL")
        QApplication.processEvents()

        self.assertTrue(tab.serial_edit.hasFocus())
        tab.close()


if __name__ == "__main__":
    unittest.main()
