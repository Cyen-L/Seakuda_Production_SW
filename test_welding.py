"""Regression tests for the Excel -> welding number mapping in welding.py.

test_golden/ holds the processed output of the implementation the module split
started from, so any change to the welding position matching shows up as a
mismatch here. BAT.xls is a BAT28 batch (2 units), BUB.xls a BAT04 batch (8 units);
both match every row of their layout, so no row is dropped.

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
from welding import process_excel

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
GOLDEN_DIR = os.path.join(PROJECT_DIR, 'test_golden')

# (golden file, sample export, product, serials per unit, rows, distinct
#  welding numbers, dropped rows)
CASES = (
    ('BAT28_BAT.xls.csv', 'BAT.xls', 'BAT28', ['TST0001', 'TST0002'], 224, 112, 0),
    ('BAT04_BUB.xls.csv', 'BUB.xls', 'BAT04',
     ['TST%04d' % (i + 1) for i in range(8)], 128, 16, 0),
)


def _load_layouts():
    products, errors = load_products(load_config())
    assert not errors, errors
    return products


def _process_cases():
    """Process every case once; returns {sample: (case, DataFrame)}."""
    products = _load_layouts()
    results = {}
    for case in CASES:
        _, sample, pid, serials, _, _, _ = case
        results[sample] = (case, process_excel(
            os.path.join(PROJECT_DIR, sample),
            {'serials': serials, 'employee_id': 'TEST'},
            products[pid]['units'],
        ))
    return results


def test_layouts_are_loaded():
    products = _load_layouts()
    assert sorted(products) == ['BAT04', 'BAT28'], sorted(products)


def test_row_counts_and_numbering():
    """Every row is matched, and the numbering has the recorded shape."""
    for sample, (case, df) in _process_cases().items():
        _, _, _, serials, rows, distinct, dropped = case
        assert len(df) == rows, f'{sample}: {len(df)} rows, {rows} expected'
        unmatched = int(df['Welding_Number'].isna().sum())
        assert unmatched == dropped, f'{sample}: {unmatched} unmatched rows, {dropped} expected'
        numbering = df['Welding_Number'].nunique()
        assert numbering == distinct, f'{sample}: {numbering} distinct welding numbers, {distinct} expected'
        # every position is reported under the serial number entered for its unit
        units = sorted(df['Model_Number'].unique())
        assert units == sorted(serials), f'{sample}: units {units}, serials {sorted(serials)}'


def test_output_matches_recorded_golden():
    """The full processed output matches the recorded file row by row."""
    for sample, (case, df) in _process_cases().items():
        expected = pd.read_csv(os.path.join(GOLDEN_DIR, case[0]))
        actual = df.drop(columns=['Timestamp'])
        assert list(actual.columns) == list(expected.columns), (
            f'{sample}: columns changed\n'
            f'  expected: {list(expected.columns)}\n'
            f'  actual  : {list(actual.columns)}'
        )
        assert len(actual) == len(expected), f'{sample}: {len(actual)} rows, {len(expected)} expected'
        pd.testing.assert_frame_equal(actual.reset_index(drop=True), expected,
                                      check_dtype=False)


def test_serial_count_must_match_the_layout():
    """A batch with too few serial numbers is rejected instead of silently merged."""
    products = _load_layouts()
    try:
        process_excel(os.path.join(PROJECT_DIR, 'BAT.xls'),
                      {'serials': ['TST0001'], 'employee_id': 'TEST'},
                      products['BAT28']['units'])
    except ValueError as e:
        assert 'got 1 serial numbers' in str(e), str(e)
    else:
        raise AssertionError('a serial number count that does not match the layout was accepted')


def regenerate_golden():
    """Rewrite test_golden/ with what the current implementation produces."""
    for sample, (case, df) in _process_cases().items():
        path = os.path.join(GOLDEN_DIR, case[0])
        df.drop(columns=['Timestamp']).to_csv(path, index=False)
        print(f'rewrote {os.path.relpath(path, PROJECT_DIR)}')


if __name__ == '__main__':
    if '--regenerate' in sys.argv:
        regenerate_golden()
        print('GOLDEN FILES REGENERATED - review the diff before committing')
    else:
        test_layouts_are_loaded()
        test_row_counts_and_numbering()
        test_output_matches_recorded_golden()
        test_serial_count_must_match_the_layout()
        print('ALL TESTS PASSED')
