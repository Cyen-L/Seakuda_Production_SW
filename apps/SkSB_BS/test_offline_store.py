"""Tests for OfflineStore's offline cache/queue and online upload paths.

These run without a real PostgreSQL server: psycopg2 is replaced by a small
stub and the CSV directory is redirected to a temporary folder.

Run with:  python test_offline_store.py
"""

import csv
import os
import shutil
import sys
import tempfile
import types


# --------------------------------------------------------------- psycopg2 stub
class _TransientError(Exception):
    """Stands in for psycopg2.OperationalError / InterfaceError (the link died)."""


class _PermanentError(Exception):
    """Stands in for psycopg2.ProgrammingError and friends (a retry cannot fix it)."""


class _FakeCursor:
    """Cursor that records SQL and can be told to fail on matching statements."""

    def __init__(self, conn):
        """Bind the cursor to its connection and start with no rows."""
        self.conn = conn
        self._rows = []

    def execute(self, sql, params=None):
        """Record the statement, fail it when configured to, then pretend to return its rows."""
        flat = ' '.join(sql.split())
        self.conn.executed.append((flat, params))
        if self.conn.fail_on and self.conn.fail_on in flat:
            raise self.conn.fail_exc('simulated failure: ' + self.conn.fail_on)
        self._rows = self.conn.rows_for(flat, params)

    def fetchone(self):
        """Return the first fake row, or None when the statement produced none."""
        return self._rows[0] if self._rows else None

    def fetchall(self):
        """Return every fake row of the last statement."""
        return self._rows

    def close(self):
        """No-op: the stub holds nothing to release."""
        pass


class _FakeConn:
    """Connection stub: records executed SQL, holds fake rows and can fail a given statement."""

    def __init__(self):
        """Start with nothing recorded, nothing failing and no rows held."""
        self.executed = []
        self.fail_on = None
        self.fail_exc = _TransientError
        self.items = set()          # serials already registered as items
        self.work_orders = []       # rows of (id, product_model_id, status, has_battery,
                                    #           created_time)
        self.model_names = {}       # model id -> name, for the joined work order query
        self.results = set()        # battery_ids that already have a bs_result row

    def cursor(self):
        """Hand out a cursor bound to this connection."""
        return _FakeCursor(self)

    def commit(self):
        """Record the commit so tests can assert the transaction shape."""
        self.executed.append(('COMMIT', None))

    def rollback(self):
        """Record the rollback so tests can assert the transaction shape."""
        self.executed.append(('ROLLBACK', None))

    def close(self):
        """No-op: the stub holds nothing to release."""
        pass

    def rows_for(self, sql, params):
        """Return the canned rows matching the statement, so the store sees plausible data."""
        if sql.startswith('SELECT COALESCE('):
            return [('170000',)]    # the battery model the serial or the work order implies
        if sql.startswith('SELECT 1 FROM item'):
            return [(1,)] if params[0] in self.items else []
        if sql.startswith('SELECT 1 FROM bs_result'):
            return [(1,)] if params[0] in self.results else []
        if sql.startswith('SELECT w.id, w.product_model_id, m.name'):
            return [(wo[0], wo[1], self.model_names.get(wo[1])) for wo in self.work_orders
                    if wo[2] in params[0] and wo[3]]
        if sql.startswith('SELECT w.id, w.product_model_id, w.status'):
            return list(self.work_orders)
        return []


def _offline(**kwargs):
    """Stand-in for psycopg2.connect that always fails as if the link were down."""
    raise _TransientError('offline')


_psycopg2_stub = types.ModuleType('psycopg2')
_psycopg2_stub.connect = _offline
_psycopg2_stub.OperationalError = _TransientError
_psycopg2_stub.InterfaceError = _TransientError
_psycopg2_stub.ProgrammingError = _PermanentError
_psycopg2_stub.IntegrityError = _PermanentError
_psycopg2_stub.Error = Exception
sys.modules['psycopg2'] = _psycopg2_stub

import offline_store as store_mod   # noqa: E402


