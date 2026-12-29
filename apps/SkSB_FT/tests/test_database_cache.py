"""Offline lookup cache: employee and product item rows survive a database outage."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import psycopg2

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication  # noqa: E402

import config  # noqa: E402
import database  # noqa: E402
import paths  # noqa: E402
import station as station_module  # noqa: E402
from station import Station  # noqa: E402

OUTAGE = psycopg2.OperationalError('connection to server failed')


class FakeCursor:
    """Answers the cache sync's three queries from a FakeConnection's fixed rows."""

    def __init__(self, conn):
        self.conn = conn
        self._all = []
        self._one = None

    def execute(self, sql, params=None):
        # The fake recognises each query by a fragment of its SQL and serves the
        # matching canned result; anything else fails so a new query cannot pass
        # unnoticed.
        self.conn.queries.append((sql, params))
        lowered = ' '.join(sql.lower().split())
        if 'from employee' in lowered:
            self._all = list(self.conn.employees)
        elif 'from item i' in lowered and 'i.serial = %s' in lowered:
            self._all = []
            self._one = self.conn.items_by_serial.get(params[0])
        elif 'from item i' in lowered:
            self._all = list(self.conn.items)
        else:
            raise AssertionError(f'unexpected query: {sql}')

    def fetchall(self):
        return list(self._all)

    def fetchone(self):
        return self._one

    def close(self):
        pass


class FakeConnection:
    """The two cache tables as plain tuples, indexed by serial like the real item table."""

    def __init__(self, employees=None, items=None):
        self.employees = employees or []
        self.items = items or []
        self.items_by_serial = {row[1]: row for row in self.items}
        self.queries = []

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        pass


def _run_now(call, on_success, on_error=None, parent=None):
    """Run a background task inline instead of on a QThread, so the test can wait."""
    try:
        result = call()
    except Exception as exc:
        if on_error is not None:
            on_error(exc)
    else:
        on_success(result)


class DatabaseCacheTests(unittest.TestCase):
    """The cache files written on a successful sync and read back on an outage."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        # The cache files are written under data_dir, so both app folders point at
        # the temp folder for the duration of one test.
        self._data_dir = paths.data_dir
        self._result_dir = paths.result_dir
        paths.data_dir = lambda: self.root / 'data'
        paths.result_dir = lambda: self.root / 'result'

    def tearDown(self):
        paths.data_dir = self._data_dir
        paths.result_dir = self._result_dir
        self._tmp.cleanup()

    def _sync(self):
        """Run sync_cache against one employee and one item; returns the fake connection."""
        conn = FakeConnection(
            employees=[('E1', 'Alice')],
            items=[(42, 'SN-1', '905021', 'Product Model', 'WO1')],
        )
        with mock.patch.object(database, 'get_connection', return_value=conn):
            outcome = database.sync_cache()
        self.assertEqual(outcome, (1, 1))
        return conn

    def test_sync_cache_writes_employee_and_product_item_files(self):
        conn = self._sync()
        self.assertEqual(len(conn.queries), 2)
        self.assertIn('m.kind = %s', conn.queries[1][0])
        self.assertEqual(conn.queries[1][1], ('product',))
        self.assertTrue((self.root / 'data' / database.EMPLOYEE_CACHE).exists())
        self.assertTrue((self.root / 'data' / database.ITEM_CACHE).exists())

    def test_offline_lookup_uses_cache_when_database_is_down(self):
        self._sync()
        with mock.patch.object(database, 'get_connection', side_effect=OUTAGE):
            employees = database.fetch_employees()
            item = database.fetch_item('SN-1')
        self.assertEqual(employees, [('E1', 'Alice')])
        self.assertEqual(item, (42, 'SN-1', '905021', 'Product Model', 'WO1'))

    def test_offline_lookup_miss_explains_offline_cache(self):
        self._sync()
        with mock.patch.object(database, 'get_connection', side_effect=OUTAGE):
            with self.assertRaises(RuntimeError) as caught:
                database.fetch_item('SN-UNKNOWN')
        self.assertIn('not in the local item cache', str(caught.exception))
        self.assertIn('database unreachable', str(caught.exception))

    def test_offline_lookup_without_cache_says_to_connect_once(self):
        with mock.patch.object(database, 'get_connection', side_effect=OUTAGE):
            with self.assertRaises(RuntimeError) as employees_error:
                database.fetch_employees()
            with self.assertRaises(RuntimeError) as item_error:
                database.fetch_item('SN-1')
        self.assertIn('no local employee cache yet', str(employees_error.exception))
        self.assertIn('no local item cache yet', str(item_error.exception))

    def test_online_employee_fetch_fills_the_cache(self):
        conn = FakeConnection(employees=[('E1', 'Alice')])
        with mock.patch.object(database, 'get_connection', return_value=conn):
            self.assertEqual(database.fetch_employees(), [('E1', 'Alice')])
        with mock.patch.object(database, 'get_connection', side_effect=OUTAGE):
            self.assertEqual(database.fetch_employees(), [('E1', 'Alice')])

    def test_non_connection_errors_are_not_hidden(self):
        error = psycopg2.ProgrammingError('bad SQL')
        with mock.patch.object(database, 'get_connection', side_effect=error):
            with self.assertRaises(psycopg2.ProgrammingError):
                database.fetch_item('SN-1')

    def test_station_resolves_scanned_serial_from_cache_when_database_is_down(self):
        self._sync()
        patches = [
            mock.patch.object(config, 'load_variant',
                              return_value={'test_type': 'functional',
                                            'model': '905021', 'revision': '1'}),
            mock.patch.object(config, 'test_type', return_value='Functional'),
            mock.patch.object(config, 'connection_check', return_value=True),
            mock.patch.object(config, 'start_on_scan', return_value=True),
            mock.patch.object(config, 'health_check_seconds', return_value=5.0),
            mock.patch.object(config, 'revision', return_value=1),
            mock.patch.object(station_module.tasks, 'run_in_background',
                              side_effect=_run_now),
            mock.patch.object(database, 'get_connection', side_effect=OUTAGE),
        ]
        for patcher in patches:
            patcher.start()
        self.addCleanup(lambda: [p.stop() for p in reversed(patches)])
        station = Station()
        station.expected_model = '905021'
        events = []
        station.unit_resolved.connect(lambda item, error: events.append((item, error)))

        station.resolve_unit('SN-1')

        self.assertEqual(events[-1][1], '')
        self.assertEqual(events[-1][0]['id'], 42)
        self.assertEqual(events[-1][0]['serial'], 'SN-1')
        self.assertEqual(events[-1][0]['work_order_id'], 'WO1')


if __name__ == '__main__':
    unittest.main()
