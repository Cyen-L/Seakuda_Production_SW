"""Tests for OfflineStore's offline cache/queue and online upload paths.

These run without a real PostgreSQL server: psycopg2 is replaced by a small
stub and the CSV directory is redirected to a temporary folder.

Run with:  python test_offline_store.py
"""

import os
import shutil
import sys
import tempfile
import types


# --------------------------------------------------------------- psycopg2 stub
class _FakeCursor:
    """Cursor that records SQL and can be told to fail on matching statements."""

    def __init__(self, conn):
        self.conn = conn
        self._rows = []

    def execute(self, sql, params=None):
        flat = ' '.join(sql.split())
        self.conn.executed.append((flat, params))
        if self.conn.fail_on and self.conn.fail_on in flat:
            raise RuntimeError('simulated failure: ' + self.conn.fail_on)
        self._rows = self.conn.rows_for(flat, params)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows

    def close(self):
        pass


class _FakeConn:
    def __init__(self):
        self.executed = []
        self.fail_on = None
        self.remaining = {'WO1': 5}
        self.units = set()
        self.work_orders = []

    def cursor(self):
        return _FakeCursor(self)

    def commit(self):
        self.executed.append(('COMMIT', None))

    def rollback(self):
        self.executed.append(('ROLLBACK', None))

    def close(self):
        pass

    def rows_for(self, sql, params):
        if sql.startswith('SELECT remaining FROM work_order'):
            return [(self.remaining.get(params[0]),)]
        if sql.startswith('SELECT 1 FROM battery_unit'):
            return [(1,)] if params[0] in self.units else []
        if sql.startswith('SELECT id, product_id, total, remaining, status FROM work_order'):
            return list(self.work_orders)
        return []


def _offline(**kwargs):
    raise RuntimeError('offline')


_psycopg2_stub = types.ModuleType('psycopg2')
_psycopg2_stub.connect = _offline
_psycopg2_stub.Error = Exception
sys.modules['psycopg2'] = _psycopg2_stub

import offline_store as store_mod   # noqa: E402


class _TempCsvDir:
    """Context manager that redirects the CSV data folder into a temporary folder."""

    def __enter__(self):
        self._dir = tempfile.mkdtemp()
        self._data_dir = os.path.join(self._dir, 'data')
        os.makedirs(self._data_dir)
        self._original = store_mod.data_dir
        store_mod.data_dir = lambda: self._data_dir
        return self._data_dir

    def __exit__(self, *exc_info):
        store_mod.data_dir = self._original
        shutil.rmtree(self._dir, ignore_errors=True)


def test_missing_files():
    """Without the data folder every required CSV is reported as missing."""
    with tempfile.TemporaryDirectory() as tmp:
        original = store_mod.data_dir
        store_mod.data_dir = lambda: os.path.join(tmp, 'data')
        try:
            assert store_mod.missing_files() == [name for name, _ in store_mod.REQUIRED_FILES]
        finally:
            store_mod.data_dir = original


