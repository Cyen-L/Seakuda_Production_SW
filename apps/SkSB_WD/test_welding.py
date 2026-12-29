"""Regression tests for the Excel -> welding number mapping in welding.py.

test_golden/ holds the processed output of the implementation the module split
started from, so any change to the welding position matching shows up as a
mismatch here. BAT.xls is a BAT360-8 batch (2 packs), BUB.xls a BUB40-30 batch
(8 packs); in both every row sits inside the layout and every pack is complete.

A batch does not have to cover every pack of the layout: one welding pass may
carry a single pack, and the file itself says which slot of the fixture it sat
in. Those cases are built by cutting a sample down, so they are pinned down here
instead of in a golden file - and so are the refusals, since a file with a row
outside the layout, a pack count that does not match, or a pack missing welding
data must leave the database untouched.

After an intentional change to the matching, or to a sample export or product
layout, refresh the goldens and review the diff:

    python test_welding.py --regenerate

Run with:  python test_welding.py
"""

import os
import sys

import pandas as pd

from config import load_config
from products import load_products
from welding import (expected_welding_numbers, process_excel, process_frame,
                     read_export)

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
GOLDEN_DIR = os.path.join(PROJECT_DIR, 'test_golden')

# (golden file, sample export, product, serials per pack, rows, distinct
#  welding numbers, dropped rows)
CASES = (
    ('BAT360-8_BAT.xls.csv', 'BAT.xls', 'BAT360-8', ['TST0001', 'TST0002'], 224, 112, 0),
    ('BUB40-30_BUB.xls.csv', 'BUB.xls', 'BUB40-30',
     ['TST%04d' % (i + 1) for i in range(8)], 128, 16, 0),
)


def _load_layouts():
    """Load the shipped product layouts; the test fails if any layout is rejected."""
    products, errors = load_products(load_config())
    assert not errors, errors
    return products


def _process_cases():
    """Process every case once; returns {sample: (case, DataFrame)}."""
    products = _load_layouts()
    results = {}
    for case in CASES:
        _, sample, pid, serials, _, _, _ = case
        df, _ = process_excel(
            os.path.join(PROJECT_DIR, sample),
            {'serials': serials, 'employee_id': 'TEST'},
            products[pid]['units'],
        )
        results[sample] = (case, df)
    return results


def _sample_rows(sample, location_numbers):
    """The rows of a sample export whose Welding_Location carries those numbers."""
    frame = read_export(os.path.join(PROJECT_DIR, sample))
    number = frame['Welding_Location'].astype(str).str.extract(r'(\d+)')[0].astype(int)
    return frame[number.isin(location_numbers)].reset_index(drop=True)


def test_layouts_are_loaded():
    products = _load_layouts()
    assert sorted(products) == ['BAT360-8', 'BUB40-30'], sorted(products)


def test_row_counts_and_numbering():
    """Every row is matched, and the numbering has the recorded shape."""
    for sample, (case, df) in _process_cases().items():
        _, _, _, serials, rows, distinct, dropped = case
        assert len(df) == rows, f'{sample}: {len(df)} rows, {rows} expected'
        unmatched = int(df['Welding_Number'].isna().sum())
        assert unmatched == dropped, f'{sample}: {unmatched} unmatched rows, {dropped} expected'
        numbering = df['Welding_Number'].nunique()
        assert numbering == distinct, f'{sample}: {numbering} distinct welding numbers, {distinct} expected'
        # every position is reported under the serial number of the pack it is in
        packs = sorted(df['Model_Number'].unique())
        assert packs == sorted(serials), f'{sample}: packs {packs}, serials {sorted(serials)}'


def test_output_matches_recorded_golden():
    """The full processed output matches the recorded file row by row."""
    for sample, (case, df) in _process_cases().items():
        expected = pd.read_csv(os.path.join(GOLDEN_DIR, case[0]))
        actual = df
        assert list(actual.columns) == list(expected.columns), (
            f'{sample}: columns changed\n'
            f'  expected: {list(expected.columns)}\n'
            f'  actual  : {list(actual.columns)}'
        )
        assert len(actual) == len(expected), f'{sample}: {len(actual)} rows, {len(expected)} expected'
        pd.testing.assert_frame_equal(actual.reset_index(drop=True), expected,
                                      check_dtype=False)


