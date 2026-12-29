"""Deleting a linked unit, checked against a connection that records the SQL.

Deleting Z is one transaction: every test run whose subject is Z, every composition
row whose parent is Z and the item row Z land together or not at all. Components
(A, B, C) must never be deleted or stamped; they only become free again.

Run with:  python test_delete_linked_unit.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import database


class _FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.executed.append((' '.join(sql.split()), params))
        self.rows = self.conn.results.pop(0) if self.conn.results else []

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)

    def close(self):
        pass


class _FakeConn:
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


UNIT = (1, 'Z-UNIT', 'M1', 'Unit', 'product', 'WO1', 'PROCESSING')
COMPONENTS = [(101, 'PART-A', '410141', 'PCBA', 'part'),
              (102, 'BAT-B', '170004', 'Battery', 'battery')]
PLAN_RESULTS = [
    [UNIT],
    [],
    COMPONENTS,
    [(1,)],
    [(2,)],
    [(1,)],
    [(0,)],
    [(0,)],
    [(0,)],
    [(0,)],
]


def _delete(results, item_id=1, operator='T1'):
    conn = _FakeConn(results)
    database.get_connection = lambda: conn
    try:
        outcome = database.delete_linked_unit(item_id, operator)
    finally:
        del database.get_connection
    return outcome, conn


def _refused(results, item_id=1, operator='T1'):
    conn = _FakeConn(results)
    database.get_connection = lambda: conn
    try:
        try:
            database.delete_linked_unit(item_id, operator)
        except ValueError as exc:
            return str(exc), conn
        raise AssertionError('the delete was expected to be refused')
    finally:
        del database.get_connection


def test_a_unit_is_deleted_with_its_tests_and_links_in_one_commit():
    outcome, conn = _delete(PLAN_RESULTS)

    assert outcome['serial'] == 'Z-UNIT'
    assert outcome['components'] == ['PART-A', 'BAT-B']
    assert outcome['history_rows'] == 1
    assert outcome['tests'] == {'FT': 2, 'HP': 1, 'BI': 0, 'BS': 0, 'PC': 0, 'WD': 0}
    assert conn.committed == 1 and conn.rolled_back == 0
    first = conn.executed[0]
    assert first[0].endswith('FOR UPDATE OF i'), first
    deletes = [entry for entry in conn.executed if entry[0].startswith('DELETE')]
    assert deletes == [
        ('DELETE FROM ft_result WHERE item_id = %s', (1,)),
        ('DELETE FROM hp_result WHERE product_serial = %s', ('Z-UNIT',)),
        ('DELETE FROM bi_result WHERE item_id = %s', (1,)),
        ('DELETE FROM bs_result WHERE battery_id = %s', ('Z-UNIT',)),
        ('DELETE FROM pc_result WHERE battery_id = %s', ('Z-UNIT',)),
        ('DELETE FROM wd_result WHERE battery_id = %s', ('Z-UNIT',)),
        ('DELETE FROM composition WHERE parent_item_id = %s', (1,)),
        ('DELETE FROM item WHERE id = %s', (1,)),
    ], deletes


def test_components_are_never_deleted_or_stamped():
    _outcome, conn = _delete(PLAN_RESULTS)

    item_deletes = [params for sql, params in conn.executed
                    if sql == 'DELETE FROM item WHERE id = %s']
    assert item_deletes == [(1,)]
    component_deletes = [params for sql, params in conn.executed
                         if sql.startswith('DELETE') and sql != 'DELETE FROM item WHERE id = %s'
                         and params in [(101,), (102,), ('PART-A',), ('BAT-B',)]]
    assert component_deletes == []
    assert not any(sql.startswith('UPDATE composition') for sql, _ in conn.executed)


def test_a_unit_fitted_in_another_unit_is_refused():
    message, conn = _refused([[UNIT], [('PARENT-9',)]])

    assert 'is fitted in PARENT-9' in message
    assert conn.rolled_back == 1 and conn.committed == 0
    assert not any(sql.startswith('DELETE') for sql, _ in conn.executed)


def test_a_non_product_is_refused():
    battery = (5, 'BAT-1', 'B1', 'Battery', 'battery', 'WO1', 'PROCESSING')
    message, conn = _refused([[battery]])

    assert 'is a battery' in message and 'only a product' in message
    assert conn.rolled_back == 1
    assert not any(sql.startswith('DELETE') for sql, _ in conn.executed)


def test_a_unit_with_no_live_component_is_refused():
    message, conn = _refused([[UNIT], [], []])

    assert 'has no linked components' in message
    assert conn.rolled_back == 1


def test_a_closed_work_order_is_refused():
    closed = (1, 'Z-UNIT', 'M1', 'Unit', 'product', 'WO1', 'COMPLETED')
    message, conn = _refused([[closed], []])

    assert 'work order WO1 is COMPLETED' in message
    assert 'PENDING or PROCESSING' in message
    assert conn.rolled_back == 1


def test_a_unit_without_a_work_order_is_refused():
    orphan = (1, 'Z-UNIT', 'M1', 'Unit', 'product', None, None)
    message, conn = _refused([[orphan], []])

    assert 'has no work order' in message
    assert conn.rolled_back == 1


def test_a_missing_item_is_refused():
    message, conn = _refused([[]])

    assert 'item 1 does not exist' in message
    assert conn.rolled_back == 1


def test_an_operator_is_required_before_connecting():
    try:
        database.delete_linked_unit(1, '   ')
    except ValueError as exc:
        assert 'operator is required' in str(exc)
    else:
        raise AssertionError('an empty operator must be refused')


def test_the_preview_touches_nothing_and_counts_what_goes_with_the_unit():
    conn = _FakeConn(PLAN_RESULTS)
    database.get_connection = lambda: conn
    try:
        plan = database.preview_delete_linked_unit(1)
    finally:
        del database.get_connection

    assert plan['item']['serial'] == 'Z-UNIT'
    assert [component['serial'] for component in plan['components']] == ['PART-A', 'BAT-B']
    assert plan['history_rows'] == 1
    assert plan['tests'] == {'FT': 2, 'HP': 1, 'BI': 0, 'BS': 0, 'PC': 0, 'WD': 0}
    assert conn.committed == 0
    assert not any(sql.startswith('DELETE') for sql, _ in conn.executed)


if __name__ == '__main__':
    test_a_unit_is_deleted_with_its_tests_and_links_in_one_commit()
    test_components_are_never_deleted_or_stamped()
    test_a_unit_fitted_in_another_unit_is_refused()
    test_a_non_product_is_refused()
    test_a_unit_with_no_live_component_is_refused()
    test_a_closed_work_order_is_refused()
    test_a_unit_without_a_work_order_is_refused()
    test_a_missing_item_is_refused()
    test_an_operator_is_required_before_connecting()
    test_the_preview_touches_nothing_and_counts_what_goes_with_the_unit()
    print('ALL TESTS PASSED')
