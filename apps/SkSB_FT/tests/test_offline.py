"""Tests for the FT offline queue.

Run with:  python tests/test_offline.py

No database and no hardware: the queue is CSV files in a temporary folder, and
get_connection() is replaced by a stub that records the SQL it is handed.
"""
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import offline  # noqa: E402


def _record_execute_values(cur, sql, values):
    """Stand in for psycopg2's execute_values: the stub cursor cannot run it."""
    cur._conn.executed.append((' '.join(sql.split()), values))


offline.execute_values = _record_execute_values


class _FakeCursor:
    def __init__(self, conn):
        self._conn = conn
        self._row = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        flat = ' '.join(sql.split())
        self._conn.executed.append((flat, params))
        if self._conn.fail is not None:
            raise self._conn.fail
        if flat.startswith('INSERT INTO ft_result'):
            # None means "the row was already there" (ON CONFLICT DO NOTHING).
            self._row = None if self._conn.already_there else (11,)
        elif flat.startswith('SELECT id FROM ft_result'):
            self._row = (11,)
        else:
            self._row = None

    def fetchone(self):
        return self._row


class _FakeConn:
    def __init__(self):
        self.executed = []
        self.fail = None
        self.already_there = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _FakeCursor(self)

    def close(self):
        pass


class _TempData:
    """Point offline at a temporary data folder for the duration of a block."""

    def __enter__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._original = offline.paths.data_dir
        offline.paths.data_dir = lambda: Path(self._tmp.name)
        return Path(self._tmp.name)

    def __exit__(self, *exc):
        offline.paths.data_dir = self._original
        self._tmp.cleanup()
        return False


def _run(details=2):
    rows = [{'step': 100 + i, 'tested_at': datetime(2026, 10, 20, 9, 30, i),
             'device': 'PSU1', 'action': 'SET', 'command': 'VOLT 3.3', 'result': 'PASS',
             'measurement_items': 'Voltage', 'measurement_values': '3.3',
             'measurement_units': 'V', 'lower_limits': '-', 'upper_limits': '-',
             'response': 'OK', 'info': '', 'test_item': 'Power on',
             'test_description': 'unit powers up'}
            for i in range(details)]
    offline.queue_run('E1', 42, 'Functional', datetime(2026, 10, 20, 9, 30, 0), True, rows,
                      3)


def test_a_run_is_written_to_both_files():
    with _TempData() as tmp:
        _run()
        assert (tmp / 'ft_result.csv').exists() and (tmp / 'ft_detail.csv').exists()
        assert offline.pending_runs() == 1

        header = offline._read_csv('ft_result.csv', offline.RESULT_HEADER)[0]
        assert header['item_id'] == '42' and header['revision_ver'] == '3'
        assert header['pass'] == 'True' and header['produced_time'] == '2026-10-20 09:30:00'

        details = offline._read_csv('ft_detail.csv', offline.DETAIL_HEADER)
        assert len(details) == 2
        assert {row['item_id'] for row in details} == {'42'}
        assert details[0]['tested_at'] == '2026-10-20 09:30:00'


def test_flush_uploads_a_run_and_empties_the_queue():
    with _TempData():
        _run()
        conn = _FakeConn()
        offline.database.get_connection = lambda: conn
        try:
            uploaded, error = offline.flush()
        finally:
            del offline.database.get_connection

        assert (uploaded, error) == (1, None)
        assert offline.pending_runs() == 0
        assert offline._read_csv('ft_detail.csv', offline.DETAIL_HEADER) == []

        insert = next(p for s, p in conn.executed if s.startswith('INSERT INTO ft_result'))
        # item_id and revision travel as numbers; pass as a real boolean.
        assert insert[1] == 42 and insert[5] == 3 and insert[4] is True
        detail_inserts = [p for s, p in conn.executed if s.startswith('INSERT INTO ft_detail')]
        assert len(detail_inserts) == 1 and len(detail_inserts[0]) == 2


def test_a_run_already_in_the_database_is_not_duplicated():
    """Re-uploading after a crash mid-flush must be harmless."""
    with _TempData():
        _run()
        conn = _FakeConn()
        conn.already_there = True
        offline.database.get_connection = lambda: conn
        try:
            uploaded, error = offline.flush()
        finally:
            del offline.database.get_connection

        assert (uploaded, error) == (1, None)
        assert any(s.startswith('SELECT id FROM ft_result') for s, _ in conn.executed)
        assert offline.pending_runs() == 0


