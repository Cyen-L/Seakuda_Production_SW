"""Import the PCBA step logs that come back from the supplier.

A PCBA run happens off-site: the tester writes one CSV per board under
data\\pcba\\<model>\\<serial>_r<rev>.csv, and the files travel back with the goods.
Each file becomes one ft_result (test_type 'PCBA') plus one ft_detail per step.

The run is bound to a part's item: when the serial is new the item is created here
(kind 'part', the folder names its model), the same row BC would create when the
board is first fitted. A file whose (item, produced_time) is already in ft_result is
skipped and reported, so the folder can be imported again as more boards arrive.

Nothing is inferred that the file does not say: produced_time is the last Timestamp,
pass is true only when every step reads PASS or N/A, and the revision comes from the
file name the tester wrote.
"""
import csv
import re
from datetime import datetime
from pathlib import Path

from psycopg2.extras import execute_values

import database

PCBA_TEST_TYPE = 'PCBA'
PART_KIND = 'part'

# A step that is not a failure: N/A is a step the program skipped, not a bad one.
PASS_RESULTS = ('PASS', 'N/A')

# The tester writes ISO stamps; the older exports came with a day-first date.
TIMESTAMP_FORMATS = ('%Y-%m-%d %H:%M:%S', '%d/%m/%Y %H:%M:%S', '%d/%m/%Y %H:%M')

# The tester's own column name -> our column name, for the columns that land as text.
# Step and Timestamp are handled separately (integer, parsed timestamp).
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

STEP_LOG_HEADER = ('Step', 'Timestamp') + tuple(field for field, _ in TEXT_COLUMNS)

# `<serial>_r<rev>` and, for a second run on the same board, the tester puts a
# `<date>_<time>_` stamp in front of it.
FILE_NAME_PATTERN = re.compile(
    r'^(?:\d{4}-\d{2}-\d{2}_\d{6}_)?(?P<serial>.+)_r(?P<revision>\d+)$')


def parse_file_name(path):
    """(serial, revision) out of the file the tester wrote."""
    match = FILE_NAME_PATTERN.match(Path(path).stem)
    if not match:
        raise ValueError(f"{Path(path).name}: expected <serial>_r<revision>.csv")
    return match.group('serial'), int(match.group('revision'))


def parse_timestamp(text):
    """Parse a tester's timestamp into a datetime, trying each accepted layout."""
    text = str(text).strip()
    for fmt in TIMESTAMP_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"unrecognised timestamp {text!r}")


def empty_to_none(value):
    """Strip text and store a blank cell as NULL, so the database sees 'field not filled'."""
    value = None if value is None else str(value).strip()
    return value if value else None


def read_run(path):
    """One CSV as everything the import needs, or a ValueError that says what is wrong."""
    path = Path(path)
    serial, revision = parse_file_name(path)
    model = path.parent.name

    with path.open(newline='', encoding='utf-8-sig') as handle:
        reader = csv.DictReader(handle)
        header = tuple(reader.fieldnames or ())
        if header != STEP_LOG_HEADER:
            raise ValueError(f"{path.name}: unexpected columns\n"
                             f"  expected {STEP_LOG_HEADER}\n  found    {header}")
        rows = list(reader)
    if not rows:
        raise ValueError(f"{path.name}: no steps in the file")

    steps = []
    for row in rows:
        try:
            step_number = int(str(row['Step']).strip())
        except (TypeError, ValueError):
            raise ValueError(f"{path.name}: step {row['Step']!r} is not a number")
        steps.append((step_number, parse_timestamp(row['Timestamp']), row))

    passed = all(str(row['Result']).strip().upper() in PASS_RESULTS for row in rows)
    return {'path': path, 'model': model, 'serial': serial, 'revision': revision,
            'steps': steps, 'produced_time': max(step[1] for step in steps),
            'passed': passed}


def import_runs(folder, operator):
    """Import every CSV under `folder`; returns what was imported, skipped or refused.

    Each file is its own transaction: one unreadable board must not take the rest of
    the batch with it, and the folder can be offered again after it is fixed.
    """
    operator = (operator or '').strip()
    if not operator:
        raise ValueError("an operator is required: it is written to registered_by and "
                         "employee_id")

    paths = sorted(Path(folder).rglob('*.csv'))
    if not paths:
        raise ValueError(f"no CSV files under {folder}")

    summary = {'imported': [], 'skipped': [], 'failed': [], 'details': 0}
    conn = database.get_connection()
    try:
        for path in paths:
            try:
                run = read_run(path)
                outcome = _import_one(conn, run, operator)
            except Exception as exc:
                summary['failed'].append((path.name, str(exc)))
                continue
            if outcome == 'skipped':
                summary['skipped'].append(path.name)
            else:
                summary['imported'].append(path.name)
                summary['details'] += len(run['steps'])
    finally:
        conn.close()
    return summary


def _import_one(conn, run, operator):
    """One run as ft_result + ft_detail; 'skipped' when it is already there."""
    with conn:                      # commits on success, rolls back on any error
        with conn.cursor() as cur:
            cur.execute('SELECT id, kind FROM model WHERE id = %s', (run['model'],))
            model = cur.fetchone()
            if model is None:
                raise ValueError(f"model {run['model']!r} is not in the model table")
            if model[1] != PART_KIND:
                raise ValueError(f"model {run['model']!r} is a {model[1]}, not a part")

            cur.execute('SELECT id, model_id FROM item WHERE serial = %s',
                        (run['serial'],))
            found = cur.fetchone()
            if found is None:
                cur.execute('INSERT INTO item (serial, model_id, registered_by)'
                            ' VALUES (%s, %s, %s) RETURNING id',
                            (run['serial'], run['model'], operator))
                item_id = cur.fetchone()[0]
            else:
                item_id, item_model = found
                if item_model != run['model']:
                    raise ValueError(f"serial {run['serial']} is model {item_model}, "
                                     f"not {run['model']}")

            cur.execute('SELECT 1 FROM ft_result WHERE item_id = %s'
                        ' AND produced_time = %s',
                        (item_id, run['produced_time']))
            if cur.fetchone() is not None:
                return 'skipped'

            cur.execute(
                'INSERT INTO ft_result (employee_id, item_id, test_type, produced_time,'
                ' pass, revision_ver) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id',
                (operator, item_id, PCBA_TEST_TYPE, run['produced_time'],
                 run['passed'], run['revision']))
            ft_result_id = cur.fetchone()[0]

            values = [
                (ft_result_id, step, tested_at)
                + tuple(empty_to_none(row.get(field)) for field, _ in TEXT_COLUMNS)
                for step, tested_at, row in run['steps']
            ]
            execute_values(
                cur,
                'INSERT INTO ft_detail (ft_result_id, step, tested_at, device, action,'
                ' command, result, measurement_items, measurement_values,'
                ' measurement_units, lower_limits, upper_limits, response, info,'
                ' test_item, test_description) VALUES %s',
                values)
    return 'imported'
