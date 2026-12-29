"""Importing a supplier's PCBA step logs, checked against a connection that records SQL.

The parsing (file name, header, timestamps, pass rule) is tested on real CSV files in
a temp folder; the write path runs against a stand-in connection and a stand-in
execute_values, so the statements that would reach ft_result/ft_detail are asserted
without a database.

Run with:  python test_pcba_import.py
"""
import csv
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pcba_import

HEADER = pcba_import.STEP_LOG_HEADER


def write_run(root, model, name, results):
    """One step-log CSV the way the tester writes it."""
    folder = Path(root) / model
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    with path.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        for index, result in enumerate(results, start=1):
            row = {field: '' for field in HEADER}
            row['Step'] = str(index)
            row['Timestamp'] = f'2026-11-12 10:00:{index:02d}'
            row['Device'] = 'LCD'
            row['Action'] = 'QUERY'
            row['Result'] = result
            writer.writerow([row[field] for field in HEADER])
    return path


class _FakeCursor:
    """Records each SQL statement and keeps the last scripted row for fetchone()."""

    def __init__(self, conn):
        """Bind to the fake connection that owns the queued results."""
        self.conn = conn
        self._row = None

    def __enter__(self):
        """Allow `with conn.cursor() as cur`."""
        return self

    def __exit__(self, *exc):
        """Leave the `with` block without suppressing an exception."""
        return False

    def execute(self, sql, params=None):
        """Log the whitespace-collapsed SQL and pop the next queued result row."""
        self.conn.executed.append((' '.join(sql.split()), params))
        self._row = self.conn.results.pop(0) if self.conn.results else None

    def fetchone(self):
        """The row the last statement queued, or None."""
        return self._row

    def close(self):
        """No-op: the fake cursor/connection holds no resource to release."""
        pass


class _FakeConn:
    """In-memory stand-in for the shared connection: counts commits and rollbacks."""

    def __init__(self, results=()):
        """Queue the result rows the statements will consume, in order."""
        self.results = list(results)
        self.executed = []
        self.committed = 0
        self.rolled_back = 0

    def __enter__(self):
        """Enter the transaction block."""
        return self

    def __exit__(self, exc_type, *exc):
        """Count a commit when the block ends cleanly, a rollback when it raises."""
        if exc_type is None:
            self.committed += 1
        else:
            self.rolled_back += 1
        return False

    def cursor(self):
        """A cursor bound to this connection."""
        return _FakeCursor(self)

    def close(self):
        """No-op: the fake cursor/connection holds no resource to release."""
        pass


def _import(root, results, operator='T1'):
    """Import every CSV under `root` against a fake connection.

    execute_values is replaced by a recorder, so the bulk ft_detail insert is captured
    instead of sent: returns (summary, fake conn, captured (sql, values) pairs).
    """
    conn = _FakeConn(results)
    captured = []

    def record(cur, sql, values):
        """Stand in for psycopg2.extras.execute_values: keep the SQL and the rows."""
        captured.append((' '.join(sql.split()), values))

    pcba_import.database.get_connection = lambda: conn
    pcba_import.execute_values = record
    try:
        summary = pcba_import.import_runs(root, operator)
    finally:
        del pcba_import.database.get_connection
        del pcba_import.execute_values
    return summary, conn, captured


def test_the_file_name_carries_the_serial_and_the_revision():
    """Both <serial>_r<rev> and <date>_<time>_<serial>_r<rev> names are understood."""
    assert pcba_import.parse_file_name('4101410226110005_r2.csv') == ('4101410226110005', 2)
    assert pcba_import.parse_file_name('2026-11-12_100000_4101410226110005_r3.csv') == (
        '4101410226110005', 3)


def test_a_name_without_a_revision_is_refused():
    """A file name without _r<rev> is rejected with the expected pattern in the message."""
    try:
        pcba_import.parse_file_name('4101410226110005.csv')
    except ValueError as exc:
        assert 'expected <serial>_r<revision>.csv' in str(exc), exc
    else:
        raise AssertionError('a file name without a revision must be refused')


def test_pass_needs_every_step_to_pass_or_skip():
    """N/A counts as passed; a single FAIL makes the whole run fail."""
    with tempfile.TemporaryDirectory() as tmp:
        good = write_run(tmp, '410141', 'PCBA1_r2.csv', ['PASS', 'N/A', 'PASS'])
        bad = write_run(tmp, '410141', 'PCBA2_r2.csv', ['PASS', 'FAIL'])

        assert pcba_import.read_run(good)['passed'] is True
        assert pcba_import.read_run(bad)['passed'] is False