def test_a_single_pack_in_the_first_slot():
    """One serial number where the layout has two, welded in the first slot."""
    units = _load_layouts()['BAT360-8']['units']
    frame = _sample_rows('BAT.xls', range(1, 29))

    df, assignment = process_frame(frame, units, ['TST0001'])

    assert assignment == {1: 'TST0001'}, assignment
    assert len(df) == 112, len(df)
    assert sorted(df['Model_Number'].unique()) == ['TST0001']
    assert set(df['Welding_Number']) == expected_welding_numbers(units[0])


def test_a_single_pack_in_the_second_slot():
    """Which slot the pack sat in comes from the file, not from the typed order."""
    units = _load_layouts()['BAT360-8']['units']
    frame = _sample_rows('BAT.xls', range(29, 57))

    df, assignment = process_frame(frame, units, ['TST0001'])

    assert assignment == {2: 'TST0001'}, assignment
    assert len(df) == 112, len(df)
    assert sorted(df['Model_Number'].unique()) == ['TST0001']
    assert set(df['Welding_Number']) == expected_welding_numbers(units[1])


def test_a_single_pack_of_the_eight_pack_product():
    """BUB40-30 spreads its packs over interleaved positions; one of them is enough."""
    units = _load_layouts()['BUB40-30']['units']
    # pack 5 is welded at the locations 5, 12, 21 and 28
    frame = _sample_rows('BUB.xls', [5, 12, 21, 28])

    df, assignment = process_frame(frame, units, ['TST0005'])

    assert assignment == {5: 'TST0005'}, assignment
    assert len(df) == 16, len(df)
    assert sorted(df['Model_Number'].unique()) == ['TST0005']
    assert set(df['Welding_Number']) == expected_welding_numbers(units[4])


def test_a_row_outside_every_position_is_refused():
    """A row that belongs to no welding position means the file is not trustworthy."""
    units = _load_layouts()['BAT360-8']['units']
    frame = _sample_rows('BAT.xls', range(1, 29)).copy()
    frame.loc[frame.index[:3], 'Z_Coordinate'] = 9999.0

    try:
        process_frame(frame, units, ['TST0001'])
    except ValueError as e:
        assert 'do not fall inside any welding position' in str(e), str(e)
        assert '3 row(s)' in str(e), str(e)
    else:
        raise AssertionError('a file with rows outside the layout was accepted')


def test_a_result_that_is_not_ok_or_ng_is_refused():
    """The schema allows exactly two verdicts, so a third one means the machine changed."""
    units = _load_layouts()['BAT360-8']['units']
    frame = _sample_rows('BAT.xls', range(1, 29))
    frame.loc[frame.index[0], 'Result'] = 'PASS'

    try:
        process_frame(frame, units, ['TST0001'])
    except ValueError as e:
        assert "not OK or NG" in str(e), str(e)
        assert "'PASS'" in str(e), str(e)
    else:
        raise AssertionError('a welding result of PASS was accepted')


def test_case_and_stray_spaces_in_a_result_are_forgiven():
    """Tolerated on the way in, stored as one of the two verdicts the schema allows."""
    units = _load_layouts()['BAT360-8']['units']
    frame = _sample_rows('BAT.xls', range(1, 29))
    frame.loc[frame.index[0], 'Result'] = ' ok '
    frame.loc[frame.index[1], 'Result'] = 'ng'

    df, _ = process_frame(frame, units, ['TST0001'])

    assert sorted(set(df['Result'])) == ['NG', 'OK'], sorted(set(df['Result']))


def test_a_row_missing_a_coordinate_is_refused():
    """The column is NOT NULL now, and a blank must not reach the database."""
    units = _load_layouts()['BAT360-8']['units']
    frame = _sample_rows('BAT.xls', range(1, 29))
    frame.loc[frame.index[0], 'Z_Coordinate'] = float('nan')
    frame.loc[frame.index[1], 'R_Coordinate'] = None

    try:
        process_frame(frame, units, ['TST0001'])
    except ValueError as e:
        assert 'missing something the database insists on' in str(e), str(e)
        assert 'Z_Coordinate in 1 row(s)' in str(e), str(e)
        assert 'R_Coordinate in 1 row(s)' in str(e), str(e)
    else:
        raise AssertionError('a row without coordinates was accepted')