class _TempCsvDir:
    """Context manager that redirects the CSV data and result folders into a temp folder."""

    def __enter__(self):
        """Create the temp folders, point the store at them and return the data folder."""
        self._dir = tempfile.mkdtemp()
        self._data_dir = os.path.join(self._dir, 'data')
        self.result_dir = os.path.join(self._dir, 'result')
        os.makedirs(self._data_dir)
        self._original = store_mod.data_dir
        self._original_result = store_mod.result_dir
        store_mod.data_dir = lambda: self._data_dir
        store_mod.result_dir = lambda: self.result_dir
        return self._data_dir

    def __exit__(self, *exc_info):
        """Restore the real folder resolvers and delete the temp folders."""
        store_mod.data_dir = self._original
        store_mod.result_dir = self._original_result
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


def test_a_scan_that_is_not_this_work_orders_battery_is_refused():
    """The battery a serial names is checked against the one the work order is built from.

    Both facts come from the cache, so this works with the network down - which is when the
    station is most likely to be working from its cache anyway. The *shape* of a serial is
    not in the cache at all: it is a constant in shared/serials.py.
    """
    with _TempCsvDir():
        store = store_mod.OfflineStore(None)
        store_mod._write_csv_atomic(store_mod.MODEL_CSV, store_mod.MODEL_HEADER, [
            {'id': '170000', 'name': 'BUB40-30', 'kind': 'battery'},
            {'id': '170004', 'name': 'BAT360-8', 'kind': 'battery'},
            {'id': '410067', 'name': 'PCBA (BUB)', 'kind': 'part'},
            {'id': '901050', 'name': 'UPS', 'kind': 'product'},
        ])

        assert store.serial_problem('17000099990001', '170000') is None

        # The hand-typed codes the production database still holds.
        assert 'digits only' in store.serial_problem('Testing1001', '170000')
        assert '14 digits' in store.serial_problem('1700040001', '170000')        # 10 digits
        assert '14 digits' in store.serial_problem('4100670000000001', '170000')  # a 16-digit part
        # 14 digits, but the leading digits name a part, and then nothing at all.
        assert 'not a known battery' in store.serial_problem('41006700000000', '170000')
        assert 'not a known battery' in store.serial_problem('99999900000000', '170000')
        # A product serial is the right shape for the wrong station.
        assert '14 digits' in store.serial_problem('90105000000000000001', '170000')
        # A real battery - just not the one this work order is built from.
        problem = store.serial_problem('17000499990001', '170000')
        assert 'BUB40-30' in problem and 'BAT360-8' in problem, problem

        # A station that cannot say which battery the work order uses refuses rather than
        # accepting any of them.
        assert 'cannot tell which battery' in store.serial_problem('17000099990001', '')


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

        # A write with no database goes to the local queue.
        assert store.save_test('E1', 'WO1', 'SN1', '2026-01-01 00:00:00',
                               [3.30, 3.28], 1.2, 1.0, 1.1, 0.2,
                               [0.015, 0.014], 5.1, 4.9, 5.0, 0.2) == ('queue', None)
        assert store.item_exists('SN1') is True     # now visible in the queue
        assert store.item_exists('SN2') is False

        # The per-cell series is packed into one field; the scalar mean stays in voltage_mean.
        queued = store_mod._read_csv('bs_result.csv', store_mod.BS_RESULT_HEADER)[0]
        assert queued['battery_id'] == 'SN1'
        assert queued['voltage'] == '3.3|3.28' and queued['resistance'] == '0.015|0.014'
        assert queued['voltage_mean'] == '1.1'
        assert store_mod._parse_cells(queued['voltage']) == [3.3, 3.28]
        assert store_mod._read_csv('item.csv', store_mod.ITEM_HEADER)[0] == {
            'work_order_id': 'WO1', 'serial': 'SN1', 'registered_by': 'E1'}

        assert store.flush_queue() is False
        assert store.sync_cache() is False
        assert not os.path.exists(os.path.join(tmp, 'employee.csv'))

        # The offline write above created the two queue files; the caches are still absent.
        assert store_mod.missing_files() == ['employee.csv', 'product.csv', 'work_order.csv',
                                             'model.csv']

        # Every local CSV is required up front: the application never creates them itself.
        for name, header in store_mod.REQUIRED_FILES:
            store_mod._write_csv_atomic(name, header, [])
            assert os.path.getsize(os.path.join(tmp, name)) > 0, name
        assert store_mod.missing_files() == []

        # Seed a cache and verify the offline reads.
        store_mod._write_csv_atomic('employee.csv', store_mod.EMPLOYEE_HEADER, [
            {'id': 'E1', 'name': 'Alice', 'bs_access': True, 'pc_access': False,
             'wd_access': False, 'bc_access': False, 'ft_access': False, 'active': True},
            {'id': 'E2', 'name': 'Bob', 'bs_access': False, 'pc_access': True,
             'wd_access': False, 'bc_access': False, 'ft_access': False, 'active': True},
            {'id': 'E3', 'name': 'Carol', 'bs_access': True, 'pc_access': False,
             'wd_access': False, 'bc_access': False, 'ft_access': False, 'active': False},
        ])
        store_mod._write_csv_atomic('product.csv', store_mod.PRODUCT_HEADER, [
            {'id': 'BUB1', 'battery_model_id': '170000'},
        ])
        store_mod._write_csv_atomic('model.csv', store_mod.MODEL_HEADER, [
            {'id': 'BUB1', 'name': 'BUB', 'kind': 'product'},
        ])
        store_mod._write_csv_atomic('work_order.csv', store_mod.WORK_ORDER_HEADER, [
            {'id': 'WO1', 'product_model_id': 'BUB1', 'status': 'PROCESSING'},
            {'id': 'WO2', 'product_model_id': 'BUB1', 'status': 'COMPLETED'},
        ])

        assert store.has_cache() is True
        assert store.load_employees() == [('E1', 'Alice')]   # E2 lacks bs_access, E3 is inactive
        # COMPLETED is not offered; the product and its name travel with the order.
        assert store.load_work_orders() == [('WO1', 'BUB1', 'BUB')]
        params = store.load_product('BUB1')
        # The limits come from shared/data/battery_spec.json (the 4-cell 170000 entry), not
        # from the cached row - the cache only says which battery the product is built from.
        assert params['cell_count'] == 4 and params['voltage_range_threshold'] == 0.05
        assert params['battery_model_id'] == '170000'

        # An offline save appends one row to each queue.
        store.save_test('E1', 'WO1', 'SN2', '2026-01-01 00:05:00',
                        [3.30, 3.28], 1.2, 1.0, 1.1, 0.2,
                        [0.015, 0.014], 5.1, 4.9, 5.0, 0.2)
        assert store.item_exists('SN2') is True
        queued_units = store_mod._read_csv('item.csv', store_mod.ITEM_HEADER)
        assert [row['serial'] for row in queued_units] == ['SN2']
        assert [row['battery_id'] for row in
                store_mod._read_csv('bs_result.csv', store_mod.BS_RESULT_HEADER)] == ['SN2']


