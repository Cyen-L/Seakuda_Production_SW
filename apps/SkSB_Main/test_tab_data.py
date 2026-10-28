"""Tests for the row-editing rules in tab_data.py.

They cover what the grid shows and what a save sends back, for the column kinds
this database uses: a composite primary key, PostgreSQL arrays and a bytea
payload. They run without Qt and without a database.

Run with:  python test_tab_data.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tab_data import (DataTab, format_cell, page_label, parse_array,
                      statement_values)


def column(name, kind='scalar', nullable=False, has_default=False, identity=False):
    """Return a column entry shaped like database.get_column_info builds it."""
    return {'name': name, 'kind': kind, 'nullable': nullable,
            'has_default': has_default, 'identity': identity}


def test_format_cell():
    assert format_cell(None, 'scalar') == ''
    assert format_cell('abc', 'scalar') == 'abc'
    assert format_cell(7, 'scalar') == '7'
    assert format_cell([1.5, 2.5], 'array') == '1.5, 2.5'
    assert format_cell(None, 'array') == ''
    # A payload is shown as its size: the bytes themselves must never reach a text cell.
    assert format_cell(b'\xff\xd8jpeg', 'binary') == '<binary 6 bytes>'
    assert format_cell(None, 'binary') == ''


def test_parse_array():
    assert parse_array('1.2, 3.4') == [1.2, 3.4]
    assert parse_array('1.2') == [1.2]
    assert parse_array('') is None
    assert parse_array('   ') is None
    assert parse_array('1.2,,3.4') == [1.2, 3.4]
    try:
        parse_array('12 V')
        assert False, 'a non-numeric element must be reported'
    except ValueError as exc:
        assert 'numbers' in str(exc)


def test_an_empty_field_means_null_when_the_column_allows_null():
    columns = [column('note', nullable=True)]
    assert statement_values(columns, ['']) == (['note'], [None])
    assert statement_values(columns, ['hello']) == (['note'], ['hello'])


def test_a_generated_column_is_left_out_when_the_field_is_empty():
    columns = [column('id', nullable=False, identity=True), column('name', nullable=True)]
    assert statement_values(columns, ['', 'Local']) == (['name'], ['Local'])
    # A value the operator typed anyway is sent: these keys are BY DEFAULT identity,
    # so the database accepts an explicit value.
    assert statement_values(columns, ['7', 'Local']) == (['id', 'name'], ['7', 'Local'])


def test_the_default_is_used_only_where_null_is_not_allowed():
    columns = [column('pass', nullable=False, has_default=True), column('serial', nullable=False)]
    assert statement_values(columns, ['', 'S1']) == (['serial'], ['S1'])
    try:
        statement_values(columns, ['', ''])
        assert False, 'a NOT NULL column without a default must be reported'
    except ValueError as exc:
        assert "'serial'" in str(exc), str(exc)


def test_a_nullable_column_that_has_a_default_still_reads_a_blank_field_as_null():
    # produced_time accepts NULL and defaults to CURRENT_TIMESTAMP. An empty field
    # means an empty field, so the default is not substituted for it.
    columns = [column('produced_time', nullable=True, has_default=True)]
    assert statement_values(columns, ['']) == (['produced_time'], [None])


def test_arrays_are_sent_as_numbers_and_binary_is_never_sent():
    columns = [column('voltage', kind='array', nullable=True),
               column('image_bytes', kind='binary', nullable=True),
               column('result', nullable=True)]
    assert statement_values(columns, ['1.1, 2.2', '<binary 6 bytes>', 'OK']) == (
        ['voltage', 'result'], [[1.1, 2.2], 'OK'])
    # The read-only payload cell holds replacement text; it must change nothing.
    assert statement_values(columns, ['', '<binary 6 bytes>', 'OK']) == (
        ['voltage', 'result'], [None, 'OK'])


def test_describe_key_names_every_primary_key_column():
    key = [('wd_result_id', 49), ('wd_num', '01L1')]
    assert DataTab.describe_key(key) == 'wd_result_id=49, wd_num=01L1'


def test_page_label_says_which_rows_are_shown():
    # A page of 1000 out of 9130 has to say so: the grid used to show the first 1000
    # silently, which reads as "this is the whole table".
    assert page_label(0, 1000, 9130) == 'Showing 1-1000 of 9130'
    assert page_label(9000, 130, 9130) == 'Showing 9001-9130 of 9130'
    assert page_label(0, 171, 171) == 'Showing 1-171 of 171'
    assert page_label(0, 0, 0) == 'No rows'


if __name__ == '__main__':
    test_format_cell()
    test_parse_array()
    test_an_empty_field_means_null_when_the_column_allows_null()
    test_a_generated_column_is_left_out_when_the_field_is_empty()
    test_the_default_is_used_only_where_null_is_not_allowed()
    test_a_nullable_column_that_has_a_default_still_reads_a_blank_field_as_null()
    test_arrays_are_sent_as_numbers_and_binary_is_never_sent()
    test_describe_key_names_every_primary_key_column()
    test_page_label_says_which_rows_are_shown()
    print('ALL TESTS PASSED')
