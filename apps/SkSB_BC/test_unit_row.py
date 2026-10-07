"""Tests for which product_unit row an assembly is written to.

A battery's unit row is created by BS, so BC reuses it; a product without a
battery has no row yet, so BC creates one. The cursor is faked: what matters is
which statement is issued, and no database is touched.
    python test_unit_row.py
"""
import database
from serials import KIND_BATTERY, KIND_PART, KIND_PRODUCT


class FakeCursor:
    """Records the statements it is given and answers the battery lookup."""

    def __init__(self, battery_row):
        self.battery_row = battery_row      # what the lookup returns, or None
        self.executed = []
        self._result = None

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if sql.startswith('SELECT id FROM product_unit'):
            self._result = self.battery_row
        elif 'RETURNING id' in sql:
            self._result = (99,)            # the id the database would hand back

    def fetchone(self):
        return self._result

    def inserted(self, prefix):
        return any(sql.startswith(prefix) for sql, _ in self.executed)


def test_a_battery_is_written_to_the_row_bs_created_for_it():
    cur = FakeCursor((2,))
    assert database._unit_id_for(cur, 'WO_BAT04', '17000026090001') == 2
    assert not cur.inserted('INSERT INTO product_unit')
    assert cur.executed[0][1] == ('17000026090001',)


def test_a_product_without_a_battery_gets_a_new_row():
    cur = FakeCursor((2,))
    assert database._unit_id_for(cur, 'WO_UPS', None) == 99
    assert cur.inserted('INSERT INTO product_unit')


def test_a_battery_with_no_row_is_refused():
    cur = FakeCursor(None)
    try:
        database._unit_id_for(cur, 'WO_BAT04', '17000099999999')
    except ValueError as problem:
        assert 'run BS first' in str(problem)
    else:
        raise AssertionError('a battery that no unit holds was accepted')
    assert not cur.inserted('INSERT INTO product_unit')


if __name__ == '__main__':
    test_a_battery_is_written_to_the_row_bs_created_for_it()
    test_a_product_without_a_battery_gets_a_new_row()
    test_a_battery_with_no_row_is_refused()
    print('ALL TESTS PASSED')