def test_employees_without_an_active_column_still_list():
    """An employee cache written before the active column must not hide everyone."""
    with _TempCsvDir():
        store = store_mod.OfflineStore(None)
        store_mod._write_csv_atomic(
            'employee.csv', ['id', 'name', 'bs_access', 'pc_access', 'wd_access'],
            [{'id': 'E1', 'name': 'Alice', 'bs_access': True,
              'pc_access': False, 'wd_access': False}])

        assert store.load_employees() == [('E1', 'Alice')]


def test_sync_cache_mirrors_work_orders():
    """A cache refresh copies the work order rows (id / product / status / time) verbatim."""
    with _TempCsvDir():
        store = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)

        conn = _FakeConn()
        conn.work_orders = [('WO1', 'BUB1', 'PROCESSING', True, '2026-10-01 08:15:00+08'),
                            ('WO2', 'UBB1', 'COMPLETED', False, '2026-10-05 17:40:00+08')]
        _psycopg2_stub.connect = lambda **kwargs: conn
        try:
            assert store.sync_cache() is True
        finally:
            _psycopg2_stub.connect = _offline

        rows = {r['id']: r for r in store_mod._read_csv('work_order.csv',
                                                        store_mod.WORK_ORDER_HEADER)}
        assert rows == {
            'WO1': {'id': 'WO1', 'product_model_id': 'BUB1', 'status': 'PROCESSING',
                    'has_battery': 'True', 'created_time': '2026-10-01 08:15:00+08'},
            'WO2': {'id': 'WO2', 'product_model_id': 'UBB1', 'status': 'COMPLETED',
                    'has_battery': 'False', 'created_time': '2026-10-05 17:40:00+08'},
        }