def test_offline_cache_and_queue():
    """With no database, reads fall back to the cache and writes land in the queue."""
    with _TempCsvDir() as tmp:
        store = store_mod.OfflineStore(None)    # no db config -> always offline

        assert store.connect() is None
        assert store.is_online() is False
        assert store.has_cache() is False
        assert store.load_employees() == []
        assert store.load_work_orders() == []
        assert store.load_product('BUB1') is None
        assert store.get_remaining('WO1') == 0

        # A write with no database goes to the local queue.
        assert store.save_test('E1', 'WO1', 'SN1', '2026-01-01 00:00:00',
                               [3.30, 3.28], 1.2, 1.0, 1.1, 0.2, 0.01, 0.02,
                               [0.015, 0.014], 5.1, 4.9, 5.0, 0.2, 0.03, 0.04) == 'queue'
        assert store.unit_exists('SN1') is True     # now visible in the queue
        assert store.unit_exists('SN2') is False

        # The per-cell series is packed into one field; the scalar mean stays in voltage_mean.
        queued = store_mod._read_csv('bs_result.csv', store_mod.BS_RESULT_HEADER)[0]
        assert queued['voltage'] == '3.3|3.28' and queued['resistance'] == '0.015|0.014'
        assert queued['voltage_mean'] == '1.1'
        assert store_mod._parse_cells(queued['voltage']) == [3.3, 3.28]

        assert store.flush_queue() is False
        assert store.sync_cache() is False
        assert not os.path.exists(os.path.join(tmp, 'employee.csv'))

        # The offline write above created the two queue files; the caches are still absent.
        assert store_mod.missing_files() == ['employee.csv', 'product.csv']

        # Every local CSV is required up front: the application never creates them itself.
        for name, header in store_mod.REQUIRED_FILES:
            store_mod._write_csv_atomic(name, header, [])
            assert os.path.getsize(os.path.join(tmp, name)) > 0, name
        assert store_mod.missing_files() == []

        # Seed a cache and verify the offline reads.
        store_mod._write_csv_atomic('employee.csv', store_mod.EMPLOYEE_HEADER, [
            {'id': 'E1', 'name': 'Alice', 'bs_access': True, 'pc_access': False, 'wd_access': False},
            {'id': 'E2', 'name': 'Bob', 'bs_access': False, 'pc_access': True, 'wd_access': False},
        ])
        store_mod._write_csv_atomic('product.csv', store_mod.PRODUCT_HEADER, [{
            'id': 'BUB1', 'cell_count': 4,
            'voltage_upper_limit': 4.2, 'voltage_lower_limit': 3.0,
            'resistance_upper_limit': 0.5, 'resistance_lower_limit': 0.01,
            'holding_duration': 2.0,
            'voltage_range_threshold': 0.1, 'voltage_sd_threshold': 0.05, 'voltage_cov_threshold': 0.02,
            'resistance_range_threshold': 0.1, 'resistance_sd_threshold': 0.05, 'resistance_cov_threshold': 0.02,
        }])
        store_mod._write_csv_atomic('work_order.csv', store_mod.WORK_ORDER_HEADER, [{
            'id': 'WO1', 'product_id': 'BUB1', 'total': 10, 'remaining': 5,
            'status': 'PROCESSING', 'synced': 'TRUE',
        }])

        assert store.has_cache() is True
        assert store.load_employees() == [('E1', 'Alice')]
        assert store.load_work_orders() == [('WO1', 5)]
        assert store.get_work_order_product_id('WO1') == 'BUB1'
        params = store.load_product('BUB1')
        assert params['cell_count'] == 4 and params['voltage_cv_threshold'] == 0.02
        assert store.get_remaining('WO1') == 5

        # An offline save decrements the cached remaining and flags it unsynced.
        store.save_test('E1', 'WO1', 'SN2', '2026-01-01 00:05:00',
                        [3.30, 3.28], 1.2, 1.0, 1.1, 0.2, 0.01, 0.02,
                        [0.015, 0.014], 5.1, 4.9, 5.0, 0.2, 0.03, 0.04)
        assert store.get_remaining('WO1') == 4
        row = store_mod._read_csv('work_order.csv', store_mod.WORK_ORDER_HEADER)[0]
        assert row['synced'] == 'FALSE' and row['remaining'] == '4'


def test_sync_work_orders_keeps_pending_remaining():
    """A cache refresh keeps a local decrement that has not been uploaded yet."""
    with _TempCsvDir():
        store = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)
        store_mod._write_csv_atomic('work_order.csv', store_mod.WORK_ORDER_HEADER, [
            {'id': 'WO1', 'product_id': 'BUB1', 'total': 10, 'remaining': 4,
             'status': 'PROCESSING', 'synced': 'FALSE'},
            {'id': 'WO2', 'product_id': 'BUB1', 'total': 10, 'remaining': 9,
             'status': 'PROCESSING', 'synced': 'TRUE'},
        ])

        conn = _FakeConn()
        conn.work_orders = [('WO1', 'BUB1', 10, 8, 'PROCESSING'),
                            ('WO2', 'BUB1', 10, 8, 'PROCESSING')]
        _psycopg2_stub.connect = lambda **kwargs: conn
        try:
            assert store.sync_cache() is True
        finally:
            _psycopg2_stub.connect = _offline

        rows = {r['id']: r for r in store_mod._read_csv('work_order.csv', store_mod.WORK_ORDER_HEADER)}
        assert rows['WO1']['remaining'] == '4' and rows['WO1']['synced'] == 'FALSE'
        assert rows['WO2']['remaining'] == '8' and rows['WO2']['synced'] == 'TRUE'


