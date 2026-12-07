"""Export FT runs as one CSV per test, into a new dated folder.

Every run is its own file - a unit tested a second time after repair is two files - so a
step number never repeats inside one file. The file is named after the unit and when it
was tested (`<serial>_<YYYY-MM-DD_HHMMSS>.csv`): the CSV itself holds only the step log,
not the run's identity, so the name is the only place the run is recorded.

The tester's `response` is not exported. It is the one field nobody reads in a
spreadsheet, and a firmware-programming step fills it with a console log of a few KB.

Filters are all optional and independent: a production date range, one work order, one
model, one test type. Nothing selected means everything.
"""
import csv
import re
from datetime import datetime
from pathlib import Path

import database

COLUMNS = ('Step', 'Tested At', 'Device', 'Action', 'Command', 'Step Result',
           'Measurement Items', 'Measurement Values', 'Measurement Units',
           'Lower Limits', 'Upper Limits', 'Test Item', 'Test Description', 'Info')

# The folder is named for when the export was made, not for what it holds: two exports of
# the same day are two folders, and neither overwrites the other.
FOLDER_PREFIX = 'export_'
FOLDER_STAMP = '%Y-%m-%d_%H-%M-%S'
FILE_STAMP = '%Y-%m-%d_%H%M%S'

SELECT = """
    SELECT i.serial, f.produced_time, d.step, d.tested_at, d.device, d.action,
           d.command, d.result, d.measurement_items, d.measurement_values,
           d.measurement_units, d.lower_limits, d.upper_limits, d.test_item,
           d.test_description, d.info
    FROM ft_result f
    JOIN item i ON i.id = f.item_id
    JOIN ft_detail d ON d.ft_result_id = f.id
    WHERE (%(start)s::date IS NULL OR f.produced_on >= %(start)s)
      AND (%(end)s::date IS NULL OR f.produced_on <= %(end)s)
      AND (%(work_order)s::text IS NULL OR i.work_order_id = %(work_order)s)
      AND (%(model)s::text IS NULL OR i.model_id = %(model)s)
      AND (%(test_type)s::text IS NULL OR f.test_type = %(test_type)s)
    ORDER BY i.serial, f.produced_time, d.step
"""

SERIAL, PRODUCED_TIME, FIRST_STEP = 0, 1, 2

# Anything Windows will not accept in a file name. Item serials are alphanumeric today;
# this is here so one odd serial cannot stop the whole export halfway through.
ILLEGAL_IN_NAME = re.compile(r'[\\/:*?"<>|]')


def check_range(start, end):
    """Both ends or neither; a range that can hold nothing is refused up front."""
    if start is not None and end is not None and end < start:
        raise ValueError(f'the end date {end} is before the start date {start}')


def folder_name(moment):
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
    return '' if value is None else str(value)


def cells(row):
    """One fetched row as the strings that go into the CSV (the two name columns drop)."""
    out = [_text(row[FIRST_STEP]), _stamp(row[FIRST_STEP + 1])]
    out += [_text(value) for value in row[FIRST_STEP + 2:]]
    if len(out) != len(COLUMNS):
        raise ValueError(f'a row has {len(out)} values, the file needs {len(COLUMNS)}')
    return out


def group_runs(rows):
    """{(serial, produced_time): [rows]} - one entry per test, in the order queried."""
    runs = {}
    for row in rows:
        runs.setdefault((row[SERIAL], row[PRODUCED_TIME]), []).append(row)
    return runs


def write_run(path, rows):
    """One run's rows as a CSV with the header; returns how many step rows were written."""
    with Path(path).open('w', newline='', encoding='utf-8-sig') as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        for row in rows:
            writer.writerow(cells(row))
    return len(rows)


def export(base_dir, start=None, end=None, work_order_id=None, model_id=None,
           test_type=None, now=None):
    """Write every matching run into a new `export_<stamp>` folder under `base_dir`.

    Returns {'folder', 'files', 'runs', 'steps'}. Raises ValueError when nothing matches:
    an empty folder would look like a successful export of no data.
    """
    check_range(start, end)

    conn = database.get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(SELECT, {'start': start, 'end': end,
                                 'work_order': work_order_id, 'model': model_id,
                                 'test_type': test_type})
            rows = cur.fetchall()
    finally:
        conn.close()

    if not rows:
        raise ValueError('no FT result matches the chosen filters')

    folder = Path(base_dir) / folder_name(now or datetime.now())
    folder.mkdir(parents=True, exist_ok=True)

    runs = group_runs(rows)
    steps = 0
    for (serial, produced_time), run_rows in runs.items():
        steps += write_run(folder / file_name(serial, produced_time), run_rows)

    return {'folder': folder, 'files': len(runs), 'runs': len(runs), 'steps': steps}
