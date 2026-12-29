"""Tests for the FT offline queue.

Run with:  python tests/test_offline.py

No database and no hardware: the queue is CSV files in a temporary folder, and
get_connection() is replaced by a stub that records the SQL it is handed.
"""
import csv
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


# Patched at import time: the stub cursor below cannot execute the real
# execute_values, so every call is recorded instead.
offline.execute_values = _record_execute_values


class _FakeCursor:
    """Records the SQL and answers with a fixed ft_result id; can be told to raise."""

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
    """A connection whose cursor is a _FakeCursor; `fail` fakes an outage."""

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
        self._original_result = offline.paths.result_dir
        offline.paths.data_dir = lambda: Path(self._tmp.name)
        offline.paths.result_dir = lambda: Path(self._tmp.name) / 'result'
        return Path(self._tmp.name)

    def __exit__(self, *exc):
        offline.paths.data_dir = self._original
        offline.paths.result_dir = self._original_result
        self._tmp.cleanup()
        return False


def _run(details=2):
    """Queue one passing run of `details` detail rows and return nothing."""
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


def test_a_local_run_is_one_file_named_by_serial_and_time():
    """Any rig with the connection check off (bench debugging) keeps its runs."""
    with _TempData() as tmp:
        path = Path(offline.local_run('SN-1', datetime(2026, 10, 20, 9, 30, 0),
                                      _pcba_details()))

        assert path == tmp / 'result' / 'SN-1-261020093000.csv'
        assert offline.pending_runs() == 0
        assert not (tmp / offline.RESULT_CSV).exists()
        assert not (tmp / offline.DETAIL_CSV).exists()

        with path.open(newline='', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            rows = list(reader)
        assert reader.fieldnames == offline.STEP_LOG_HEADER
        assert [row['Step'] for row in rows] == ['1', '2']
        assert rows[0]['Timestamp'] == '2026-10-20 09:30:00'
        assert rows[1]['Result'] == 'FAIL'

        conn = _FakeConn()
        offline.database.get_connection = lambda: conn
        try:
            assert offline.flush() == (0, None)
        finally:
            del offline.database.get_connection
        assert conn.executed == []


def test_each_local_run_gets_a_file_of_its_own():
    with _TempData() as tmp:
        first = Path(offline.local_run('SN-1', datetime(2026, 10, 20, 9, 30, 0),
                                       _pcba_details()))
        second = Path(offline.local_run('SN-1', datetime(2026, 10, 20, 9, 30, 0),
                                        _pcba_details()))

        assert first.name == 'SN-1-261020093000.csv'
        # Two runs in the same second on the same serial: the first file is kept.
        assert second.name == 'SN-1-261020093000_2.csv'
        assert sorted(p.name for p in (tmp / 'result').glob('*.csv')) == [
            'SN-1-261020093000.csv', 'SN-1-261020093000_2.csv']


def _pcba_details():
    """Two PCBA detail rows: one PASS step and one FAIL step, in the tester's columns."""
    return [
        {'step': 1, 'tested_at': datetime(2026, 10, 20, 9, 30, 0), 'device': 'PSU1',
         'action': 'SET', 'command': 'VOLT 3.3', 'result': 'PASS',
         'measurement_items': 'Voltage', 'measurement_values': '3.3',
         'measurement_units': 'V', 'lower_limits': '3.1', 'upper_limits': '3.5',
         'response': 'OK', 'info': '', 'test_item': 'Power on',
         'test_description': 'unit powers up'},
        {'step': 2, 'tested_at': datetime(2026, 10, 20, 9, 30, 5), 'device': 'DMM1',
         'action': 'READ', 'command': 'MEAS:VOLT?', 'result': 'FAIL',
         'measurement_items': 'Voltage', 'measurement_values': '2.0',
         'measurement_units': 'V', 'lower_limits': '3.1', 'upper_limits': '3.5',
         'response': '2.0', 'info': 'out of range', 'test_item': 'Output voltage',
         'test_description': 'output holds 3.3 V'},
    ]


def test_a_pcba_run_is_one_csv_per_board_in_the_tester_layout():
    with _TempData() as tmp:
        path = Path(offline.pcba_run('410028', '4100229999990010',
                                     datetime(2026, 10, 20, 9, 30, 0), _pcba_details(), 3))

        assert path == tmp / offline.PCBA_DIR / '410028' / '4100229999990010_r3.csv'
        with path.open(newline='', encoding='utf-8') as f:
            rows = list(csv.DictReader(f))

        # The header db/sql/import_ft_csvs.py checks its files against, in its order.
        assert tuple(rows[0].keys()) == (
            'Step', 'Timestamp', 'Device', 'Action', 'Command', 'Result',
            'MeasurementItems', 'MeasurementValues', 'MeasurementUnits',
            'LowerLimits', 'UpperLimits', 'Response', 'Info', 'TestItem',
            'TestDescription')
        assert [row['Step'] for row in rows] == ['1', '2']
        assert rows[0]['Timestamp'] == '2026-10-20 09:30:00'
        assert rows[0]['MeasurementValues'] == '3.3' and rows[1]['Result'] == 'FAIL'


def test_a_second_run_on_the_same_board_keeps_the_first_file():
    with _TempData() as tmp:
        first = Path(offline.pcba_run('410028', '4100229999990010',
                                      datetime(2026, 10, 20, 9, 30, 0), _pcba_details(), 3))
        second = Path(offline.pcba_run('410028', '4100229999990010',
                                       datetime(2026, 10, 21, 10, 15, 33), _pcba_details(), 3))

        assert first != second and first.exists() and second.exists()
        # The later run is stamped; the serial and its revision stay in the name.
        assert first.name == '4100229999990010_r3.csv'
        assert second.name == '2026-10-21_101533_4100229999990010_r3.csv'
        assert second.parent.name == '410028'


def test_a_pcba_file_is_never_queued_or_uploaded():
    with _TempData() as tmp:
        offline.pcba_run('410028', '4100229999990010', datetime(2026, 10, 20, 9, 30, 0),
                         _pcba_details(), 3)

        assert offline.pending_runs() == 0
        assert not (tmp / offline.RESULT_CSV).exists()
        assert not (tmp / offline.DETAIL_CSV).exists()

        conn = _FakeConn()
        offline.database.get_connection = lambda: conn
        try:
            assert offline.flush() == (0, None)
        finally:
            del offline.database.get_connection
        assert conn.executed == []


def test_an_unuploaded_run_is_noted_in_an_append_only_txt():
    with _TempData() as tmp:
        first = offline.note_unuploaded_run(
            'SN-1', datetime(2026, 10, 20, 9, 30, 0), 'E1', 42, 'Functional', True,
            'server closed\nconnection', logged_at=datetime(2026, 10, 20, 9, 31, 0))
        second = offline.note_unuploaded_run(
            'SN-2', datetime(2026, 10, 20, 9, 40, 0), 'E1', 43, 'Functional', False,
            'timeout', logged_at=datetime(2026, 10, 20, 9, 41, 0))

        assert Path(first) == tmp / 'result' / offline.UNUPLOADED_NOTE
        assert Path(second) == Path(first)
        lines = Path(first).read_text(encoding='utf-8').splitlines()
        assert lines[0].split('\t') == offline.UNUPLOADED_HEADER
        assert len(lines) == 3
        assert lines[1].split('\t') == [
            '2026-10-20 09:31:00', 'SN-1', '2026-10-20 09:30:00', 'E1', '42',
            'Functional', 'True', 'server closed connection']
        assert lines[2].split('\t')[-1] == 'timeout'
        assert offline.pending_runs() == 0


def test_a_queued_row_with_a_control_character_still_uploads():
    """A file queued by an older build must heal on the next flush, not block forever.

    PostgreSQL refuses a string literal containing NUL and rolls the run back over
    it, so the value is cleaned on the way in - both when the row is queued and
    when it is finally sent.
    """
    with _TempData():
        offline._append(offline.RESULT_CSV, offline.RESULT_HEADER,
                        {'item_id': '42', 'produced_time': '2026-11-12 11:42:35',
                         'employee_id': 'E1', 'test_type': 'Functional', 'pass': 'True',
                         'revision_ver': '2'})
        offline._append(offline.DETAIL_CSV, offline.DETAIL_HEADER,
                        {'item_id': '42', 'produced_time': '2026-11-12 11:42:35',
                         'step': '18', 'tested_at': '2026-11-12 11:42:35',
                         'device': 'LCD', 'action': 'BUTTON_CHECK', 'command': 'x01U',
                         'result': 'PASS', 'response': 'pre\x00post',
                         'info': 'pre\x00post', 'test_item': 'Press',
                         'test_description': 'button'})

        conn = _FakeConn()
        offline.database.get_connection = lambda: conn
        try:
            uploaded, error = offline.flush()
        finally:
            del offline.database.get_connection

        assert (uploaded, error) == (1, None)
        detail = next(p for s, p in conn.executed if s.startswith('INSERT INTO ft_detail'))
        # (ft_result_id, step, tested_at) then DETAIL_COLUMNS: response, info at 12, 13.
        assert detail[0][12] == 'prepost' and detail[0][13] == 'prepost'
        assert all('\x00' not in str(value) for value in detail[0])


if __name__ == '__main__':
    test_a_run_is_written_to_both_files()
    test_flush_uploads_a_run_and_empties_the_queue()
    test_a_run_already_in_the_database_is_not_duplicated()
    test_an_unreachable_database_keeps_the_run()
    test_two_runs_queue_and_upload_in_order()
    test_a_local_run_is_one_file_named_by_serial_and_time()
    test_each_local_run_gets_a_file_of_its_own()
    test_a_pcba_run_is_one_csv_per_board_in_the_tester_layout()
    test_a_second_run_on_the_same_board_keeps_the_first_file()
    test_a_pcba_file_is_never_queued_or_uploaded()
    test_an_unuploaded_run_is_noted_in_an_append_only_txt()
    test_a_queued_row_with_a_control_character_still_uploads()
    print('ALL TESTS PASSED')