def test_a_pack_that_is_missing_welding_data_is_refused():
    """Completeness is the point of the upload, so a short pack refuses the file."""
    units = _load_layouts()['BAT360-8']['units']
    frame = _sample_rows('BAT.xls', range(1, 29)).reset_index(drop=True).head(111)

    try:
        process_frame(frame, units, ['TST0001'])
    except ValueError as e:
        assert 'no complete battery pack' in str(e), str(e)
        assert 'TST0001: missing' in str(e), str(e)
    else:
        raise AssertionError('an incomplete pack was accepted')


def test_a_pack_with_a_position_welded_twice_is_refused():
    """A duplicate is not a missing pack, but the numbering still gives it away."""
    units = _load_layouts()['BAT360-8']['units']
    frame = _sample_rows('BAT.xls', range(1, 29)).reset_index(drop=True)
    doubled = pd.concat([frame, frame.iloc[[0]]], ignore_index=True)

    try:
        process_frame(doubled, units, ['TST0001'])
    except ValueError as e:
        assert 'unexpected 01L3' in str(e), str(e)
    else:
        raise AssertionError('a position welded three times was accepted')


def test_one_complete_and_one_short_pack_is_refused():
    """The batch is only good if every declared pack is good."""
    units = _load_layouts()['BAT360-8']['units']
    good = _sample_rows('BAT.xls', range(1, 29)).reset_index(drop=True)
    short = _sample_rows('BAT.xls', range(29, 57)).reset_index(drop=True).head(100)
    frame = pd.concat([good, short], ignore_index=True)

    try:
        process_frame(frame, units, ['TST0001', 'TST0002'])
    except ValueError as e:
        assert 'TST0002: missing' in str(e), str(e)
        assert 'TST0001' not in str(e), str(e)
    else:
        raise AssertionError('a batch with one short pack was accepted')


def test_a_file_with_more_packs_than_serial_numbers_is_refused():
    """One serial number but two packs welded: never drop a pack in silence."""
    units = _load_layouts()['BAT360-8']['units']
    frame = read_export(os.path.join(PROJECT_DIR, 'BAT.xls'))

    try:
        process_frame(frame, units, ['TST0001'])
    except ValueError as e:
        assert 'data for 2 battery packs' in str(e), str(e)
    else:
        raise AssertionError('a two-pack file was accepted for a single serial number')


def test_a_file_with_fewer_packs_than_serial_numbers_is_refused():
    """Two serial numbers but one pack welded: never write half the batch."""
    units = _load_layouts()['BAT360-8']['units']
    frame = _sample_rows('BAT.xls', range(1, 29))

    try:
        process_frame(frame, units, ['TST0001', 'TST0002'])
    except ValueError as e:
        assert 'holds data for 1 battery pack' in str(e), str(e)
    else:
        raise AssertionError('a one-pack file was accepted for two serial numbers')


def regenerate_golden():
    """Rewrite test_golden/ with what the current implementation produces."""
    for sample, (case, df) in _process_cases().items():
        path = os.path.join(GOLDEN_DIR, case[0])
        df.to_csv(path, index=False)
        print(f'rewrote {os.path.relpath(path, PROJECT_DIR)}')


if __name__ == '__main__':
    if '--regenerate' in sys.argv:
        regenerate_golden()
        print('GOLDEN FILES REGENERATED - review the diff before committing')
    else:
        test_layouts_are_loaded()
        test_row_counts_and_numbering()
        test_output_matches_recorded_golden()
        test_a_single_pack_in_the_first_slot()
        test_a_single_pack_in_the_second_slot()
        test_a_single_pack_of_the_eight_pack_product()
        test_a_row_outside_every_position_is_refused()
        test_a_result_that_is_not_ok_or_ng_is_refused()
        test_case_and_stray_spaces_in_a_result_are_forgiven()
        test_a_row_missing_a_coordinate_is_refused()
        test_a_pack_that_is_missing_welding_data_is_refused()
        test_a_pack_with_a_position_welded_twice_is_refused()
        test_one_complete_and_one_short_pack_is_refused()
        test_a_file_with_more_packs_than_serial_numbers_is_refused()
        test_a_file_with_fewer_packs_than_serial_numbers_is_refused()
        print('ALL TESTS PASSED')
