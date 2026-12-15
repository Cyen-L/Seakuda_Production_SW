"""Tests for the HiPot store's hp_detail rows, with the database stubbed out.

psycopg2 is replaced by a stand-in that records the SQL it is handed, and the CSV
queue is pointed at a temporary folder, so these run without a server:

    python test_offline_store.py
"""
import csv
import sys
import tempfile
import types
from pathlib import Path


# --- the psycopg2 stand-in ---------------------------------------------------
# It must be in sys.modules before offline_store imports it, or the real driver
# would be used and these tests would need a database.

class _LinkLost(Exception):
    """Stands in for psycopg2.OperationalError: the link died, a retry may work."""


class _FakeCursor:
    """Records every statement, and answers the two that return a row."""

    def __init__(self, connection):
        self.connection = connection
        self._rows = []

    def execute(self, sql, params=None):
        self.connection.statements.append((' '.join(sql.split()), params))
        if 'RETURNING id' in sql or 'SELECT id FROM hp_result' in sql:
            self._rows = [(11,)]
        else:
            self._rows = []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeConnection:
    """Enough of a connection for the store: cursors, commits, and the context
    manager save_result wraps its transaction in."""

    def __init__(self):
        self.statements = []
        self.commits = 0

    def cursor(self):
        return _FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


REACHABLE = {'host': 'h', 'port': 5432, 'dbname': 'd', 'user': 'u', 'password': 'p'}
CONNECTIONS = []


def _connect(**kwargs):
    connection = _FakeConnection()
    CONNECTIONS.append(connection)
    return connection


_psycopg2 = types.ModuleType('psycopg2')
_psycopg2.OperationalError = _LinkLost
_psycopg2.InterfaceError = _LinkLost
_psycopg2.Error = Exception
_psycopg2.connect = _connect
sys.modules['psycopg2'] = _psycopg2

import config                                 # noqa: E402  (after the stand-in)
import paths                                  # noqa: E402
import offline_store                          # noqa: E402
from tester import StepOutcome                # noqa: E402


def _in_temp_data_dir(work):
    """Run `work(folder)` with the queue pointed at a folder of its own."""
    with tempfile.TemporaryDirectory() as folder:
        real_data_dir = paths.data_dir
        paths.data_dir = lambda: Path(folder)
        try:
            return work(Path(folder))
        finally:
            paths.data_dir = real_data_dir


def _step(**overrides):
    fields = dict(kind='ACW', step=1, set_value=1.5, high_limit=9.0,
                  measured=0.005, test_time=2.0, passed=True)
    fields.update(overrides)
    return StepOutcome(**fields)


def _details(folder):
    """The queued hp_detail rows as they would be read back."""
    path = folder / offline_store.HP_DETAIL_CSV
    if not path.exists():
        return []
    with open(path, newline='', encoding='utf-8') as f:
        return [dict(row) for row in csv.DictReader(f)]


def _inserted_detail():
    """The hp_detail INSERT the store ran last: (sql, params)."""
    for sql, params in reversed(CONNECTIONS[-1].statements):
        if sql.startswith('INSERT INTO hp_detail'):
            return sql, params
    raise AssertionError('no hp_detail INSERT was run')


# --- the online write --------------------------------------------------------

def test_the_online_write_carries_the_programmed_limit():
    store = offline_store.OfflineStore(REACHABLE)
    mode, detail = store.save_result(1, 'S', '2026-10-15 14:00:00', True, [_step()])
    assert (mode, detail) == ('db', None)
    sql, params = _inserted_detail()
    assert 'high_limit' in sql
    assert params == (11, 1, 'ACW', 1.5, 9.0, 0.005, 2.0, True)


def test_each_kind_keeps_its_own_limit_and_units():
    steps = [_step(high_limit=9.0), _step(kind='GB', high_limit=30.0, set_value=30.0)]
    offline_store.OfflineStore(REACHABLE).save_result(1, 'S', 't', True, steps)
    sql, params = _inserted_detail()
    assert params[4] == 30.0 and params[2] == 'GB'


def test_a_step_the_station_set_no_limit_for_writes_null():
    offline_store.OfflineStore(REACHABLE).save_result(
        1, 'S', 't', True, [_step(high_limit=None)])
    sql, params = _inserted_detail()
    assert params[4] is None


