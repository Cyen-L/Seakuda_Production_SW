"""Tests for the guided insert forms in wizards.py.

The work order form is the one that hides columns: the line opens an order because it is
about to run it, so the status goes in as PROCESSING and the created_time is the database's
own now(). Neither is the operator's to type. The employee form is a set of ticks, and what
those ticks turn into is what the station's own access check reads back. These run without
Qt widgets and without a database.

Run with:  python test_wizards.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from wizards import (EMPLOYEE_STATIONS, WORK_ORDER_FIXED, WORK_ORDER_HIDDEN,
                     editable_columns, employee_row, statement_with_fixed)


def column(name, nullable=True, has_default=False, identity=False):
    """Return a column entry shaped like database.get_column_info builds it."""
    return {'name': name, 'kind': 'scalar', 'nullable': nullable,
            'has_default': has_default, 'identity': identity}


def work_order_columns():
    """work_order as it is introspected: id / product / status / created_time."""
    return [column('id', nullable=False),
            column('product_model_id'),
            column('status'),
            column('created_time', nullable=False, has_default=True)]


def work_order_form():
    """The columns the work order wizard shows, as editable_columns computes them."""
    return editable_columns(work_order_columns(), WORK_ORDER_FIXED, WORK_ORDER_HIDDEN)


def test_the_work_order_form_asks_only_for_what_the_operator_knows():
    """status (fixed to PROCESSING) and created_time (hidden) are not on the form."""
    # status is filled in as PROCESSING, created_time is the database's now().
    assert [col['name'] for col in work_order_form()] == ['id', 'product_model_id']


def test_a_new_work_order_is_written_as_processing_with_no_timestamp():
    """The insert carries status=PROCESSING and leaves created_time to the database."""
    # created_time is not in the statement at all, so the column default stamps the moment
    # the row is written rather than whatever clock the workstation happens to have.
    assert statement_with_fixed(work_order_form(), ['260010', '905021'], WORK_ORDER_FIXED) == (
        ['id', 'product_model_id', 'status'], ['260010', '905021', 'PROCESSING'])


def test_nothing_fixed_or_hidden_leaves_the_form_untouched():
    """With no fixed/hidden columns the form shows every column and appends nothing."""
    columns = [column('id', nullable=False), column('name')]
    assert editable_columns(columns, {}) == columns
    assert editable_columns(columns, {}, ()) == columns
    assert statement_with_fixed(columns, ['E9', 'Carol'], {}) == (
        ['id', 'name'], ['E9', 'Carol'])


def test_the_employee_form_writes_the_identity_then_every_station_tick():
    """The identity columns come first, then all six access flags in EMPLOYEE_STATIONS order."""
    # The three identity columns come first, the six access flags in the order the form
    # lists them, so a tick beside "Welding" is wd_access and nothing else.
    col_names, values = employee_row('E1042', '  Alice Lim ', True,
                                     {'wd_access': True, 'hp_access': True})
    assert col_names == ['id', 'name', 'active',
                         'bs_access', 'pc_access', 'wd_access',
                         'bc_access', 'ft_access', 'hp_access']
    assert values == ['E1042', 'Alice Lim', True,
                      False, False, True, False, False, True]


def test_an_unticked_station_is_written_as_false_not_left_out():
    """All six flags are always written; a station absent from the map is FALSE."""
    # Every flag is in the statement: a station nobody ticked is FALSE, so the row never
    # depends on a NULL meaning "not granted" to some station and "no opinion" to another.
    _, values = employee_row('E1', None, False, {})
    assert values[0] == 'E1'
    assert values[1] is None
    assert values[2] is False
    assert values[3:] == [False] * len(EMPLOYEE_STATIONS)


def test_an_employee_without_an_id_is_refused():
    """An empty or blank employee ID raises ValueError instead of writing a row."""
    # employee.id is the primary key and NOT NULL: there is no row to write without it.
    for blank in ('', '   ', None):
        try:
            employee_row(blank, 'Alice', True, {})
        except ValueError as e:
            assert 'ID' in str(e)
        else:
            raise AssertionError(f'{blank!r} was accepted without an employee id')


def test_an_empty_name_is_stored_as_null():
    """A whitespace-only name is written as NULL rather than a blank string."""
    _, values = employee_row('E2', '   ', True, {})
    assert values[1] is None


if __name__ == '__main__':
    test_the_work_order_form_asks_only_for_what_the_operator_knows()
    test_a_new_work_order_is_written_as_processing_with_no_timestamp()
    test_nothing_fixed_or_hidden_leaves_the_form_untouched()
    test_the_employee_form_writes_the_identity_then_every_station_tick()
    test_an_unticked_station_is_written_as_false_not_left_out()
    test_an_employee_without_an_id_is_refused()
    test_an_empty_name_is_stored_as_null()
    print('ALL TESTS PASSED')
