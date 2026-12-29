"""Where an operator run's result goes: the database, result/ and the note.

No hardware and no database: Station is built offscreen with its config functions
stubbed, the upload runs synchronously, and the files are checked in a temp folder.

    env\\Scripts\\python.exe -m unittest discover -s apps/SkSB_FT/tests
"""
import csv
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication  # noqa: E402

import config  # noqa: E402
import database  # noqa: E402
import offline  # noqa: E402
import station as station_module  # noqa: E402
from station import Station  # noqa: E402

VARIANT = {'test_type': 'functional', 'model': '905021', 'revision': '1'}


def _step_result():
    """One PASS step result, shaped like what the runner produces."""
    return SimpleNamespace(
        timestamp='2026-10-20 09:30:00', step_number=1, device='PSU1', action='SET',
        command='VOLT 3.3', result='PASS', measurement_items=['Voltage'],
        measurement_values=['3.3'], measurement_units=['V'], lower_limits=[3.1],
        upper_limits=[3.5], response='OK', info='', test_item='Power on',
        test_description='unit powers up')


def _run(item_id=42):
    """One finished run; item_id=None stands for a run that resolved no unit."""
    return SimpleNamespace(
        metadata={'ItemId': item_id, 'EmployeeID': 'E1', 'ProductSerial': 'SN-1'},
        start_time=datetime(2026, 10, 20, 9, 30, 0),
        results=[_step_result()])


def _run_now(call, on_success, on_error=None, parent=None):
    """Run the upload synchronously instead of on a QThread."""
    try:
        result = call()
    except Exception as exc:
        if on_error is not None:
            on_error(exc)
    else:
        on_success(result)


class StationSaveTests(unittest.TestCase):
    """Result routing of Station._save_run: database, result/ archive and note."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        # Every file the station writes lands under the temp folder: both the data
        # dir (upload queue) and the result dir (archive) are redirected, and the
        # config lookups are patched so no config.ini or variant.ini is needed.
        self.root = Path(self._tmp.name)
        self._data_dir = offline.paths.data_dir
        self._result_dir = offline.paths.result_dir
        offline.paths.data_dir = lambda: self.root / 'data'
        offline.paths.result_dir = lambda: self.root / 'result'

        self._patches = [
            mock.patch.object(config, 'load_variant', return_value=dict(VARIANT)),
            mock.patch.object(config, 'test_type', return_value='functional'),
            mock.patch.object(config, 'connection_check', return_value=True),
            mock.patch.object(config, 'start_on_scan', return_value=True),
            mock.patch.object(config, 'health_check_seconds', return_value=5.0),
            mock.patch.object(config, 'revision', return_value=1),
            mock.patch.object(station_module.tasks, 'run_in_background', side_effect=_run_now),
        ]
        for patcher in self._patches:
            patcher.start()

        self.station = Station()
        self.station.test_type = 'Functional'
        self.saved = []
        self.station.run_saved.connect(lambda ok, msg: self.saved.append((ok, msg)))

    def tearDown(self):
        for patcher in reversed(self._patches):
            patcher.stop()
        offline.paths.data_dir = self._data_dir
        offline.paths.result_dir = self._result_dir
        self._tmp.cleanup()

    def test_operator_run_is_archived_and_uploaded(self):
        with mock.patch.object(database, 'save_run', return_value=101) as save:
            self.station._save_run(_run(), 'PASS')

        save.assert_called_once()
        archive = self.root / 'result' / 'SN-1-261020093000.csv'
        assert archive.exists()
        with archive.open(newline='', encoding='utf-8') as f:
            rows = list(csv.DictReader(f))
        assert rows[0]['Step'] == '1' and rows[0]['Result'] == 'PASS'
        assert not (self.root / 'result' / offline.UNUPLOADED_NOTE).exists()
        assert not (self.root / 'data' / offline.RESULT_CSV).exists()
        assert self.saved[-1] == (True, 'saved as ft_result #101')

    def test_failed_upload_queues_archives_and_notes(self):
        error = ConnectionError('server closed the connection unexpectedly')
        with mock.patch.object(database, 'save_run', side_effect=error):
            self.station._save_run(_run(), 'FAIL')

        assert (self.root / 'result' / 'SN-1-261020093000.csv').exists()
        assert (self.root / 'data' / offline.RESULT_CSV).exists()
        assert (self.root / 'data' / offline.DETAIL_CSV).exists()

        note = self.root / 'result' / offline.UNUPLOADED_NOTE
        lines = note.read_text(encoding='utf-8').splitlines()
        assert lines[0].split('\t') == offline.UNUPLOADED_HEADER
        cells = lines[1].split('\t')
        assert cells[1] == 'SN-1'
        assert cells[2] == '2026-10-20 09:30:00'
        assert cells[3] == 'E1' and cells[4] == '42' and cells[5] == 'Functional'
        assert cells[6] == 'False' and 'server closed' in cells[7]
        assert self.saved[-1][0] is True and 'queued locally' in self.saved[-1][1]

    def test_a_run_without_a_unit_is_archived_and_noted_but_not_uploaded(self):
        with mock.patch.object(database, 'save_run') as save:
            self.station._save_run(_run(item_id=None), 'PASS')

        save.assert_not_called()
        assert (self.root / 'result' / 'SN-1-261020093000.csv').exists()
        lines = (self.root / 'result' / offline.UNUPLOADED_NOTE).read_text(
            encoding='utf-8').splitlines()
        cells = lines[1].split('\t')
        assert cells[1] == 'SN-1' and cells[4] == '' and 'no unit resolved' in cells[7]
        assert self.saved[-1] == (False, 'no unit resolved - the run was not saved')

    def _bench_station(self):
        """A station with the connection check off, i.e. bench mode (no database)."""
        with mock.patch.object(config, 'connection_check', return_value=False):
            station = Station()
        station.test_type = 'Functional'
        return station

    def test_bench_mode_keeps_runs_in_result_without_queueing(self):
        station = self._bench_station()
        saved = []
        station.run_saved.connect(lambda ok, msg: saved.append((ok, msg)))

        with mock.patch.object(database, 'save_run') as save:
            station._save_run(_run(), 'PASS')

        save.assert_not_called()
        assert (self.root / 'result' / 'SN-1-261020093000.csv').exists()
        assert not (self.root / 'data' / offline.RESULT_CSV).exists()
        assert not (self.root / 'result' / offline.UNUPLOADED_NOTE).exists()
        assert saved[-1][0] is True and 'result written to' in saved[-1][1]

    def test_bench_mode_trusts_the_scanned_serial(self):
        station = self._bench_station()
        self.assertTrue(station.bench)
        self.assertFalse(station.offline)

        events = []
        station.unit_resolved.connect(lambda unit, err: events.append((unit, err)))
        station.resolve_unit('SN-1')

        self.assertEqual(events[-1][1], '')
        self.assertEqual(events[-1][0]['serial'], 'SN-1')
        self.assertIsNone(events[-1][0]['id'])


if __name__ == '__main__':
    unittest.main()