def test_work_orders_are_offered_newest_created_first():
    """The newest order sits at the top, online and from the cache alike.

    The two October orders were opened the same day: the time - not just the date - is what
    decides which one the line sees first.
    """
    with _TempCsvDir():
        store = store_mod.OfflineStore(None)
        store_mod._write_csv_atomic(store_mod.MODEL_CSV, store_mod.MODEL_HEADER, [
            {'id': '905051', 'name': '48V Battery', 'kind': 'product'},
        ])
        store_mod._write_csv_atomic(store_mod.WORK_ORDER_CSV, store_mod.WORK_ORDER_HEADER, [
            {'id': 'WO_OLD', 'product_model_id': '905051', 'status': 'PROCESSING',
             'has_battery': True, 'created_time': '2026-09-01 09:00:00+08'},
            {'id': 'WO_NEW', 'product_model_id': '905051', 'status': 'PROCESSING',
             'has_battery': True, 'created_time': '2026-10-20 16:30:00+08'},
            {'id': 'WO_MID', 'product_model_id': '905051', 'status': 'PROCESSING',
             'has_battery': True, 'created_time': '2026-10-20 08:05:00+08'},
        ])
        assert store.load_work_orders() == [
            ('WO_NEW', '905051', '48V Battery'),
            ('WO_MID', '905051', '48V Battery'),
            ('WO_OLD', '905051', '48V Battery'),
        ]

        # The live query carries the same ordering, and joins the product's name: the cache
        # only mirrors the result.
        live = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)
        conn = _FakeConn()
        conn.work_orders = [('WO_NEW', '905051', 'PROCESSING', True, '2026-10-20 16:30:00+08')]
        conn.model_names = {'905051': '48V Battery'}
        _psycopg2_stub.connect = lambda **kwargs: conn
        try:
            assert live.load_work_orders() == [('WO_NEW', '905051', '48V Battery')]
        finally:
            _psycopg2_stub.connect = _offline
        sql = next(s for s, _ in conn.executed
                   if s.startswith('SELECT w.id, w.product_model_id, m.name'))
        assert 'ORDER BY w.created_time DESC' in sql


def test_work_orders_whose_product_has_no_battery_are_not_offered():
    """BS sorts batteries, so a work order for something without one cannot run here.

    UPS stays on the list: its battery sits inside its BUB, which has_battery (the view
    model_battery) has already accounted for by the time the cache is written.
    """
    with _TempCsvDir():
        store = store_mod.OfflineStore(None)
        store_mod._write_csv_atomic(store_mod.MODEL_CSV, store_mod.MODEL_HEADER, [
            {'id': '905051', 'name': 'BUB', 'kind': 'product'},
            {'id': '901050', 'name': 'UPS', 'kind': 'product'},
            {'id': '902051', 'name': 'LCD', 'kind': 'product'},
        ])
        store_mod._write_csv_atomic(store_mod.WORK_ORDER_CSV, store_mod.WORK_ORDER_HEADER, [
            {'id': 'WO_BUB', 'product_model_id': '905051', 'status': 'PROCESSING',
             'has_battery': True, 'created_time': '2026-10-02 09:00:00+08'},
            {'id': 'WO_UPS', 'product_model_id': '901050', 'status': 'PROCESSING',
             'has_battery': True, 'created_time': '2026-10-01 09:00:00+08'},
            {'id': 'WO_LCD', 'product_model_id': '902051', 'status': 'PROCESSING',
             'has_battery': False, 'created_time': '2026-10-03 09:00:00+08'},
        ])
        assert store.load_work_orders() == [('WO_BUB', '905051', 'BUB'),
                                            ('WO_UPS', '901050', 'UPS')]