# --- the local queue ---------------------------------------------------------

def test_a_queued_pass_keeps_the_limit():
    def work(folder):
        offline_store.OfflineStore({})._queue_result(1, 'S', 't', True, [_step()])
        return _details(folder)

    rows = _in_temp_data_dir(work)
    assert rows[0]['high_limit'] == '9.0'
    assert rows[0]['measured_value'] == '0.005'


def test_a_queued_pass_without_a_limit_keeps_the_field_empty():
    def work(folder):
        offline_store.OfflineStore({})._queue_result(
            1, 'S', 't', True, [_step(high_limit=None)])
        return _details(folder)

    assert _in_temp_data_dir(work)[0]['high_limit'] == ''


def test_an_older_queue_file_is_carried_over_to_the_new_columns():
    # A file written before high_limit existed: its row must keep its own values in
    # their own columns, and gain an empty limit, rather than have everything after
    # set_value shift left.
    def work(folder):
        old_header = [name for name in offline_store.HP_DETAIL_HEADER
                      if name != 'high_limit']
        with open(folder / offline_store.HP_DETAIL_CSV, 'w', newline='',
                  encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=old_header)
            writer.writeheader()
            writer.writerow({'product_serial': 'OLD', 'produced_time': 't0', 'step': 1,
                             'test_kind': 'ACW', 'set_value': '1.500',
                             'measured_value': '0.005', 'test_time': '2.0', 'pass': True})
        offline_store.OfflineStore({})._queue_result(1, 'S', 't1', True, [_step()])
        return _details(folder)

    rows = _in_temp_data_dir(work)
    assert len(rows) == 2
    assert rows[0]['product_serial'] == 'OLD'
    assert rows[0]['measured_value'] == '0.005' and rows[0]['test_time'] == '2.0'
    assert rows[0]['high_limit'] == ''
    assert rows[1]['produced_time'] == 't1' and rows[1]['high_limit'] == '9.0'


def test_the_flush_uploads_the_queued_limit():
    def work(folder):
        store = offline_store.OfflineStore(REACHABLE)
        store._queue_result(1, 'S', 't', True, [_step()])
        reachable = store.flush_queue()
        return reachable, _details(folder)

    reachable, rows = _in_temp_data_dir(work)
    sql, params = _inserted_detail()
    assert reachable is True
    assert 'high_limit' in sql and params[4] == 9.0
    assert rows == []                     # uploaded, so out of the queue


def test_a_row_queued_without_a_limit_uploads_as_null():
    def work(folder):
        with open(folder / offline_store.HP_DETAIL_CSV, 'w', newline='',
                  encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=offline_store.HP_DETAIL_HEADER)
            writer.writeheader()
            writer.writerow({'product_serial': 'S', 'produced_time': 't', 'step': 1,
                             'test_kind': 'ACW', 'set_value': '1.500', 'high_limit': '',
                             'measured_value': '0.005', 'test_time': '2.0', 'pass': True})
        offline_store.OfflineStore(REACHABLE).flush_queue()

    _in_temp_data_dir(work)
    sql, params = _inserted_detail()
    assert params[4] is None


def test_serial_rules_take_their_lengths_from_config_ini():
    with tempfile.TemporaryDirectory() as folder:
        real = config.CONFIG_FILE
        config.CONFIG_FILE = Path(folder) / 'config.ini'
        config.CONFIG_FILE.write_text('[serial]\nproduct_length = 22\n', encoding='utf-8')
        try:
            rules = offline_store.OfflineStore({}).serial_rules()
        finally:
            config.CONFIG_FILE = real
    assert rules == (6, {'part': 16, 'battery': 14, 'product': 22})


if __name__ == '__main__':
    test_the_online_write_carries_the_programmed_limit()
    test_each_kind_keeps_its_own_limit_and_units()
    test_a_step_the_station_set_no_limit_for_writes_null()
    test_a_queued_pass_keeps_the_limit()
    test_a_queued_pass_without_a_limit_keeps_the_field_empty()
    test_an_older_queue_file_is_carried_over_to_the_new_columns()
    test_the_flush_uploads_the_queued_limit()
    test_a_row_queued_without_a_limit_uploads_as_null()
    test_serial_rules_take_their_lengths_from_config_ini()
    print('ALL TESTS PASSED')
