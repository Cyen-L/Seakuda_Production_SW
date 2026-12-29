"""Tests for the Work Order tab's grid, without Qt and without a database.

What they pin down is what one cell means: a station with no run leaves the cell empty
rather than claiming a pass, the latest run is what a retested unit shows, and each
station prints its own measurement in the unit the line reads in. The row template is
database.WORK_ORDER_SERIAL_KEYS, so a column the query stops returning fails here too.

Run with:  python test_tab_work_order.py
"""

import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database import WORK_ORDER_SERIAL_KEYS
from tab_work_order import (STATIONS, cell, column_plan, milliohm, station_cell,
                            verdict)

WHEN = datetime(2026, 11, 30, 10, 22)


def row(**values):
    """One query row: every key present, unanswered stations empty."""
    blank = dict.fromkeys(WORK_ORDER_SERIAL_KEYS)
    blank.update(values)
    return blank


def battery(**values):
    """A query row of kind 'battery' with the given station fields filled in."""
    values.setdefault('kind', 'battery')
    return row(**values)


def unit(**values):
    """A query row of kind 'product' (an assembled unit)."""
    values.setdefault('kind', 'product')
    return row(**values)


def component(**values):
    """A query row of kind 'part' (a raw part fitted inside a unit)."""
    values.setdefault('kind', 'part')
    return row(**values)


def test_a_station_without_a_run_leaves_the_cell_empty():
    """An unanswered station renders an empty cell: no time means no run."""
    # No time is no run: writing a verdict here would invent a test that never happened.
    for key, _label in STATIONS:
        assert station_cell(row(), key) == '', key
    assert cell('PASS', None) == ''
    assert verdict(None) == ''


def test_the_verdict_and_the_time_come_first():
    """Without details, cell() is just '<VERDICT> <MM-DD HH:MM>'."""
    text = cell('PASS', WHEN)
    assert text == 'PASS 11-30 10:22'


def test_one_run_is_not_worth_a_count():
    """The run count appears only when a unit was tested more than once."""
    assert cell('PASS', WHEN, '41 steps, 0 failed', runs=1) == (
        'PASS 11-30 10:22  41 steps, 0 failed')
    # A unit tested again shows how many attempts the verdict took.
    assert cell('PASS', WHEN, '41 steps, 0 failed', runs=4) == (
        'PASS 11-30 10:22  41 steps, 0 failed, 4 runs')


def test_battery_sorting_reads_volts_and_milliohms():
    """BS shows voltage mean in volts and resistance converted to milliohms."""
    # BS stores ohms; 0.0071 ohm is 7.1 mOhm on the cell.
    text = station_cell(battery(bs_time=WHEN, bs_voltage=3.296, bs_resistance=0.0071,
                                bs_runs=1), 'bs')
    assert text == 'OK 11-30 10:22  3.2960 V / 7.1 mOhm'
    assert milliohm(None) == ''


def test_a_row_without_cell_data_still_shows_that_bs_ran():
    """A BS row with no cell arrays still renders OK plus the time (no measurement)."""
    # 20 historical bs_result rows carry no per-cell values; the row is still evidence.
    assert station_cell(battery(bs_time=WHEN, bs_runs=1), 'bs') == 'OK 11-30 10:22'


def test_a_forced_polarity_check_says_forced():
    """pc_forced=True renders FORCED instead of PASS so an override is visible."""
    assert station_cell(battery(pc_time=WHEN, pc_forced=False), 'pc') == 'PASS 11-30 10:22'
    assert station_cell(battery(pc_time=WHEN, pc_forced=True), 'pc') == 'FORCED 11-30 10:22'


def test_welding_shows_the_pass_and_how_many_welds():
    """WD shows its verdict and the number of welds written for the run."""
    assert station_cell(battery(wd_time=WHEN, wd_pass=True, wd_welds=16), 'wd') == (
        'PASS 11-30 10:22  16 welds')
    assert station_cell(battery(wd_time=WHEN, wd_pass=False, wd_welds=16), 'wd') == (
        'FAIL 11-30 10:22  16 welds')


def test_barcode_linking_names_what_was_linked():
    """BC reads differently per kind: a component names its parent, a unit its part count,
    and a battery has nothing to show."""
    # A component: linked into its unit, at the moment BC fitted it.
    assert station_cell(component(parent_serial='902051021122610000101',
                                  installed_at=WHEN), 'bc') == (
        'LINKED 11-30 10:22  into 902051021122610000101')
    # A unit: linked to the work order, with what went inside it.
    assert station_cell(unit(parent_serial=None, registered_at=WHEN, parts_inside=2),
                        'bc') == 'LINKED 11-30 10:22  2 parts'
    assert station_cell(unit(registered_at=WHEN, parts_inside=1), 'bc') == (
        'LINKED 11-30 10:22  1 part')
    # A battery was registered by BS, so BC has nothing to say about it.
    assert station_cell(battery(registered_at=WHEN), 'bc') == ''


def test_functional_and_pcba_runs_are_not_the_same_column():
    """FT and PCBA columns read their own ft_result.test_type, never each other's run."""
    # Same item, one Functional pass and one PCBA fail: each column reads its own run.
    data = unit(ft_time=WHEN, ft_pass=True, ft_steps=43, ft_failed=0,
                pcba_time=WHEN, pcba_pass=False, pcba_steps=244, pcba_failed=1)
    assert station_cell(data, 'ft') == 'PASS 11-30 10:22  43 steps, 0 failed'
    assert station_cell(data, 'pcba') == 'FAIL 11-30 10:22  244 steps, 1 failed'


def test_a_run_without_steps_still_reports_its_verdict():
    """A run with no step count still shows its verdict and time."""
    assert station_cell(unit(ft_time=WHEN, ft_pass=False), 'ft') == 'FAIL 11-30 10:22'


def test_columns_follow_the_ticks_in_station_order():
    """column_plan keeps the fixed STATIONS order regardless of the tick order."""
    # Ticked in a different order than they are listed, the columns still line up.
    assert [key for key, _ in column_plan(['pcba', 'bs', 'ft'])] == ['bs', 'ft', 'pcba']
    assert column_plan([]) == []
    assert [key for key, _ in column_plan([key for key, _ in STATIONS])] == [
        'bs', 'pc', 'wd', 'bc', 'ft', 'pcba']


def test_every_station_has_a_reading_when_its_row_has_data():
    """Every entry in STATIONS has a station_cell branch; none falls through to ''."""
    # No station may be in the tick list yet render nothing for a row that carries it.
    data = row(kind='product', bs_time=WHEN, pc_time=WHEN, wd_time=WHEN,
               registered_at=WHEN, ft_time=WHEN, pcba_time=WHEN)
    for key, label in STATIONS:
        assert station_cell(data, key) != '', label


if __name__ == '__main__':
    test_a_station_without_a_run_leaves_the_cell_empty()
    test_the_verdict_and_the_time_come_first()
    test_one_run_is_not_worth_a_count()
    test_battery_sorting_reads_volts_and_milliohms()
    test_a_row_without_cell_data_still_shows_that_bs_ran()
    test_a_forced_polarity_check_says_forced()
    test_welding_shows_the_pass_and_how_many_welds()
    test_barcode_linking_names_what_was_linked()
    test_functional_and_pcba_runs_are_not_the_same_column()
    test_a_run_without_steps_still_reports_its_verdict()
    test_columns_follow_the_ticks_in_station_order()
    test_every_station_has_a_reading_when_its_row_has_data()
    print('ALL TESTS PASSED')