def test_online_save_and_flush():
    """With a database, saves go straight in and queued rows are uploaded then deleted."""
    with _TempCsvDir() as tmp:
        store = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)

        # An online save goes straight to the database and does not queue.
        conn = _FakeConn()
        _psycopg2_stub.connect = lambda **kwargs: conn
        try:
            assert store.save_test('E1', 'WO1', 'SN1', '2026-01-01 00:00:00',
                                   [3.30, 3.28], 1.2, 1.0, 1.1, 0.2,
                                   [0.015, 0.014], 5.1, 4.9, 5.0, 0.2) == ('db', None)
        finally:
            _psycopg2_stub.connect = _offline

        sqls = [sql for sql, _ in conn.executed]
        assert any(s.startswith('INSERT INTO item') for s in sqls)
        assert any(s.startswith('INSERT INTO bs_result') for s in sqls)
        assert 'COMMIT' in sqls
        assert not os.path.exists(os.path.join(tmp, 'item.csv'))

        # The per-cell series reaches the database as a list, the mean as a plain number.
        insert = next(p for s, p in conn.executed if s.startswith('INSERT INTO bs_result'))
        assert insert[3] == [3.3, 3.28] and insert[8] == [0.015, 0.014]
        assert insert[6] == 1.1

        # Queue a row offline, then flush it online.
        store.save_test('E1', 'WO1', 'SN2', '2026-01-01 00:10:00',
                        [3.30, 3.28], 1.2, 1.0, 1.1, 0.2,
                        [0.015, 0.014], 5.1, 4.9, 5.0, 0.2)

        flush_conn = _FakeConn()
        _psycopg2_stub.connect = lambda **kwargs: flush_conn
        try:
            assert store.flush_queue() is True
        finally:
            _psycopg2_stub.connect = _offline

        assert store_mod._read_csv('item.csv', store_mod.ITEM_HEADER) == []
        assert store_mod._read_csv('bs_result.csv', store_mod.BS_RESULT_HEADER) == []
        # The work order cache is never written back any more.
        assert not any(s.startswith('UPDATE work_order') for s, _ in flush_conn.executed)

        # The series written to the queue is unpacked back into a list for the upload.
        flushed = next(p for s, p in flush_conn.executed if s.startswith('INSERT INTO bs_result'))
        assert flushed[3] == [3.3, 3.28] and flushed[8] == [0.015, 0.014]

        # A row whose upload fails stays queued for the next retry.
        store.save_test('E1', 'WO1', 'SN3', '2026-01-01 00:20:00',
                        [3.30, 3.28], 1.2, 1.0, 1.1, 0.2,
                        [0.015, 0.014], 5.1, 4.9, 5.0, 0.2)
        conn3 = _FakeConn()
        conn3.fail_on = 'INSERT INTO bs_result'
        _psycopg2_stub.connect = lambda **kwargs: conn3
        try:
            assert store.flush_queue() is True
        finally:
            _psycopg2_stub.connect = _offline

        assert store_mod._read_csv('item.csv', store_mod.ITEM_HEADER) == []
        kept = store_mod._read_csv('bs_result.csv', store_mod.BS_RESULT_HEADER)
        assert len(kept) == 1 and kept[0]['battery_id'] == 'SN3'


def _queue_one_result(store):
    """Buffer a single result through the offline path."""
    store.save_test('E1', 'WO1', 'SN1', '2026-01-01 00:00:00',
                    [3.30, 3.28], 1.2, 1.0, 1.1, 0.2,
                    [0.015, 0.014], 5.1, 4.9, 5.0, 0.2)