def test_the_run_is_stamped_with_its_last_step():
    """produced_time is the latest Step Timestamp; steps are kept in file order."""
    with tempfile.TemporaryDirectory() as tmp:
        path = write_run(tmp, '410141', 'PCBA1_r2.csv', ['PASS', 'PASS', 'PASS'])

        run = pcba_import.read_run(path)

    assert run['produced_time'] == datetime(2026, 11, 12, 10, 0, 3)
    assert [step for step, _, _ in run['steps']] == [1, 2, 3]


def test_a_wrong_header_is_refused():
    """A CSV whose column list differs from STEP_LOG_HEADER is rejected."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / '410141' / 'PCBA1_r2.csv'
        path.parent.mkdir(parents=True)
        path.write_text('Step,Result\n1,PASS\n', encoding='utf-8')

        try:
            pcba_import.read_run(path)
        except ValueError as exc:
            assert 'unexpected columns' in str(exc), exc
        else:
            raise AssertionError('a foreign CSV must be refused')


def test_import_creates_the_part_and_both_tables():
    """A new serial gets its item row, one ft_result and one ft_detail row per step."""
    with tempfile.TemporaryDirectory() as tmp:
        write_run(tmp, '410141', 'PCBA-NEW_r2.csv', ['PASS', 'PASS'])
        summary, conn, captured = _import(
            tmp, [('410141', 'part'), None, (555,), None, (900,)])

    assert summary['imported'] == ['PCBA-NEW_r2.csv']
    assert summary['details'] == 2
    assert conn.committed == 1 and conn.rolled_back == 0

    item = next(params for sql, params in conn.executed if sql.startswith('INSERT INTO item'))
    assert item == ('PCBA-NEW', '410141', 'T1'), item

    result = next(params for sql, params in conn.executed
                  if sql.startswith('INSERT INTO ft_result'))
    assert result == ('T1', 555, 'PCBA', datetime(2026, 11, 12, 10, 0, 2), True, 2), result

    assert captured and len(captured[0][1]) == 2, captured
    assert captured[0][1][0][:3] == (900, 1, datetime(2026, 11, 12, 10, 0, 1))


def test_a_run_already_in_the_database_is_skipped():
    """Same item and produced_time already in ft_result: reported as skipped, nothing written."""
    with tempfile.TemporaryDirectory() as tmp:
        write_run(tmp, '410141', 'PCBA-NEW_r2.csv', ['PASS'])
        summary, conn, captured = _import(
            tmp, [('410141', 'part'), (555, '410141'), (1,)])

    assert summary['imported'] == [] and summary['skipped'] == ['PCBA-NEW_r2.csv']
    assert not any(sql.startswith('INSERT INTO ft_result') for sql, _ in conn.executed)
    assert captured == []


def test_a_model_that_is_not_a_part_is_refused():
    """The folder name has to be a model of kind 'part'; a product model is refused."""
    with tempfile.TemporaryDirectory() as tmp:
        write_run(tmp, '905021', 'BOARD_r2.csv', ['PASS'])
        summary, conn, _ = _import(tmp, [('905021', 'product')])

    assert summary['imported'] == []
    assert 'is a product, not a part' in summary['failed'][0][1]


def test_a_serial_of_another_model_is_refused():
    """An existing serial of a different model is refused and the transaction rolls back."""
    with tempfile.TemporaryDirectory() as tmp:
        write_run(tmp, '410141', 'PCBA-NEW_r2.csv', ['PASS'])
        summary, conn, _ = _import(tmp, [('410141', 'part'), (555, '999999')])

    assert summary['imported'] == []
    assert 'is model 999999, not 410141' in summary['failed'][0][1]
    assert conn.rolled_back == 1


def test_an_empty_operator_is_refused_before_anything_is_imported():
    """A blank operator is refused before any file is read or connection opened."""
    with tempfile.TemporaryDirectory() as tmp:
        write_run(tmp, '410141', 'PCBA-NEW_r2.csv', ['PASS'])

        try:
            pcba_import.import_runs(tmp, '   ')
        except ValueError as exc:
            assert 'operator is required' in str(exc)
        else:
            raise AssertionError('an empty operator must be refused')


if __name__ == '__main__':
    test_the_file_name_carries_the_serial_and_the_revision()
    test_a_name_without_a_revision_is_refused()
    test_pass_needs_every_step_to_pass_or_skip()
    test_the_run_is_stamped_with_its_last_step()
    test_a_wrong_header_is_refused()
    test_import_creates_the_part_and_both_tables()
    test_a_run_already_in_the_database_is_skipped()
    test_a_model_that_is_not_a_part_is_refused()
    test_a_serial_of_another_model_is_refused()
    test_an_empty_operator_is_refused_before_anything_is_imported()
    print('ALL TESTS PASSED')
