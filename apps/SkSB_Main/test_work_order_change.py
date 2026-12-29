"""Changing a unit's work order, checked against a connection that records the SQL.

The change must be one transaction: the unit, its live non-part descendants and the
check on the target work order land together or not at all. Parts stay without a work
order, removed components and components still fitted in a unit are not touched here.

Run with:  python test_work_order_change.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import database


class _FakeCursor:
    """Records each SQL statement and hands back the next canned result set."""

    def __init__(self, conn):
        """Bind to the fake connection that owns the queued results."""
        self.conn = conn
        self.rows = []

    def __enter__(self):
        """Allow `with conn.cursor() as cur`."""
        return self

    def __exit__(self, *exc):
        """Leave the `with` block without suppressing an exception."""
        return False

    def execute(self, sql, params=None):
        """Log the whitespace-collapsed SQL and pop the next queued result."""
        self.conn.executed.append((' '.join(sql.split()), params))
        self.rows = self.conn.results.pop(0) if self.conn.results else []

    def fetchone(self):
        """First row of the last result, or None."""
        return self.rows[0] if self.rows else None

    def fetchall(self):
        """Every row of the last result."""
        return list(self.rows)

    def close(self):
        """No-op: the fake cursor/connection holds no resource to release."""
        pass


class _FakeConn:
    """In-memory stand-in for the shared connection: counts commits and rollbacks."""

    def __init__(self, results=()):
        """Queue the result sets the statements will consume, in order."""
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


UNIT = (1, 'UNIT-1', 'M1', 'Unit', 'product', 'WO1')
BATTERY = (2, 'BAT-1', 'B1', 'Battery', 'battery', 'WO1')
PART = (3, 'PART-1', 'P1', 'Part', 'part', 'WO1')
SUB = (4, 'SUB-1', 'S1', 'Sub', 'product', 'WO2')


def _change(results, item_id=1, new_work_order='WO2', operator='T1'):
    """Run change_work_order against a fake connection with the canned results."""
    conn = _FakeConn(results)
    database.get_connection = lambda: conn
    try:
        outcome = database.change_work_order(item_id, new_work_order, operator)
    finally:
        del database.get_connection
    return outcome, conn


def _refused(results, item_id=1, new_work_order='WO2', operator='T1'):
    """Run change_work_order expecting a ValueError; returns (message, fake conn)."""
    conn = _FakeConn(results)
    database.get_connection = lambda: conn
    try:
        try:
            database.change_work_order(item_id, new_work_order, operator)
        except ValueError as exc:
            return str(exc), conn
        raise AssertionError('the change was expected to be refused')
    finally:
        del database.get_connection


def test_a_unit_moves_with_its_fitted_batteries_and_subassemblies():
    """The unit, its battery and its sub-assembly move in one UPDATE; the part is skipped
    and the sub-assembly already in the target work order is not counted as changed."""
    results = [[UNIT], [], [UNIT, BATTERY, PART, SUB], [('M1', 'PROCESSING')],
               [(1, 'UNIT-1', 'product', 'WO1'), (2, 'BAT-1', 'battery', 'WO1'),
                (4, 'SUB-1', 'product', 'WO2')]]
    outcome, conn = _change(results)

    assert outcome['serial'] == 'UNIT-1'
    assert outcome['old_work_order'] == 'WO1' and outcome['new_work_order'] == 'WO2'
    assert [entry['serial'] for entry in outcome['changed']] == ['UNIT-1', 'BAT-1']
    assert outcome['parts_untouched'] == 1
    assert conn.committed == 1 and conn.rolled_back == 0

    update = next((sql, params) for sql, params in conn.executed
                  if sql.startswith('UPDATE item'))
    assert update == ('UPDATE item SET work_order_id = %s WHERE id = ANY(%s::bigint[])',
                      ('WO2', [1, 2])), update
    tree_sql = next(sql for sql, _ in conn.executed if sql.startswith('WITH RECURSIVE'))
    assert 'removed_at IS NULL' in tree_sql and 't.depth < %s' in tree_sql


def test_a_standalone_battery_moves_without_the_model_check():
    """A battery is not a product, so the work order's product model is not compared."""
    battery = (5, 'BAT-STAND', 'B1', 'Battery', 'battery', 'WO1')
    results = [[battery], [], [battery], [('M1', 'PROCESSING')],
               [(5, 'BAT-STAND', 'battery', 'WO1')]]
    outcome, conn = _change(results, item_id=5)

    assert [entry['serial'] for entry in outcome['changed']] == ['BAT-STAND']
    assert conn.committed == 1


