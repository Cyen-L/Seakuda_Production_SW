"""Tests for the row-editing rules in tab_data.py.

They cover what the grid shows and what a save sends back, for the column kinds
this database uses: a composite primary key, PostgreSQL arrays and a bytea
payload. They run without Qt and without a database.

Run with:  python test_tab_data.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tab_data import (DataTab, filter_label, format_cell, page_label, parse_array,
                      row_matches, statement_values, values_text)


def column(name, kind='scalar', nullable=False, has_default=False, identity=False):
    """Return a column entry shaped like database.get_column_info builds it."""
    return {'name': name, 'kind': kind, 'nullable': nullable,
            'has_default': has_default, 'identity': identity}


def test_format_cell():
    """NULL is blank, arrays are comma-joined, and binary is shown only as its byte size."""
    assert format_cell(None, 'scalar') == ''
    assert format_cell('abc', 'scalar') == 'abc'
    assert format_cell(7, 'scalar') == '7'
    assert format_cell([1.5, 2.5], 'array') == '1.5, 2.5'
    assert format_cell(None, 'array') == ''
    # A payload is shown as its size: the bytes themselves must never reach a text cell.
    assert format_cell(b'\xff\xd8jpeg', 'binary') == '<binary 6 bytes>'
    assert format_cell(None, 'binary') == ''


def test_parse_array():
    """Comma-separated text becomes a list of floats; blank text is a NULL array."""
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
    """A blank field in a nullable column is sent as NULL, not skipped."""
    columns = [column('note', nullable=True)]
    assert statement_values(columns, ['']) == (['note'], [None])
    assert statement_values(columns, ['hello']) == (['note'], ['hello'])


def test_a_generated_column_is_left_out_when_the_field_is_empty():
    """An identity column left blank is omitted so the database generates it; a typed
    value is still sent because these keys are BY DEFAULT identity."""
    columns = [column('id', nullable=False, identity=True), column('name', nullable=True)]
    assert statement_values(columns, ['', 'Local']) == (['name'], ['Local'])
    # A value the operator typed anyway is sent: these keys are BY DEFAULT identity,
    # so the database accepts an explicit value.
    assert statement_values(columns, ['7', 'Local']) == (['id', 'name'], ['7', 'Local'])


def test_the_default_is_used_only_where_null_is_not_allowed():
    """A blank NOT NULL column with a default is omitted (database fills it); without a
    default it is an error."""
    columns = [column('pass', nullable=False, has_default=True), column('serial', nullable=False)]
    assert statement_values(columns, ['', 'S1']) == (['serial'], ['S1'])
    try:
        statement_values(columns, ['', ''])
        assert False, 'a NOT NULL column without a default must be reported'
    except ValueError as exc:
        assert "'serial'" in str(exc), str(exc)


def test_a_nullable_column_that_has_a_default_still_reads_a_blank_field_as_null():
    """A nullable column with a default still stores NULL for a blank field."""
    # produced_time accepts NULL and defaults to CURRENT_TIMESTAMP. An empty field
    # means an empty field, so the default is not substituted for it.
    columns = [column('produced_time', nullable=True, has_default=True)]
    assert statement_values(columns, ['']) == (['produced_time'], [None])


def test_arrays_are_sent_as_numbers_and_binary_is_never_sent():
    """Array text is parsed to numbers and binary columns are omitted from every save."""
    columns = [column('voltage', kind='array', nullable=True),
               column('image_bytes', kind='binary', nullable=True),
               column('result', nullable=True)]
    assert statement_values(columns, ['1.1, 2.2', '<binary 6 bytes>', 'OK']) == (
        ['voltage', 'result'], [[1.1, 2.2], 'OK'])
    # The read-only payload cell holds replacement text; it must change nothing.
    assert statement_values(columns, ['', '<binary 6 bytes>', 'OK']) == (
        ['voltage', 'result'], [None, 'OK'])


def test_describe_key_names_every_primary_key_column():
    """A composite key is rendered as col=value pairs for messages and the log."""
    key = [('wd_result_id', 49), ('wd_num', '01L1')]
    assert DataTab.describe_key(key) == 'wd_result_id=49, wd_num=01L1'


def test_page_label_says_which_rows_are_shown():
    """The label states the visible range and the table total."""
    # A page of 1000 out of 9130 has to say so: the grid used to show the first 1000
    # silently, which reads as "this is the whole table".
    assert page_label(0, 1000, 9130) == 'Showing 1-1000 of 9130'
    assert page_label(9000, 130, 9130) == 'Showing 9001-9130 of 9130'
    assert page_label(0, 171, 171) == 'Showing 1-171 of 171'
    assert page_label(0, 0, 0) == 'No rows'


def test_the_filter_matches_any_cell_ignoring_case():
    """row_matches keeps a row when any cell contains the needle, case-insensitively."""
    assert row_matches(['902051', 'PASS'], 'pass')
    assert row_matches(['902051', 'PASS'], '205')
    assert not row_matches(['902051', 'PASS'], 'fail')
    assert row_matches(['anything'], '')


def test_the_filtered_label_says_how_many_rows_on_the_page_matched():
    """While filtering, the label counts the matches on the current page."""
    assert filter_label(3, 1000, 0, 9130) == (
        'Matched 3 of 1000 on this page, Showing 1-1000 of 9130')
    assert filter_label(0, 1000, 0, 9130) == (
        'Matched 0 of 1000 on this page, Showing 1-1000 of 9130')
    assert filter_label(0, 0, 0, 0) == 'No rows'


def test_a_numeric_column_refuses_text():
    """A numeric column accepts digits and blank (NULL), but reports non-numeric text."""
    columns = [{'name': 'voltage_mean', 'kind': 'scalar', 'data_type': 'numeric',
                'nullable': True, 'has_default': False, 'identity': False}]
    assert statement_values(columns, ['3.29']) == (['voltage_mean'], ['3.29'])
    assert statement_values(columns, ['']) == (['voltage_mean'], [None])
    try:
        statement_values(columns, ['12 V'])
        assert False, 'text in a numeric column must be reported'
    except ValueError as exc:
        assert 'number' in str(exc), exc


def test_the_row_text_in_the_log_is_one_line_and_bounded():
    """values_text flattens newlines and truncates a long row so a log line stays readable."""
    text = values_text(['id', 'note'], [7, 'two\nlines'])
    assert text == 'id=7, note=two lines'
    long_text = values_text(['id', 'note'], [7, 'x' * 3000])
    assert long_text.endswith('...') and len(long_text) < 1600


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
    test_the_filter_matches_any_cell_ignoring_case()
    test_the_filtered_label_says_how_many_rows_on_the_page_matched()
    test_a_numeric_column_refuses_text()
    test_the_row_text_in_the_log_is_one_line_and_bounded()
    print('ALL TESTS PASSED')
