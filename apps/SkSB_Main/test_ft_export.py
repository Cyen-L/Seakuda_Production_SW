"""Exporting station results as one CSV per test, checked without a database.

Asserted here: the file layout (a new dated folder with one subfolder per station, one
`<serial>_<tested at>.csv` per run, the station's own columns), that a re-test lands in
its own file, the per-station row shapes (BS cells, PC check, WD welds, FT steps, HP
steps), that stations can be exported together, and what reaches the stand-in
connection - every filter is optional, so nothing chosen sends no filter.

Run with:  python test_ft_export.py
"""
import csv
import os
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ft_export

PRODUCED = datetime(2026, 12, 7, 9, 39, 57)
RETEST = datetime(2026, 12, 7, 10, 5, 0)
TESTED = datetime(2026, 12, 7, 9, 40, 2)
NOW = datetime(2026, 12, 7, 14, 30, 12)
SERIAL = '905021031112612000101'


def run_row(serial=SERIAL, produced=PRODUCED, step=1, tested=TESTED,
            step_result='PASS', info='ok'):
    """One fetched row, in the order ft_export.SELECT selects."""
    return (serial, produced, step, tested, 'LCD', 'QUERY', 'VOLT?', step_result,
            'Voltage', '4.505972E+01', 'V', '40', '48', 'Cell voltage',
            'Reads pack voltage', info)


STATION_MARKERS = (('BS', 'FROM bs_result'), ('PC', 'FROM pc_result'),
                   ('WD', 'FROM wd_result'), ('FT', 'FROM ft_result'),
                   ('HP', 'FROM hp_result'))


class _FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.current = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.executed.append((' '.join(sql.split()), params))
        if isinstance(self.conn.rows, dict):
            self.current = []
            for station, marker in STATION_MARKERS:
                if marker in sql:
                    self.current = self.conn.rows.get(station, [])
                    break
        else:
            self.current = list(self.conn.rows)

    def fetchall(self):
        return self.current


class _FakeConn:
    def __init__(self, rows=()):
        self.rows = dict(rows) if isinstance(rows, dict) else list(rows)
        self.executed = []

    def cursor(self):
        return _FakeCursor(self)

    def close(self):
        pass


def _export(rows, base_dir, **filters):
    conn = _FakeConn(rows)

    def factory():
        return conn

    ft_export.database.get_connection = factory
    try:
        summary = ft_export.export(base_dir, now=NOW, **filters)
    finally:
        del ft_export.database.get_connection
    return summary, conn


def _read(path):
    with Path(path).open(newline='', encoding='utf-8-sig') as handle:
        return list(csv.reader(handle))


def test_one_folder_named_after_the_moment_of_the_export():
    with tempfile.TemporaryDirectory() as tmp:
        summary, _ = _export([run_row()], tmp)
        expected = Path(tmp) / 'export_2026-12-07_14-30-12'
        assert summary['folder'] == expected
        assert expected.is_dir()


def test_one_file_per_test_named_after_the_unit_and_when_it_ran():
    with tempfile.TemporaryDirectory() as tmp:
        summary, _ = _export([run_row(step=1), run_row(step=2)], tmp)
        names = sorted(p.name for p in (summary['folder'] / 'FT').iterdir())

    assert names == [f'{SERIAL}_2026-12-07_093957.csv']
    assert summary['runs'] == 1 and summary['files'] == 1 and summary['steps'] == 2
    assert summary['per_station'] == {'FT': {'files': 1, 'runs': 1, 'rows': 2}}


def test_a_retest_is_its_own_file():
    rows = [run_row(step=1), run_row(step=2),
            run_row(produced=RETEST, step=1, tested=RETEST, step_result='FAIL')]
    with tempfile.TemporaryDirectory() as tmp:
        summary, _ = _export(rows, tmp)
        station_dir = summary['folder'] / 'FT'
        names = sorted(p.name for p in station_dir.iterdir())
        first = _read(station_dir / f'{SERIAL}_2026-12-07_093957.csv')
        second = _read(station_dir / f'{SERIAL}_2026-12-07_100500.csv')

    assert names == [f'{SERIAL}_2026-12-07_093957.csv',
                     f'{SERIAL}_2026-12-07_100500.csv']
    assert len(first) == 3 and len(second) == 2
    assert [row[0] for row in first[1:]] == ['1', '2']
    assert [row[0] for row in second[1:]] == ['1']
    assert second[1][5] == 'FAIL'
    assert summary['runs'] == 2 and summary['steps'] == 3


