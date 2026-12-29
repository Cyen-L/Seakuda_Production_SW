"""Export station results as one CSV per test, into a new dated folder.

Every run is its own file under a folder named after its station
(`export_<stamp>/<STATION>/<serial>_<YYYY-MM-DD_HHMMSS>.csv`): a unit tested a second
time after repair is two files, so a run never repeats inside one file. The file name
carries the run's identity; the CSV holds its rows only (the tester's step log for FT
and HP, the weld rows for WD, the cell rows for BS, the single check row for PC).

BS, PC, WD, FT and HP can be exported together; every filter is optional and
independent (production date range, one work order, one model, and for FT one test
type). Nothing chosen means everything in the selected stations.

The FT `response` is not exported. It is the one field nobody reads in a spreadsheet,
and a firmware-programming step fills it with a console log of a few KB.
"""
import csv
import re
from datetime import datetime
from pathlib import Path

import database

STATION_ORDER = ('BS', 'WD', 'PC', 'FT', 'HP')

FT_COLUMNS = ('Step', 'Tested At', 'Device', 'Action', 'Command', 'Step Result',
              'Measurement Items', 'Measurement Values', 'Measurement Units',
              'Lower Limits', 'Upper Limits', 'Test Item', 'Test Description', 'Info')
COLUMNS = FT_COLUMNS                    # kept as the FT header's old name
BS_COLUMNS = ('Cell', 'Voltage', 'Resistance', 'Voltage Max', 'Voltage Min',
              'Voltage Mean', 'Voltage Range', 'Resistance Max', 'Resistance Min',
              'Resistance Mean', 'Resistance Range')
PC_COLUMNS = ('Verdict', 'Image Bytes')
WD_COLUMNS = ('Wd Num', 'Location', 'X', 'Y', 'Z', 'R', 'Welding Time',
              'Data Type', 'Standard Number', 'Power Code', 'Peak Current (kA)',
              'Average Current (kA)', 'Peak Voltage (V)', 'Average Voltage (V)',
              'Power (kW)', 'Resistance (mOhm)', 'Pressure 1 (N)', 'Pressure 2 (N)',
              'Result')
HP_COLUMNS = ('Step', 'Test Kind', 'Set Value', 'High Limit', 'Test Time (s)',
              'Measured Value', 'Pass')
STATION_COLUMNS = {
    'BS': BS_COLUMNS,
    'PC': PC_COLUMNS,
    'WD': WD_COLUMNS,
    'FT': FT_COLUMNS,
    'HP': HP_COLUMNS,
}

# The folder is named for when the export was made, not for what it holds: two exports of
# the same day are two folders, and neither overwrites the other.
FOLDER_PREFIX = 'export_'
FOLDER_STAMP = '%Y-%m-%d_%H-%M-%S'
FILE_STAMP = '%Y-%m-%d_%H%M%S'

FILTERS = """
    WHERE TRUE
      AND (%(start)s::date IS NULL OR {produced_on} >= %(start)s)
      AND (%(end)s::date IS NULL OR {produced_on} <= %(end)s)
      AND (%(work_order)s::text IS NULL OR i.work_order_id = %(work_order)s)
      AND (%(model)s::text IS NULL OR i.model_id = %(model)s)
"""

SELECT_FT = """
    SELECT i.serial, f.produced_time, d.step, d.tested_at, d.device, d.action,
           d.command, d.result, d.measurement_items, d.measurement_values,
           d.measurement_units, d.lower_limits, d.upper_limits, d.test_item,
           d.test_description, d.info
    FROM ft_result f
    JOIN item i ON i.id = f.item_id
    JOIN ft_detail d ON d.ft_result_id = f.id
""" + FILTERS.format(produced_on='f.produced_on') + """
      AND (%(test_type)s::text IS NULL OR f.test_type = %(test_type)s)
    ORDER BY i.serial, f.produced_time, d.step
"""

SELECT_BS = """
    SELECT b.battery_id, b.produced_time, b.voltage, b.resistance,
           b.voltage_max, b.voltage_min, b.voltage_mean, b.voltage_range,
           b.resistance_max, b.resistance_min, b.resistance_mean, b.resistance_range
    FROM bs_result b
    LEFT JOIN item i ON i.serial = b.battery_id
""" + FILTERS.format(produced_on='b.produced_on') + """
    ORDER BY b.battery_id, b.produced_time
"""