def test_an_unreachable_database_keeps_the_run():
    with _TempData():
        _run()
        conn = _FakeConn()
        conn.fail = ConnectionError('server closed the connection unexpectedly')
        offline.database.get_connection = lambda: conn
        try:
            uploaded, error = offline.flush()
        finally:
            del offline.database.get_connection

        assert uploaded == 0 and error and 'server closed' in error
        assert offline.pending_runs() == 1
        assert len(offline._read_csv('ft_detail.csv', offline.DETAIL_HEADER)) == 2


def test_two_runs_queue_and_upload_in_order():
    with _TempData():
        _run()
        offline.queue_run('E2', 43, 'PCBA', datetime(2026, 10, 20, 9, 40, 0), False,
                          [{'step': 1, 'tested_at': datetime(2026, 10, 20, 9, 40, 0)}], 3)
        assert offline.pending_runs() == 2

        conn = _FakeConn()
        offline.database.get_connection = lambda: conn
        try:
            uploaded, error = offline.flush()
        finally:
            del offline.database.get_connection

        assert (uploaded, error) == (2, None)
        assert offline.pending_runs() == 0
        headers = [p for s, p in conn.executed if s.startswith('INSERT INTO ft_result')]
        assert [h[1] for h in headers] == [42, 43]
        assert [h[4] for h in headers] == [True, False]


def test_a_debug_run_goes_to_its_own_folder_and_is_never_uploaded():
    """Debug mode must not be able to reach ft_result, even by accident."""
    with _TempData() as tmp:
        offline.debug_run('DEBUG', 'SN-1', 'Functional', datetime(2026, 10, 20, 9, 30, 0),
                          True, [{'step': 1, 'tested_at': datetime(2026, 10, 20, 9, 30, 0)}],
                          3)

        assert offline.pending_runs() == 0
        assert not (tmp / offline.RESULT_CSV).exists()
        assert not (tmp / offline.DETAIL_CSV).exists()

        folder = tmp / offline.DEBUG_DIR
        result = offline._read_csv(offline.DEBUG_RESULT_CSV, offline.RESULT_HEADER, folder)[0]
        assert result['item_id'] == 'SN-1' and result['employee_id'] == 'DEBUG'
        assert result['test_type'] == 'Functional' and result['revision_ver'] == '3'
        detail = offline._read_csv(offline.DEBUG_DETAIL_CSV, offline.DETAIL_HEADER, folder)[0]
        assert detail['item_id'] == 'SN-1' and detail['step'] == '1'

        conn = _FakeConn()
        offline.database.get_connection = lambda: conn
        try:
            assert offline.flush() == (0, None)
        finally:
            del offline.database.get_connection
        assert conn.executed == []


def test_a_debug_file_keeps_the_queue_columns_so_it_can_be_imported():
    with _TempData() as tmp:
        offline.debug_run('DEBUG', 'SN-1', 'Functional', datetime(2026, 10, 20, 9, 30, 0),
                          True, [{'step': 1, 'tested_at': datetime(2026, 10, 20, 9, 30, 0)}],
                          3)

        folder = tmp / offline.DEBUG_DIR
        result = offline._read_csv(offline.DEBUG_RESULT_CSV, offline.RESULT_HEADER, folder)
        detail = offline._read_csv(offline.DEBUG_DETAIL_CSV, offline.DETAIL_HEADER, folder)
        assert list(result[0].keys()) == offline.RESULT_HEADER
        assert list(detail[0].keys()) == offline.DETAIL_HEADER


if __name__ == '__main__':
    test_a_run_is_written_to_both_files()
    test_flush_uploads_a_run_and_empties_the_queue()
    test_a_run_already_in_the_database_is_not_duplicated()
    test_an_unreachable_database_keeps_the_run()
    test_two_runs_queue_and_upload_in_order()
    test_a_debug_run_goes_to_its_own_folder_and_is_never_uploaded()
    test_a_debug_file_keeps_the_queue_columns_so_it_can_be_imported()
    print('ALL TESTS PASSED')
