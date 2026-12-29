r"""Import the Functional Test CSV exports in temp/ into ft_result + ft_detail.

Each `<temp>/<model>/<file>.csv` is one test run: the file is the step log, the
folder is the model of the unit under test. One ft_result per file, one ft_detail
per CSV row.

Where each ft_result column comes from:

    item_id        resolved from the CSV file name (see resolve_item below)
    test_type      'PCBA' for the three board models, 'Functional' for the two
                   finished ones
    produced_time  the LATEST timestamp in the file (the run's end)
    employee_id    'LOCAL' - the tester's export does not name an operator
    pass           true; the export has no summary line, and the runs are treated
                   as passed

The serial the tester printed is not always usable: for some models it dropped a
digit, for others it kept only the middle slice. So the run is bound to the item
row, not to a serial string:

    410028 / 410067   the number in the file name IS item.serial
    410141            item.serial with its 9th character dropped
    905021 / 905051   characters 9-19 of item.serial

Every file must resolve to exactly one item; if one does not, or resolves to one
another run also claims, nothing is written. Blank CSV cells become NULL (the
tester leaves a cell empty when it does not apply).

Nothing is written unless ft_result is empty, so a half-finished import cannot be
mistaken for a real one; the whole import is one transaction.

Usage (from the repository root):

    env\\Scripts\\python.exe db/sql/import_ft_csvs.py [csv-root]

`csv-root` defaults to temp/. The connection is taken from the usual libpq
environment variables (PGHOST / PGPORT / PGDATABASE / PGUSER / PGPASSWORD); when
PGPASSWORD is not set, the [database] section of apps/SkSB_Main/config.ini is used
instead, so the password only has to live in one place.
"""
import configparser
import csv
import os
import re
import sys
from datetime import datetime
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values

REPO = Path(__file__).resolve().parents[2]
STATION_TIMEZONE = 'Asia/Kuala_Lumpur'

TEST_TYPE_BY_MODEL = {
    '410028': 'PCBA',
    '410067': 'PCBA',
    '410141': 'PCBA',
    '905021': 'Functional',
    '905051': 'Functional',
}

# The tester's Timestamp column comes in two shapes, sometimes in the same folder:
# an ISO stamp, and d/M/yyyy (day first - the file name's date confirms it).
TIMESTAMP_FORMATS = ('%Y-%m-%d %H:%M:%S', '%d/%m/%Y %H:%M:%S', '%d/%m/%Y %H:%M')

# The tester's own column name -> our column name, for the columns that land as text.
# `Step` and `Timestamp` are handled separately (integer, and a parsed timestamp), so
# they are not in here.
TEXT_COLUMNS = (
    ('Device', 'device'),
    ('Action', 'action'),
    ('Command', 'command'),
    ('Result', 'result'),
    ('MeasurementItems', 'measurement_items'),
    ('MeasurementValues', 'measurement_values'),
    ('MeasurementUnits', 'measurement_units'),
    ('LowerLimits', 'lower_limits'),
    ('UpperLimits', 'upper_limits'),
    ('Response', 'response'),
    ('Info', 'info'),
    ('TestItem', 'test_item'),
    ('TestDescription', 'test_description'),
)

EXPECTED_HEADER = ('Step', 'Timestamp') + tuple(field for field, _ in TEXT_COLUMNS)


def parse_timestamp(text):
    """Parse a tester Timestamp cell, trying the ISO and day-first formats in turn."""
    text = text.strip()
    for fmt in TIMESTAMP_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f'unrecognised timestamp {text!r}')


def empty_to_none(value):
    """Strip an empty CSV cell to None so it is stored as SQL NULL."""
    value = value.strip()
    return value if value else None


def connect():
    """Open the database with the station's timezone pinned, so naive CSV stamps land right."""
    if os.environ.get('PGPASSWORD'):
        return psycopg2.connect(options=f'-c timezone={STATION_TIMEZONE}')
    config = configparser.ConfigParser()
    config.read(REPO / 'apps' / 'SkSB_Main' / 'config.ini', encoding='utf-8')
    db = config['database']
    return psycopg2.connect(
        host=db['host'], port=int(db['port']), dbname=db['dbname'],
        user=db['user'], password=db['password'],
        options=f'-c timezone={STATION_TIMEZONE}')