def test_a_permanent_save_failure_reaches_the_caller():
    """A write the database refuses for good is buffered AND reported, not passed off as offline."""
    with _TempCsvDir():
        store = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)
        conn = _FakeConn()
        conn.fail_on = 'INSERT INTO bs_result'
        conn.fail_exc = _PermanentError
        _psycopg2_stub.connect = lambda **kwargs: conn
        try:
            mode, detail = store.save_test('E1', 'WO1', 'SN1', '2026-01-01 00:00:00',
                                           [3.30, 3.28], 1.2, 1.0, 1.1, 0.2,
                                           [0.015, 0.014], 5.1, 4.9, 5.0, 0.2)
        finally:
            _psycopg2_stub.connect = _offline

        assert mode == 'queue' and detail is not None
        assert '_PermanentError' in detail
        # The result is still kept, so nothing is lost while the problem is being fixed.
        assert len(store_mod._read_csv('bs_result.csv', store_mod.BS_RESULT_HEADER)) == 1


def test_a_transient_save_failure_still_looks_like_offline():
    """A dropped link during a save is queued silently, without a permanent-failure detail."""
    with _TempCsvDir():
        store = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)
        conn = _FakeConn()
        conn.fail_on = 'INSERT INTO bs_result'      # fail_exc defaults to transient
        _psycopg2_stub.connect = lambda **kwargs: conn
        try:
            assert store.save_test('E1', 'WO1', 'SN1', '2026-01-01 00:00:00',
                                   [3.30, 3.28], 1.2, 1.0, 1.1, 0.2,
                                   [0.015, 0.014], 5.1, 4.9, 5.0, 0.2) == ('queue', None)
        finally:
            _psycopg2_stub.connect = _offline


def test_re_saving_a_result_the_server_already_has_changes_nothing():
    """A lost commit confirmation must not write the row twice nor consume a second unit."""
    with _TempCsvDir():
        store = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)
        conn = _FakeConn()
        conn.results = {'SN1'}
        _psycopg2_stub.connect = lambda **kwargs: conn
        try:
            assert store.save_test('E1', 'WO1', 'SN1', '2026-01-01 00:00:00',
                                   [3.30, 3.28], 1.2, 1.0, 1.1, 0.2,
                                   [0.015, 0.014], 5.1, 4.9, 5.0, 0.2) == ('db', None)
        finally:
            _psycopg2_stub.connect = _offline

        sqls = [sql for sql, _ in conn.executed]
        assert not any(s.startswith('INSERT INTO') for s in sqls)
        assert not any(s.startswith('UPDATE work_order') for s in sqls)
        assert store_mod._read_csv('bs_result.csv', store_mod.BS_RESULT_HEADER) == []


def test_the_upload_queue_is_idempotent_for_bs_result():
    """A row the server already holds has to drain instead of failing on the unique key."""
    with _TempCsvDir():
        store = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)
        _queue_one_result(store)

        conn = _FakeConn()
        _psycopg2_stub.connect = lambda **kwargs: conn
        try:
            assert store.flush_queue() is True
        finally:
            _psycopg2_stub.connect = _offline

        sql = next(s for s, _ in conn.executed if s.startswith('INSERT INTO bs_result'))
        assert sql.endswith('ON CONFLICT (battery_id) DO NOTHING')
        assert store_mod._read_csv('bs_result.csv', store_mod.BS_RESULT_HEADER) == []


def test_the_upload_queue_is_idempotent_for_an_item():
    """A battery the server already holds must drain, not fail on the unique key."""
    with _TempCsvDir():
        store = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)
        _queue_one_result(store)

        conn = _FakeConn()
        conn.items = {'SN1'}
        _psycopg2_stub.connect = lambda **kwargs: conn
        try:
            assert store.flush_queue() is True
        finally:
            _psycopg2_stub.connect = _offline

        sql = next(s for s, _ in conn.executed if s.startswith('INSERT INTO item'))
        assert sql.endswith('ON CONFLICT (serial) DO NOTHING')
        assert store_mod._read_csv('item.csv', store_mod.ITEM_HEADER) == []