def test_the_file_holds_only_the_step_columns():
    with tempfile.TemporaryDirectory() as tmp:
        summary, _ = _export([run_row()], tmp)
        table = _read(summary['folder'] / 'FT' / f'{SERIAL}_2026-12-07_093957.csv')

    assert table[0] == list(ft_export.COLUMNS)
    assert table[0] == ['Step', 'Tested At', 'Device', 'Action', 'Command',
                        'Step Result', 'Measurement Items', 'Measurement Values',
                        'Measurement Units', 'Lower Limits', 'Upper Limits',
                        'Test Item', 'Test Description', 'Info']
    assert table[1] == ['1', '2026-12-07 09:40:02', 'LCD', 'QUERY', 'VOLT?', 'PASS',
                        'Voltage', '4.505972E+01', 'V', '40', '48',
                        'Cell voltage', 'Reads pack voltage', 'ok']


def test_nothing_chosen_sends_no_filter():
    with tempfile.TemporaryDirectory() as tmp:
        _, conn = _export([run_row()], tmp)
    sql, params = conn.executed[0]

    assert params == {'start': None, 'end': None, 'work_order': None,
                      'model': None, 'test_type': None}
    assert 'produced_on >=' in sql and 'i.work_order_id = %(work_order)s' in sql
    assert 'i.model_id = %(model)s' in sql
    assert 'f.test_type = %(test_type)s' in sql


def test_chosen_filters_reach_the_query():
    with tempfile.TemporaryDirectory() as tmp:
        _, conn = _export([run_row()], tmp, start=date(2026, 12, 1),
                          end=date(2026, 12, 7), work_order_id='MRF-26-11-002',
                          model_id='905021', test_type='Functional')
    _, params = conn.executed[0]

    assert params == {'start': date(2026, 12, 1), 'end': date(2026, 12, 7),
                      'work_order': 'MRF-26-11-002', 'model': '905021',
                      'test_type': 'Functional'}


def test_a_serial_with_a_character_windows_refuses_still_gets_a_file():
    with tempfile.TemporaryDirectory() as tmp:
        summary, _ = _export([run_row(serial='AB/CD:12')], tmp)
        names = [p.name for p in (summary['folder'] / 'FT').iterdir()]

    assert names == ['AB_CD_12_2026-12-07_093957.csv']


def test_nothing_matching_writes_no_folder():
    with tempfile.TemporaryDirectory() as tmp:
        try:
            _export([], tmp)
        except ValueError as exc:
            assert 'no result matches' in str(exc), exc
        else:
            raise AssertionError('an empty result must be reported, not written')

        assert list(Path(tmp).iterdir()) == []


def test_a_range_that_ends_before_it_starts_is_refused_before_connecting():
    conn = _FakeConn([run_row()])
    ft_export.database.get_connection = lambda: conn
    try:
        ft_export.export(tempfile.gettempdir(), start=date(2026, 12, 8),
                         end=date(2026, 12, 7), now=NOW)
    except ValueError as exc:
        assert 'before the start date' in str(exc), exc
    else:
        raise AssertionError('a reversed range must be refused')
    finally:
        del ft_export.database.get_connection

    assert conn.executed == []


def test_a_row_that_does_not_fit_the_header_is_refused():
    with tempfile.TemporaryDirectory() as tmp:
        short = run_row()[:-1]
        try:
            _export([short], tmp)
        except ValueError as exc:
            assert 'the file needs' in str(exc), exc
        else:
            raise AssertionError('a row with an unexpected column count must be refused')


def test_bs_exports_one_row_per_cell_with_the_summary_repeated():
    bs_row = (SERIAL, PRODUCED, [3.29, 3.30], [0.015, 0.016],
              3.30, 3.29, 3.295, 0.01, 0.016, 0.015, 0.0155, 0.001)
    with tempfile.TemporaryDirectory() as tmp:
        summary, _ = _export({'BS': [bs_row]}, tmp, stations=('BS',))
        table = _read(summary['folder'] / 'BS' / f'{SERIAL}_2026-12-07_093957.csv')

    assert table[0] == list(ft_export.BS_COLUMNS)
    assert table[1][:3] == ['1', '3.29', '0.015']
    assert table[2][:3] == ['2', '3.3', '0.016']
    assert table[1][3:] == ['3.3', '3.29', '3.295', '0.01',
                            '0.016', '0.015', '0.0155', '0.001']
    assert summary['per_station']['BS'] == {'files': 1, 'runs': 1, 'rows': 2}

    no_cells = (SERIAL, PRODUCED, None, None,
                None, None, None, None, None, None, None, None)
    with tempfile.TemporaryDirectory() as tmp:
        summary, _ = _export({'BS': [no_cells]}, tmp, stations=('BS',))
        table = _read(summary['folder'] / 'BS' / f'{SERIAL}_2026-12-07_093957.csv')
    assert len(table) == 2 and table[1][:3] == ['', '', '']