def read_runs(csv_root):
    """One dict per CSV file: its model, file name, serial token and parsed rows."""
    paths = sorted(csv_root.rglob('*.csv'))
    if not paths:
        sys.exit(f'no CSV files under {csv_root}')
    runs = []
    for path in paths:
        model = path.parent.name
        if model not in TEST_TYPE_BY_MODEL:
            sys.exit(f'{path}: folder {model!r} is not a known FT model')
        match = re.search(r'[0-9]{6,}$', path.stem)
        if not match:
            sys.exit(f'{path}: file name does not end in a serial')
        with path.open(newline='', encoding='ascii') as fh:
            reader = csv.DictReader(fh)
            header = tuple(reader.fieldnames or ())
            if header != EXPECTED_HEADER:
                sys.exit(f'{path}: unexpected columns\n  expected {EXPECTED_HEADER}'
                         f'\n  found    {header}')
            rows = list(reader)
        runs.append({
            'model': model,
            'file': path.name,
            'token': match.group(0),
            'steps': [(int(row['Step']), parse_timestamp(row['Timestamp']), row)
                      for row in rows],
        })
    return runs


def item_serials(cur):
    """{model_id: [(item_id, serial)]} for every item, so a run can be matched by model."""
    cur.execute('SELECT id, serial, model_id FROM item')
    by_model = {}
    for item_id, serial, model_id in cur.fetchall():
        by_model.setdefault(model_id, []).append((item_id, serial))
    return by_model


def resolve_item(run, by_model):
    """The item row the run belongs to; exactly one, or the import stops."""
    pool = by_model.get(run['model'], [])
    token = run['token']
    if run['model'] in ('410028', '410067'):
        hits = [(i, s) for i, s in pool if s == token]
    elif run['model'] == '410141':
        # The tester dropped the 9th character of the serial.
        hits = [(i, s) for i, s in pool
                if len(s) == len(token) + 1 and s[:8] + s[9:] == token]
    else:
        # The tester kept only characters 9-19 of the serial.
        hits = [(i, s) for i, s in pool if s[8:19] == token]
    if len(hits) != 1:
        sys.exit(f"{run['model']}/{run['file']}: {len(hits)} item rows match "
                 f'{token!r}, expected exactly 1')
    return hits[0]


def main(csv_root):
    """Validate every CSV, bind each run to its item, and insert into an empty ft_result."""
    runs = read_runs(csv_root)

    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute('SELECT count(*) FROM ft_result')
        existing = cur.fetchone()[0]
        if existing:
            sys.exit(f'ft_result already holds {existing} row(s); import aborted')

        by_model = item_serials(cur)
        claimed = {}
        for run in runs:
            item_id, serial = resolve_item(run, by_model)
            if item_id in claimed:
                sys.exit(f"item {item_id} ({serial}) is claimed by both "
                         f"{claimed[item_id]} and {run['file']}")
            claimed[item_id] = run['file']
            run['item_id'] = item_id
            run['produced_time'] = max(step[1] for step in run['steps'])

        # Same last timestamp twice on one unit would collide on
        # uq_ft_result_item_time, so catch it here rather than at the insert.
        seen = {}
        for run in runs:
            key = (run['item_id'], run['produced_time'])
            if key in seen:
                sys.exit(f'{run["file"]} and {seen[key]} share '
                         f'(item {key[0]}, {key[1]})')
            seen[key] = run['file']

        detail_rows = 0
        for run in runs:
            cur.execute(
                'INSERT INTO ft_result (employee_id, item_id, test_type, produced_time, pass)'
                ' VALUES (%s, %s, %s, %s, %s) RETURNING id',
                ('LOCAL', run['item_id'], TEST_TYPE_BY_MODEL[run['model']],
                 run['produced_time'], True))
            ft_result_id = cur.fetchone()[0]
            values = [
                (ft_result_id, step, tested_at)
                + tuple(empty_to_none(row[field]) for field, _ in TEXT_COLUMNS)
                for step, tested_at, row in run['steps']
            ]
            execute_values(
                cur,
                'INSERT INTO ft_detail (ft_result_id, step, tested_at, device, action,'
                ' command, result, measurement_items, measurement_values,'
                ' measurement_units, lower_limits, upper_limits, response, info,'
                ' test_item, test_description) VALUES %s',
                values)
            detail_rows += len(values)

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    by_folder = {}
    for run in runs:
        by_folder[run['model']] = by_folder.get(run['model'], 0) + 1
    print(f'imported {len(runs)} ft_result and {detail_rows} ft_detail rows from '
          f'{csv_root}: '
          + ', '.join(f'{model} {count}' for model, count in sorted(by_folder.items())))


if __name__ == '__main__':
    if len(sys.argv) > 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]) if len(sys.argv) == 2 else REPO / 'temp')