def test_a_permanently_stuck_row_is_reported_only_once():
    """Such a row is retried on every cycle; reporting each attempt would bury the log."""
    with _TempCsvDir():
        store = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)
        _queue_one_result(store)

        conn = _FakeConn()
        conn.fail_on = 'INSERT INTO bs_result'
        conn.fail_exc = _PermanentError
        _psycopg2_stub.connect = lambda **kwargs: conn
        try:
            for _ in range(3):
                assert store.flush_queue() is True
        finally:
            _psycopg2_stub.connect = _offline

        alerts = store.pop_alerts()
        assert len(alerts) == 1 and 'SN1' in alerts[0] and '_PermanentError' in alerts[0]
        assert store.pop_alerts() == []
        # It stays queued for a future retry rather than being thrown away.
        assert len(store_mod._read_csv('bs_result.csv', store_mod.BS_RESULT_HEADER)) == 1


def test_a_transient_upload_failure_is_not_reported():
    """A queued row that fails only because the link died alerts nobody; it just stays queued."""
    with _TempCsvDir():
        store = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)
        _queue_one_result(store)

        conn = _FakeConn()
        conn.fail_on = 'INSERT INTO bs_result'
        _psycopg2_stub.connect = lambda **kwargs: conn
        try:
            assert store.flush_queue() is True
        finally:
            _psycopg2_stub.connect = _offline

        assert store.pop_alerts() == []
        assert len(store_mod._read_csv('bs_result.csv', store_mod.BS_RESULT_HEADER)) == 1


def test_the_revision_reaches_the_row_and_the_queue():
    """The configured revision number is stamped on every saved row, online or queued."""
    original = store_mod.revision
    store_mod.revision = lambda: 3
    try:
        with _TempCsvDir():
            store = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)

            # Offline: the queued copy carries it, so a later flush uploads the revision
            # the test was actually made under, not whatever config.ini says by then.
            store.save_test('E1', 'WO1', 'SN1', '2026-01-01 00:00:00',
                            [3.30, 3.28], 1.2, 1.0, 1.1, 0.2,
                            [0.015, 0.014], 5.1, 4.9, 5.0, 0.2)
            queued = store_mod._read_csv('bs_result.csv', store_mod.BS_RESULT_HEADER)[0]
            assert queued['revision_ver'] == '3'

            conn = _FakeConn()
            _psycopg2_stub.connect = lambda **kwargs: conn
            try:
                assert store.flush_queue() is True
            finally:
                _psycopg2_stub.connect = _offline
            flushed = next(p for s, p in conn.executed
                           if s.startswith('INSERT INTO bs_result'))
            assert flushed[-1] == '3'

            # The item registered here names the operator who scanned it.
            item = next(p for s, p in conn.executed if s.startswith('INSERT INTO item'))
            assert item[-1] == 'E1'
    finally:
        store_mod.revision = original


def _read_result_csv(path):
    """Read a CSV from the result archive folder into a list of dicts."""
    with open(path, newline='', encoding='utf-8') as f:
        return [dict(row) for row in csv.DictReader(f)]