def test_online_save_and_flush():
    """With a database, saves go straight in and queued rows are uploaded then deleted."""
    with _TempCsvDir() as tmp:
        store = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)

        # An online save goes straight to the database and does not queue.
        conn = _FakeConn()
        _psycopg2_stub.connect = lambda **kwargs: conn
        try:
            assert store.save_test('E1', 'WO1', 'SN1', '2026-01-01 00:00:00',
                                   [3.30, 3.28], 1.2, 1.0, 1.1, 0.2, 0.01, 0.02,
                                   [0.015, 0.014], 5.1, 4.9, 5.0, 0.2, 0.03, 0.04) == 'db'
        finally:
            _psycopg2_stub.connect = _offline

        sqls = [sql for sql, _ in conn.executed]
        assert any(s.startswith('INSERT INTO battery_unit') for s in sqls)
        assert any(s.startswith('INSERT INTO bs_result') for s in sqls)
        assert any(s.startswith('UPDATE work_order') for s in sqls)
        assert 'COMMIT' in sqls
        assert not os.path.exists(os.path.join(tmp, 'battery_unit.csv'))

        # The per-cell series reaches the database as a list, the mean as a plain number.
        insert = next(p for s, p in conn.executed if s.startswith('INSERT INTO bs_result'))
        assert insert[3] == [3.3, 3.28] and insert[10] == [0.015, 0.014]
        assert insert[6] == 1.1

        # Queue a row offline, then flush it online.
        store.save_test('E1', 'WO1', 'SN2', '2026-01-01 00:10:00',
                        [3.30, 3.28], 1.2, 1.0, 1.1, 0.2, 0.01, 0.02,
                        [0.015, 0.014], 5.1, 4.9, 5.0, 0.2, 0.03, 0.04)
        store_mod._write_csv_atomic('work_order.csv', store_mod.WORK_ORDER_HEADER, [{
            'id': 'WO1', 'product_id': 'BUB1', 'total': 10, 'remaining': 4,
            'status': 'PROCESSING', 'synced': 'FALSE',
        }])

        flush_conn = _FakeConn()
        _psycopg2_stub.connect = lambda **kwargs: flush_conn
        try:
            assert store.flush_queue() is True
        finally:
            _psycopg2_stub.connect = _offline

        assert store_mod._read_csv('battery_unit.csv', store_mod.BATTERY_UNIT_HEADER) == []
        assert store_mod._read_csv('bs_result.csv', store_mod.BS_RESULT_HEADER) == []
        assert store_mod._read_csv('work_order.csv', store_mod.WORK_ORDER_HEADER)[0]['synced'] == 'TRUE'

        # The series written to the queue is unpacked back into a list for the upload.
        flushed = next(p for s, p in flush_conn.executed if s.startswith('INSERT INTO bs_result'))
        assert flushed[3] == [3.3, 3.28] and flushed[10] == [0.015, 0.014]

        # A row whose upload fails stays queued for the next retry.
        store.save_test('E1', 'WO1', 'SN3', '2026-01-01 00:20:00',
                        [3.30, 3.28], 1.2, 1.0, 1.1, 0.2, 0.01, 0.02,
                        [0.015, 0.014], 5.1, 4.9, 5.0, 0.2, 0.03, 0.04)
        conn3 = _FakeConn()
        conn3.fail_on = 'INSERT INTO bs_result'
        _psycopg2_stub.connect = lambda **kwargs: conn3
        try:
            assert store.flush_queue() is True
        finally:
            _psycopg2_stub.connect = _offline

        assert store_mod._read_csv('battery_unit.csv', store_mod.BATTERY_UNIT_HEADER) == []
        kept = store_mod._read_csv('bs_result.csv', store_mod.BS_RESULT_HEADER)
        assert len(kept) == 1 and kept[0]['unit_id'] == 'SN3'


if __name__ == '__main__':
    test_missing_files()
    test_offline_cache_and_queue()
    test_sync_work_orders_keeps_pending_remaining()
    test_online_save_and_flush()
    print('ALL TESTS PASSED')