def test_a_fitted_component_is_refused_and_tells_which_unit():
    """A component still fitted in a unit is refused, naming that unit."""
    message, conn = _refused([[BATTERY], [('UNIT-9',)]])
    assert 'fitted in UNIT-9' in message and 'change that unit' in message
    assert conn.rolled_back == 1 and conn.committed == 0
    assert not any(sql.startswith('UPDATE item') for sql, _ in conn.executed)


def test_a_part_is_refused():
    """A raw part has no work order, so it cannot be moved."""
    message, conn = _refused([[PART]])
    assert 'parts carry no work order' in message
    assert conn.rolled_back == 1


def test_only_processing_work_orders_are_accepted():
    """The target work order has to be PROCESSING; a COMPLETED one is refused."""
    message, conn = _refused([[UNIT], [], [UNIT], [('M1', 'COMPLETED')]])
    assert 'is COMPLETED' in message and 'PROCESSING' in message
    assert conn.rolled_back == 1


def test_a_missing_work_order_is_refused():
    """A target work order id that does not exist is refused."""
    message, conn = _refused([[UNIT], [], [UNIT], []])
    assert 'does not exist' in message
    assert conn.rolled_back == 1


def test_a_model_that_does_not_match_the_work_order_is_refused():
    """A product can only move to a work order whose product model is its own."""
    message, conn = _refused([[UNIT], [], [UNIT], [('M9', 'PROCESSING')]])
    assert 'is model M1' in message and 'is for M9' in message
    assert conn.rolled_back == 1


def test_a_unit_already_in_that_work_order_is_refused():
    """Moving a unit to its current work order is refused rather than written as a no-op."""
    message, conn = _refused([[UNIT], [], [UNIT]], new_work_order='WO1')
    assert 'already in work order WO1' in message
    assert conn.rolled_back == 1


def test_an_operator_is_required_before_connecting():
    """A blank operator is refused before any connection is opened."""
    try:
        database.change_work_order(1, 'WO2', '   ')
    except ValueError as exc:
        assert 'operator is required' in str(exc)
    else:
        raise AssertionError('an empty operator must be refused')


def test_the_preview_touches_nothing_and_counts_parts():
    """The preview returns the rows that would move, with no UPDATE and no commit."""
    conn = _FakeConn([[UNIT], [], [UNIT, BATTERY, PART, SUB]])
    database.get_connection = lambda: conn
    try:
        plan = database.preview_work_order_change(1)
    finally:
        del database.get_connection

    assert plan['item']['serial'] == 'UNIT-1'
    assert [target['serial'] for target in plan['targets']] == ['UNIT-1', 'BAT-1', 'SUB-1']
    assert plan['parts_untouched'] == 1
    assert conn.committed == 0
    assert not any(sql.startswith('UPDATE') for sql, _ in conn.executed)


if __name__ == '__main__':
    test_a_unit_moves_with_its_fitted_batteries_and_subassemblies()
    test_a_standalone_battery_moves_without_the_model_check()
    test_a_fitted_component_is_refused_and_tells_which_unit()
    test_a_part_is_refused()
    test_only_processing_work_orders_are_accepted()
    test_a_missing_work_order_is_refused()
    test_a_model_that_does_not_match_the_work_order_is_refused()
    test_a_unit_already_in_that_work_order_is_refused()
    test_an_operator_is_required_before_connecting()
    test_the_preview_touches_nothing_and_counts_parts()
    print('ALL TESTS PASSED')