def test_an_offline_test_is_archived_with_a_summary_row():
    """Every finished test keeps a per-test CSV and a summary row in result/."""
    with _TempCsvDir() as tmp:
        store = store_mod.OfflineStore(None)
        assert store.save_test('E1', 'WO1', 'SN1', '2026-01-01 00:00:00',
                               [3.30, 3.28], 3.30, 3.28, 3.29, 0.02,
                               [0.015, 0.014], 0.015, 0.014, 0.0145, 0.001,
                               final_result='PASS') == ('queue', None)

        folder = os.path.join(os.path.dirname(tmp), 'result')
        archive = os.path.join(folder, 'SN1-260101000000.csv')
        assert os.path.exists(archive)
        with open(archive, newline='', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            assert reader.fieldnames == store_mod.BS_RESULT_HEADER
            rows = list(reader)
        assert len(rows) == 1
        assert rows[0]['employee_id'] == 'E1' and rows[0]['battery_id'] == 'SN1'
        assert rows[0]['produced_time'] == '2026-01-01 00:00:00'
        assert rows[0]['voltage'] == '3.3|3.28' and rows[0]['resistance'] == '0.015|0.014'
        assert rows[0]['voltage_range'] == '0.02' and rows[0]['resistance_mean'] == '0.0145'

        summary = _read_result_csv(os.path.join(folder, 'summary.csv'))
        assert len(summary) == 1
        assert summary[0]['battery_id'] == 'SN1'
        assert summary[0]['employee_id'] == 'E1'
        assert summary[0]['work_order_id'] == 'WO1'
        assert summary[0]['final_result'] == 'PASS'
        assert summary[0]['voltage_mean'] == '3.29' and summary[0]['resistance_range'] == '0.001'


def test_an_online_test_is_archived_and_a_repeat_gets_its_own_file():
    """The archive is kept whether or not the database takes the row."""
    with _TempCsvDir() as tmp:
        store = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)
        conn = _FakeConn()
        _psycopg2_stub.connect = lambda **kwargs: conn
        try:
            for _ in range(2):
                assert store.save_test('E1', 'WO1', 'SN1', '2026-01-01 00:00:00',
                                       [3.30, 3.28], 3.30, 3.28, 3.29, 0.02,
                                       [0.015, 0.014], 0.015, 0.014, 0.0145, 0.001,
                                       final_result='FAIL') == ('db', None)
        finally:
            _psycopg2_stub.connect = _offline

        folder = os.path.join(os.path.dirname(tmp), 'result')
        assert os.path.exists(os.path.join(folder, 'SN1-260101000000.csv'))
        assert os.path.exists(os.path.join(folder, 'SN1-260101000000_2.csv'))
        summary = _read_result_csv(os.path.join(folder, 'summary.csv'))
        assert [row['final_result'] for row in summary] == ['FAIL', 'FAIL']


def test_an_archive_failure_is_reported_without_losing_the_result():
    """A failed archive copy never blocks the database or the upload queue."""
    original = store_mod.archive_result

    def _broken(*args, **kwargs):
        """Stand-in for archive_result that fails as if the disk were full."""
        raise OSError('disk full')

    store_mod.archive_result = _broken
    try:
        with _TempCsvDir():
            store = store_mod.OfflineStore(None)
            mode, detail = store.save_test('E1', 'WO1', 'SN1', '2026-01-01 00:00:00',
                                           [3.30, 3.28], 3.30, 3.28, 3.29, 0.02,
                                           [0.015, 0.014], 0.015, 0.014, 0.0145, 0.001,
                                           final_result='PASS')
            assert mode == 'queue'
            assert 'local archive failed' in detail and 'disk full' in detail

            online = store_mod.OfflineStore({'host': 'x'}, offline_backoff=0)
            conn = _FakeConn()
            _psycopg2_stub.connect = lambda **kwargs: conn
            try:
                mode, detail = online.save_test('E2', 'WO1', 'SN2', '2026-01-01 00:05:00',
                                               [3.30, 3.28], 3.30, 3.28, 3.29, 0.02,
                                               [0.015, 0.014], 0.015, 0.014, 0.0145, 0.001,
                                               final_result='PASS')
            finally:
                _psycopg2_stub.connect = _offline
            assert mode == 'db' and 'local archive failed' in detail
    finally:
        store_mod.archive_result = original


if __name__ == '__main__':
    test_missing_files()
    test_a_scan_that_is_not_this_work_orders_battery_is_refused()
    test_offline_cache_and_queue()
    test_employees_without_an_active_column_still_list()
    test_sync_cache_mirrors_work_orders()
    test_work_orders_are_offered_newest_created_first()
    test_work_orders_whose_product_has_no_battery_are_not_offered()
    test_online_save_and_flush()
    test_a_permanent_save_failure_reaches_the_caller()
    test_a_transient_save_failure_still_looks_like_offline()
    test_re_saving_a_result_the_server_already_has_changes_nothing()
    test_the_upload_queue_is_idempotent_for_bs_result()
    test_the_upload_queue_is_idempotent_for_an_item()
    test_a_permanently_stuck_row_is_reported_only_once()
    test_a_transient_upload_failure_is_not_reported()
    test_the_revision_reaches_the_row_and_the_queue()
    test_an_offline_test_is_archived_with_a_summary_row()
    test_an_online_test_is_archived_and_a_repeat_gets_its_own_file()
    test_an_archive_failure_is_reported_without_losing_the_result()
    print('ALL TESTS PASSED')
