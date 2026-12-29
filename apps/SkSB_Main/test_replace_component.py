"""Replacing a fitted component, checked against a connection that records the SQL.

The swap is two writes that must land together: the old composition row stamped
removed_at/removed_by, and a new row for the replacement. Every refusal has to roll
back, so a half-done swap never reaches the database.

Run with:  python test_replace_component.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import database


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
    """A connection that answers with the scripted rows and counts the outcome."""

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


# The row the first SELECT returns: parent id, old serial, model id, kind, unit serial.
OLD_PART = (100, 'PCBA-OLD', '410141', 'part', 'LCD-UNIT-1')
OLD_BATTERY = (100, 'BAT-OLD', '170004', 'battery', 'LCD-UNIT-1')


def _replace(results, new_serial='PCBA-NEW', operator='T1', composition_id=7):
    """Run replace_component against a fake connection with the scripted results."""
    conn = _FakeConn(results)
    database.get_connection = lambda: conn
    try:
        outcome = database.replace_component(composition_id, new_serial, operator)
    finally:
        del database.get_connection
    return outcome, conn


def _refused(results, new_serial='PCBA-NEW', operator='T1'):
    """Run replace_component expecting a ValueError; returns (message, fake conn)."""
    conn = _FakeConn(results)
    database.get_connection = lambda: conn
    try:
        try:
            database.replace_component(7, new_serial, operator)
        except ValueError as exc:
            return str(exc), conn
        raise AssertionError('the replacement was expected to be refused')
    finally:
        del database.get_connection


def test_a_fitted_part_is_swapped_in_one_commit():
    """The old row is stamped removed_at and a new composition row is inserted, together."""
    outcome, conn = _replace([OLD_PART, (55, '410141'), None])

    assert outcome == {'unit': 'LCD-UNIT-1', 'removed': 'PCBA-OLD',
                       'installed': 'PCBA-NEW'}
    assert conn.committed == 1 and conn.rolled_back == 0
    statements = [sql for sql, _ in conn.executed]
    assert any(sql.startswith('UPDATE composition SET removed_at') for sql in statements)
    insert = next(params for sql, params in conn.executed
                  if sql.startswith('INSERT INTO composition'))
    assert insert == (100, 55, 'T1'), insert


def test_a_part_never_used_before_gets_its_item():
    """An unknown part serial is created as a new item under the slot's model."""
    outcome, conn = _replace([OLD_PART, None, (77,)], new_serial='NEW-PART')

    assert outcome['installed'] == 'NEW-PART'
    item = next(params for sql, params in conn.executed
                if sql.startswith('INSERT INTO item'))
    assert item == ('NEW-PART', '410141', 'T1'), item
    insert = next(params for sql, params in conn.executed
                  if sql.startswith('INSERT INTO composition'))
    assert insert == (100, 77, 'T1')


def test_another_model_is_refused_and_nothing_is_written():
    """A replacement of a different model breaks the BOM, so nothing is written."""
    message, conn = _refused([OLD_PART, (55, '410999')])

    assert 'a slot holds one model' in message
    assert conn.rolled_back == 1 and conn.committed == 0
    assert not any(sql.startswith('UPDATE composition') for sql, _ in conn.executed)


def test_a_part_still_fitted_elsewhere_is_refused():
    """A serial that is already live in another unit cannot be fitted twice."""
    message, conn = _refused([OLD_PART, (55, '410141'), ('LCD-UNIT-2',)])

    assert 'still fitted in LCD-UNIT-2' in message
    assert conn.rolled_back == 1


def test_a_battery_that_was_never_registered_is_refused():
    """Only a part may be created here; a battery has to exist from its own station."""
    message, conn = _refused([OLD_BATTERY, None], new_serial='BAT-NEW')

    assert 'has to come from its own station' in message
    assert conn.rolled_back == 1


def test_replacing_a_part_with_itself_is_refused():
    """Fitting the serial the slot already holds is refused."""
    message, _ = _refused([OLD_PART], new_serial='PCBA-OLD')

    assert 'already fitted in LCD-UNIT-1' in message


def test_a_row_that_is_no_longer_fitted_is_refused():
    """A composition row already stamped removed_at cannot be replaced a second time."""
    message, _ = _refused([None])

    assert 'not fitted any more' in message


def test_an_operator_is_required_before_anything_is_written():
    """A blank operator is refused before any connection is opened."""
    try:
        database.replace_component(7, 'PCBA-NEW', '   ')
    except ValueError as exc:
        assert 'operator is required' in str(exc)
    else:
        raise AssertionError('an empty operator must be refused')


def test_a_replacement_serial_is_required():
    """A blank replacement serial is refused before any connection is opened."""
    try:
        database.replace_component(7, '  ', 'T1')
    except ValueError as exc:
        assert 'serial is required' in str(exc)
    else:
        raise AssertionError('an empty serial must be refused')


if __name__ == '__main__':
    test_a_fitted_part_is_swapped_in_one_commit()
    test_a_part_never_used_before_gets_its_item()
    test_another_model_is_refused_and_nothing_is_written()
    test_a_part_still_fitted_elsewhere_is_refused()
    test_a_battery_that_was_never_registered_is_refused()
    test_replacing_a_part_with_itself_is_refused()
    test_a_row_that_is_no_longer_fitted_is_refused()
    test_an_operator_is_required_before_anything_is_written()
    test_a_replacement_serial_is_required()
    print('ALL TESTS PASSED')
