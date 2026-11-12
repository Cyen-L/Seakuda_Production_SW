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
    def __init__(self, conn):
        self.conn = conn
        self._row = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.executed.append((' '.join(sql.split()), params))
        self._row = self.conn.results.pop(0) if self.conn.results else None

    def fetchone(self):
        return self._row

    def close(self):
        pass


class _FakeConn:
    """A connection that answers with the scripted rows and counts the outcome."""

    def __init__(self, results=()):
        self.results = list(results)
        self.executed = []
        self.committed = 0
        self.rolled_back = 0

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *exc):
        if exc_type is None:
            self.committed += 1
        else:
            self.rolled_back += 1
        return False

    def cursor(self):
        return _FakeCursor(self)

    def close(self):
        pass


# The row the first SELECT returns: parent id, old serial, model id, kind, unit serial.
OLD_PART = (100, 'PCBA-OLD', '410141', 'part', 'LCD-UNIT-1')
OLD_BATTERY = (100, 'BAT-OLD', '170004', 'battery', 'LCD-UNIT-1')


def _replace(results, new_serial='PCBA-NEW', operator='T1', composition_id=7):
    conn = _FakeConn(results)
    database.get_connection = lambda: conn
    try:
        outcome = database.replace_component(composition_id, new_serial, operator)
    finally:
        del database.get_connection
    return outcome, conn


def _refused(results, new_serial='PCBA-NEW', operator='T1'):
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
    outcome, conn = _replace([OLD_PART, None, (77,)], new_serial='NEW-PART')

    assert outcome['installed'] == 'NEW-PART'
    item = next(params for sql, params in conn.executed
                if sql.startswith('INSERT INTO item'))
    assert item == ('NEW-PART', '410141', 'T1'), item
    insert = next(params for sql, params in conn.executed
                  if sql.startswith('INSERT INTO composition'))
    assert insert == (100, 77, 'T1')


def test_another_model_is_refused_and_nothing_is_written():
    message, conn = _refused([OLD_PART, (55, '410999')])

    assert 'a slot holds one model' in message
    assert conn.rolled_back == 1 and conn.committed == 0
    assert not any(sql.startswith('UPDATE composition') for sql, _ in conn.executed)


def test_a_part_still_fitted_elsewhere_is_refused():
    message, conn = _refused([OLD_PART, (55, '410141'), ('LCD-UNIT-2',)])

    assert 'still fitted in LCD-UNIT-2' in message
    assert conn.rolled_back == 1


def test_a_battery_that_was_never_registered_is_refused():
    message, conn = _refused([OLD_BATTERY, None], new_serial='BAT-NEW')

    assert 'has to come from its own station' in message
    assert conn.rolled_back == 1


def test_replacing_a_part_with_itself_is_refused():
    message, _ = _refused([OLD_PART], new_serial='PCBA-OLD')

    assert 'already fitted in LCD-UNIT-1' in message


def test_a_row_that_is_no_longer_fitted_is_refused():
    message, _ = _refused([None])

    assert 'not fitted any more' in message


def test_an_operator_is_required_before_anything_is_written():
    try:
        database.replace_component(7, 'PCBA-NEW', '   ')
    except ValueError as exc:
        assert 'operator is required' in str(exc)
    else:
        raise AssertionError('an empty operator must be refused')


def test_a_replacement_serial_is_required():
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