SELECT_PC = """
    SELECT p.battery_id, p.produced_time, p.force_pass,
           COALESCE(length(pc.image_bytes), 0)
    FROM pc_result p
    LEFT JOIN item i ON i.serial = p.battery_id
    LEFT JOIN pc_image pc ON pc.pc_result_id = p.id
""" + FILTERS.format(produced_on='p.produced_on') + """
    ORDER BY p.battery_id, p.produced_time
"""

SELECT_WD = """
    SELECT w.battery_id, w.produced_time,
           d.wd_num, d.welding_location, d.x_coordinate, d.y_coordinate,
           d.z_coordinate, d.r_coordinate, d.welding_time, d.data_type,
           d.standard_number, d.power_code, d.peak_current_ka, d.average_current_ka,
           d.peak_voltage_v, d.average_voltage_v, d.power_kw, d.resistance_mo,
           d.pressure_1_n, d.pressure_2_n, d.result
    FROM wd_result w
    JOIN wd_detail d ON d.wd_result_id = w.id
    LEFT JOIN item i ON i.serial = w.battery_id
""" + FILTERS.format(produced_on='w.produced_on') + """
    ORDER BY w.battery_id, w.produced_time, d.wd_num
"""

SELECT_HP = """
    SELECT h.product_serial, h.produced_time,
           d.step, d.test_kind, d.set_value, d.high_limit, d.test_time,
           d.measured_value, d.pass
    FROM hp_result h
    JOIN hp_detail d ON d.hp_result_id = h.id
    LEFT JOIN item i ON i.serial = h.product_serial
""" + FILTERS.format(produced_on='h.produced_on') + """
    ORDER BY h.product_serial, h.produced_time, d.step
"""

STATION_QUERIES = {
    'BS': SELECT_BS,
    'PC': SELECT_PC,
    'WD': SELECT_WD,
    'FT': SELECT_FT,
    'HP': SELECT_HP,
}

SERIAL, PRODUCED_TIME, FIRST_STEP = 0, 1, 2

# Anything Windows will not accept in a file name. Item serials are alphanumeric today;
# this is here so one odd serial cannot stop the whole export halfway through.
ILLEGAL_IN_NAME = re.compile(r'[\\/:*?"<>|]')


def check_range(start, end):
    """Both ends or neither; a range that can hold nothing is refused up front."""
    if start is not None and end is not None and end < start:
        raise ValueError(f'the end date {end} is before the start date {start}')


def folder_name(moment):
    """`export_<YYYY-MM-DD_HH-MM-SS>` - the folder all stations of one export go into."""
    return f'{FOLDER_PREFIX}{moment:{FOLDER_STAMP}}'


def file_name(serial, produced_time):
    """`<serial>_<when it was tested>.csv` - the run's identity lives in the name."""
    stamp = (f'{produced_time:{FILE_STAMP}}' if isinstance(produced_time, datetime)
             else 'unknown')
    return f'{ILLEGAL_IN_NAME.sub("_", str(serial))}_{stamp}.csv'


def _stamp(value):
    """Local wall-clock time, the way the tester wrote it."""
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    return '' if value is None else str(value)


def _text(value):
    """CSV text for a value other than a timestamp, with NULL written as an empty cell."""
    return '' if value is None else str(value)


def _value(value):
    """One stored value as CSV text: a timestamp local, a boolean as Pass/Fail."""
    if isinstance(value, datetime):
        return _stamp(value)
    if isinstance(value, bool):
        return 'PASS' if value else 'FAIL'
    return _text(value)


def _ft_cells(row):
    """One fetched FT row as the strings that go into the CSV (the two name columns drop)."""
    out = [_text(row[FIRST_STEP]), _stamp(row[FIRST_STEP + 1])]
    out += [_text(value) for value in row[FIRST_STEP + 2:]]
    if len(out) != len(FT_COLUMNS):
        raise ValueError(f'a row has {len(out)} values, the file needs {len(FT_COLUMNS)}')
    return out


def cells(row):
    """Backwards-compatible name for the FT row formatter."""
    return _ft_cells(row)