def test_pc_exports_the_verdict_and_image_size():
    with tempfile.TemporaryDirectory() as tmp:
        summary, _ = _export(
            {'PC': [(SERIAL, PRODUCED, True, 2048), (SERIAL, RETEST, False, 0)]},
            tmp, stations=('PC',))
        folder = summary['folder'] / 'PC'
        first = _read(folder / f'{SERIAL}_2026-12-07_093957.csv')
        second = _read(folder / f'{SERIAL}_2026-12-07_100500.csv')
    assert first == [list(ft_export.PC_COLUMNS), ['FORCED', '2048']], first
    assert second == [list(ft_export.PC_COLUMNS), ['PASS', '0']], second


def test_wd_exports_the_weld_rows():
    wd_row = (SERIAL, PRODUCED, '01', 'A1', 1.0, 2.0, 3.0, 4.0, TESTED,
              'TYPE', 'STD', 'P1', 1.5, 1.4, 5.0, 4.9, 7.0, 0.8, 10.0, 12.0, 'OK')
    with tempfile.TemporaryDirectory() as tmp:
        summary, _ = _export({'WD': [wd_row]}, tmp, stations=('WD',))
        table = _read(summary['folder'] / 'WD' / f'{SERIAL}_2026-12-07_093957.csv')
    assert table[0] == list(ft_export.WD_COLUMNS)
    assert table[1][0] == '01' and table[1][1] == 'A1'
    assert table[1][6] == '2026-12-07 09:40:02'
    assert table[1][-1] == 'OK' and len(table[1]) == len(ft_export.WD_COLUMNS)


def test_hp_exports_the_steps_as_pass_or_fail():
    hp_rows = [(SERIAL, PRODUCED, 1, 'ACW', 1.5, 5.0, 60.0, 0.12, True),
               (SERIAL, PRODUCED, 2, 'GB', 10.0, 100.0, 5.0, 200.0, False)]
    with tempfile.TemporaryDirectory() as tmp:
        summary, _ = _export({'HP': hp_rows}, tmp, stations=('HP',))
        table = _read(summary['folder'] / 'HP' / f'{SERIAL}_2026-12-07_093957.csv')
    assert table[0] == list(ft_export.HP_COLUMNS)
    assert table[1] == ['1', 'ACW', '1.5', '5.0', '60.0', '0.12', 'PASS'], table[1]
    assert table[2][-1] == 'FAIL'


def test_several_stations_go_into_their_own_subfolders():
    rows = {'FT': [run_row()], 'HP': [(SERIAL, PRODUCED, 1, 'ACW', 1, 2, 3, 4, True)]}
    with tempfile.TemporaryDirectory() as tmp:
        summary, _ = _export(rows, tmp, stations=('FT', 'HP'))
        names = sorted(p.name for p in summary['folder'].iterdir())
    assert names == ['FT', 'HP'], names
    assert summary['runs'] == 2
    assert summary['per_station']['FT']['rows'] == 1
    assert summary['per_station']['HP']['rows'] == 1


def test_no_station_or_an_unknown_one_is_refused():
    with tempfile.TemporaryDirectory() as tmp:
        for stations, expected in (((), 'at least one station'),
                                    (('XX',), 'unknown station')):
            try:
                _export([run_row()], tmp, stations=stations)
            except ValueError as exc:
                assert expected in str(exc), exc
            else:
                raise AssertionError(f'stations={stations!r} must be refused')


if __name__ == '__main__':
    test_one_folder_named_after_the_moment_of_the_export()
    test_one_file_per_test_named_after_the_unit_and_when_it_ran()
    test_a_retest_is_its_own_file()
    test_the_file_holds_only_the_step_columns()
    test_nothing_chosen_sends_no_filter()
    test_chosen_filters_reach_the_query()
    test_a_serial_with_a_character_windows_refuses_still_gets_a_file()
    test_nothing_matching_writes_no_folder()
    test_a_range_that_ends_before_it_starts_is_refused_before_connecting()
    test_a_row_that_does_not_fit_the_header_is_refused()
    test_bs_exports_one_row_per_cell_with_the_summary_repeated()
    test_pc_exports_the_verdict_and_image_size()
    test_wd_exports_the_weld_rows()
    test_hp_exports_the_steps_as_pass_or_fail()
    test_several_stations_go_into_their_own_subfolders()
    test_no_station_or_an_unknown_one_is_refused()
    print('ALL TESTS PASSED')