def _bs_run_cells(row):
    """A BS run as one or more rows: one per cell when the per-cell arrays exist."""
    (_serial, _produced, voltages, resistances, vmax, vmin, vmean, vrange,
     rmax, rmin, rmean, rrange) = row
    summary = [_value(item) for item in (vmax, vmin, vmean, vrange,
                                         rmax, rmin, rmean, rrange)]
    count = max(len(voltages or ()), len(resistances or ()))
    if not count:
        return [['', '', ''] + summary]
    out = []
    for index in range(count):
        voltage = voltages[index] if voltages and index < len(voltages) else None
        resistance = resistances[index] if resistances and index < len(resistances) else None
        out.append([str(index + 1), _value(voltage), _value(resistance)] + summary)
    return out


def _pc_run_cells(row):
    """A PC run is one check: the verdict and whether an image was stored."""
    _serial, _produced, force_pass, image_bytes = row
    return [['FORCED' if force_pass else 'PASS', _value(image_bytes)]]


def _wd_run_cells(row):
    """A WD weld row: every column after the serial/produced time pair, as text."""
    return [[_value(value) for value in row[FIRST_STEP:]]]


def _hp_run_cells(row):
    """An HP step row: the step columns only, dropping the serial/produced time pair."""
    (_serial, _produced, step, test_kind, set_value, high_limit, test_time,
     measured_value, passed) = row
    return [[_value(step), _value(test_kind), _value(set_value), _value(high_limit),
             _value(test_time), _value(measured_value), _value(passed)]]


STATION_RUN_CELLS = {
    'BS': _bs_run_cells,
    'PC': _pc_run_cells,
    'WD': _wd_run_cells,
    'FT': lambda row: [_ft_cells(row)],
    'HP': _hp_run_cells,
}


def group_runs(rows):
    """{(serial, produced_time): [rows]} - one entry per test, in the order queried."""
    runs = {}
    for row in rows:
        runs.setdefault((row[SERIAL], row[PRODUCED_TIME]), []).append(row)
    return runs


def write_station_run(station, path, rows):
    """One run's rows as a CSV with its station's header; returns rows written."""
    columns = STATION_COLUMNS[station]
    to_cells = STATION_RUN_CELLS[station]
    written = 0
    with Path(path).open('w', newline='', encoding='utf-8-sig') as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for row in rows:
            for cells_out in to_cells(row):
                if len(cells_out) != len(columns):
                    raise ValueError(
                        f'a row has {len(cells_out)} values, the file needs {len(columns)}')
                writer.writerow(cells_out)
                written += 1
    return written


def write_run(path, rows):
    """One FT run's rows as a CSV with the header; returns how many step rows were written."""
    return write_station_run('FT', path, rows)


def export(base_dir, start=None, end=None, work_order_id=None, model_id=None,
           test_type=None, stations=('FT',), now=None):
    """Write every matching run into a new `export_<stamp>` folder under `base_dir`.

    One subfolder per station holds that station's `<serial>_<when>.csv` files.
    Returns {'folder', 'files', 'runs', 'steps', 'per_station'}. Raises ValueError when
    nothing matches or no station was chosen: an empty folder would look like a
    successful export of no data.
    """
    check_range(start, end)
    stations = tuple(stations)
    if not stations:
        raise ValueError('choose at least one station to export')
    for station in stations:
        if station not in STATION_QUERIES:
            raise ValueError(f'unknown station {station!r}')

    params = {'start': start, 'end': end, 'work_order': work_order_id,
              'model': model_id, 'test_type': test_type}
    conn = database.get_connection()
    fetched = {}
    try:
        with conn.cursor() as cur:
            for station in stations:
                cur.execute(STATION_QUERIES[station], params)
                fetched[station] = cur.fetchall()
    finally:
        conn.close()

    total_runs = sum(len(group_runs(rows)) for rows in fetched.values())
    if not total_runs:
        raise ValueError('no result matches the chosen filters')

    folder = Path(base_dir) / folder_name(now or datetime.now())
    folder.mkdir(parents=True, exist_ok=True)
    per_station = {}
    files = runs_total = rows_total = 0
    for station in STATION_ORDER:
        if station not in fetched or not fetched[station]:
            continue
        runs = group_runs(fetched[station])
        station_dir = folder / station
        station_dir.mkdir(parents=True, exist_ok=True)
        written = 0
        for (serial, produced_time), run_rows in runs.items():
            written += write_station_run(
                station, station_dir / file_name(serial, produced_time), run_rows)
        per_station[station] = {'files': len(runs), 'runs': len(runs), 'rows': written}
        files += len(runs)
        runs_total += len(runs)
        rows_total += written

    return {'folder': folder, 'files': files, 'runs': runs_total, 'steps': rows_total,
            'per_station': per_station}
