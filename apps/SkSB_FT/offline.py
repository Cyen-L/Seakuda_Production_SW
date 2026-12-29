"""The FT station's offline queue: a finished run waits on disk instead of being lost.

Every other station keeps one (bs_result.csv, pc_result.csv, hp_result.csv); FT did not,
so a run finished while the database was unreachable was reported as "not saved" and gone -
the tester's own log on the rig was the only copy. This is the same idea as HP's queue:

  data/ft_result.csv   one row per run: who, which unit, what kind of test, when, verdict,
                       and the revision it ran under (stamped at run end, not at upload)
  data/ft_detail.csv   one row per step, linked back by (item_id, produced_time) - the pair
                       that is unique in ft_result, so a queued run can be matched to its
                       steps without knowing the id the database will give it

A run is written to both files or to neither: the header first, and the steps only when the
header row is already on disk. Upload is per run and idempotent - the header inserts with
ON CONFLICT (item_id, produced_time) DO NOTHING and the steps with
ON CONFLICT (ft_result_id, step) DO NOTHING - so retrying a half-written run cannot double
it. Rows leave the CSVs only after their transaction commits.

Every operator run also keeps an archive copy in result/, one CSV per run, named by
the serial and the run's timestamp. When the database refuses a run, one line is
appended to result/not_uploaded.txt as well - an append-only record that survives
the later upload from the queue.

A station with the connection check off is being debugged on the bench: its runs
are not recorded and get a file of its own in result/, named by the serial and the
run's timestamp, and flush() never reads that folder: such a run must be unable to
reach ft_result even by accident.
"""
import csv
import os
import tempfile
from datetime import datetime

import psycopg2
from psycopg2.extras import execute_values

import database
import paths

RESULT_CSV = 'ft_result.csv'
DETAIL_CSV = 'ft_detail.csv'
UNUPLOADED_NOTE = 'not_uploaded.txt'
UNUPLOADED_HEADER = ['logged_at', 'serial', 'produced_time', 'employee_id', 'item_id',
                     'test_type', 'pass', 'reason']

# PCBA mode. A board is tested at the supplier's site, so there is no ft_result to
# write to and nothing to upload - the CSV is the run's only record, and it comes back
# with the boards. One file per board, in the tester's own step-log columns: the folder
# names the model, the file names the serial and the revision it ran under.
PCBA_DIR = 'pcba'

# The tester's own step log, column for column. The names (and their order) are the
# ones the importer expects, so a supplier's batch can be imported as it was collected.
STEP_LOG_COLUMNS = (
    ('step', 'Step'),
    ('tested_at', 'Timestamp'),
    ('device', 'Device'),
    ('action', 'Action'),
    ('command', 'Command'),
    ('result', 'Result'),
    ('measurement_items', 'MeasurementItems'),
    ('measurement_values', 'MeasurementValues'),
    ('measurement_units', 'MeasurementUnits'),
    ('lower_limits', 'LowerLimits'),
    ('upper_limits', 'UpperLimits'),
    ('response', 'Response'),
    ('info', 'Info'),
    ('test_item', 'TestItem'),
    ('test_description', 'TestDescription'),
)
STEP_LOG_HEADER = [column for _key, column in STEP_LOG_COLUMNS]

RESULT_HEADER = ['employee_id', 'item_id', 'test_type', 'produced_time', 'pass',
                 'revision_ver']
DETAIL_HEADER = ['item_id', 'produced_time', 'step', 'tested_at'] + list(database.DETAIL_COLUMNS)

# Kind of failure that a later retry can fix (the link, not the data).
TRANSIENT_ERRORS = (psycopg2.OperationalError, psycopg2.InterfaceError)


def _csv_path(name, folder=None):
    """Full path of a queue file, by default under data/."""
    return str((folder or paths.data_dir()) / name)


def _read_csv(name, header, folder=None):
    """Rows as dicts; [] when the file is absent or unreadable."""
    try:
        with open(_csv_path(name, folder), 'r', newline='', encoding='utf-8') as f:
            return [dict(row) for row in csv.DictReader(f)]
    except (OSError, csv.Error):
        return []


def _write_csv_atomic(name, header, rows, folder=None):
    """Rewrite one queue file through a temp file and an atomic replace."""
    path = _csv_path(name, folder)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(path), suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=header)
            writer.writeheader()
            for row in rows:
                writer.writerow({key: row.get(key, '') for key in header})
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def _append(name, header, row, folder=None):
    """Append one row, writing the header when the file is new."""
    path = _csv_path(name, folder)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new_file = not os.path.exists(path)
    with open(path, 'a', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=header)
        if new_file:
            writer.writeheader()
        writer.writerow({key: row.get(key, '') for key in header})


def _moment(value):
    """A timestamp as text the database will read back as the same instant."""
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    return str(value)


def _flag(value):
    """The 'pass' column of a queued row back as a bool ('True' / '1' / 'yes')."""
    return str(value).strip().lower() in ('true', '1', 'yes')


def queue_run(employee_id, item_id, test_type, produced_time, passed, details,
              revision_ver=None):
    """Buffer one finished run. The header goes first, so its steps are never orphaned."""
    _record_run(paths.data_dir(), RESULT_CSV, DETAIL_CSV, {'item_id': str(item_id)},
                employee_id, test_type, produced_time, passed, details, revision_ver)


def local_run(serial, produced_time, details):
    """
    Write one run as a file of its own in result/.

    An operator run keeps one of these as its archive copy whether or not the
    database takes it; a station with the connection check off (debugged on the
    bench) has nothing else. One CSV per run, named by the scanned serial and the
    run's own timestamp - <serial>-<yyMMddHHmmss>.csv - in the tester's step-log
    columns: every run can be opened on its own instead of having to be read out of
    a file every run on the rig was appended to. Nothing is queued, so flush() never
    sees these files. Returns the path written.
    """
    folder = paths.result_dir()
    stem = f"{_file_part(serial)}-{_name_stamp(produced_time)}"
    path = folder / f"{stem}.csv"
    suffix = 1
    while path.exists():
        suffix += 1
        path = folder / f"{stem}_{suffix}.csv"

    _write_csv_atomic(path.name, STEP_LOG_HEADER, _step_log_rows(details), folder)
    return str(path)


def pcba_run(model, serial, produced_time, details, revision_ver=None):
    """
    Write one PCBA run as the tester's own step log: data/pcba/<model>/<serial>_r<rev>.csv.

    A board is tested at the supplier's site, so there is no ft_result to write to and
    nothing to upload - this CSV is the run's only record, and it comes back with the
    boards. The folder names the model and the file names the serial, in the tester's
    step-log layout, so a board and its file can be checked off against each other. The
    revision the run was made under rides in the name because the columns have nowhere
    to keep it.

    A board tested again keeps its first file: the later run is written beside it with
    the run's own timestamp in front of the serial. Nothing is queued, so flush() never
    sees these files. Returns the path written.
    """
    folder = paths.data_dir() / PCBA_DIR / _file_part(model)
    stem = _file_part(serial) + _revision_part(revision_ver)
    path = folder / f"{stem}.csv"
    if path.exists():
        stamp = _moment(produced_time).replace(' ', '_').replace(':', '')
        path = folder / f"{stamp}_{stem}.csv"

    rows = _step_log_rows(details)
    _write_csv_atomic(path.name, STEP_LOG_HEADER, rows, folder)
    return str(path)


def _step_log_rows(details):
    """One run's steps in the tester's own step-log columns."""
    rows = []
    for row in details:
        record = {}
        for key, column in STEP_LOG_COLUMNS:
            value = row.get(key)
            record[column] = _moment(value) if key == 'tested_at' and value else value
        rows.append(record)
    return rows


def _revision_part(revision_ver):
    """The revision as it appears in a PCBA file name: '_r1', or '' when unset."""
    return f"_r{revision_ver}" if revision_ver is not None else ''


def _name_stamp(value):
    """A run timestamp as a file name wants it: '261210153025', the year cut to two."""
    return ''.join(char for char in _moment(value) if char.isdigit())[2:]


def _file_part(value):
    """A model id or serial as a file name: without the characters Windows refuses."""
    text = str(value).strip()
    for char in '<>:"/\\|?*':
        text = text.replace(char, '_')
    return text or 'run'


def _record_run(folder, result_name, detail_name, key, employee_id, test_type,
                produced_time, passed, details, revision_ver):
    """Write one run into `folder`: the header first, then its steps."""
    key = dict(key, produced_time=_moment(produced_time))
    header = dict(key, employee_id=employee_id or '', test_type=test_type,
                  revision_ver=revision_ver if revision_ver else '')
    header['pass'] = bool(passed)          # 'pass' cannot be a keyword argument
    _append(result_name, RESULT_HEADER, header, folder)
    for row in details:
        _append(detail_name, DETAIL_HEADER,
                dict(key,
                     step=row.get('step'),
                     tested_at=_moment(row.get('tested_at')),
                     **{column: database._text(row.get(column))
                        for column in database.DETAIL_COLUMNS}),
                folder)


def pending_runs():
    """How many runs are waiting - for the status line and the log."""
    return len(_read_csv(RESULT_CSV, RESULT_HEADER))


def note_unuploaded_run(serial, produced_time, employee_id, item_id, test_type, passed,
                        reason, logged_at=None):
    """
    Append one run the database did not take to result/not_uploaded.txt.

    The note is append-only: one tab-separated line per refused run, with the header
    written once. A later upload from the queue never rewrites it - it stays as the
    record that this run reached the database late. Returns the path written.
    """
    folder = paths.result_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / UNUPLOADED_NOTE
    new_file = not path.exists()
    cells = [
        _moment(logged_at or datetime.now()),
        _note_text(serial),
        _moment(produced_time),
        _note_text(employee_id),
        _note_text(item_id),
        _note_text(test_type),
        'True' if passed else 'False',
        _note_text(reason),
    ]
    with open(path, 'a', newline='', encoding='utf-8') as f:
        if new_file:
            f.write('\t'.join(UNUPLOADED_HEADER) + '\n')
        f.write('\t'.join(cells) + '\n')
    return str(path)


def _note_text(value):
    """One cell of the unuploaded note: tabs and line breaks folded into spaces."""
    if value is None:
        return ''
    return ' '.join(str(value).split())


def flush():
    """Upload every queued run, oldest first. Returns (uploaded, error).

    A run that fails stays in the queue and the next attempt retries it. The error is
    the last failure, so the caller can tell an unreachable database from bad data.
    """
    results = _read_csv(RESULT_CSV, RESULT_HEADER)
    if not results:
        return 0, None
    details = _read_csv(DETAIL_CSV, DETAIL_HEADER)

    upload_error = None
    uploaded = 0
    keep_results = []
    done_keys = set()

    # One queue row per run; its steps share the same (item_id, produced_time) key.
    # A run that fails stays in both files, and its steps must therefore not be
    # rewritten away with the ones that succeeded.
    for row in results:
        key = (str(row.get('item_id')), row.get('produced_time'))
        try:
            _upload(row, [d for d in details
                          if (str(d.get('item_id')), d.get('produced_time')) == key])
        except Exception as exc:
            upload_error = f'{type(exc).__name__}: {exc}'
            keep_results.append(row)
            continue
        done_keys.add(key)
        uploaded += 1

    keep_details = [d for d in details
                    if (str(d.get('item_id')), d.get('produced_time')) not in done_keys]
    if uploaded:
        _write_csv_atomic(RESULT_CSV, RESULT_HEADER, keep_results)
        _write_csv_atomic(DETAIL_CSV, DETAIL_HEADER, keep_details)
    return uploaded, upload_error


def _upload(result_row, detail_rows):
    """Insert one run in its own transaction; re-running it is harmless."""
    conn = database.get_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    'INSERT INTO ft_result (employee_id, item_id, test_type, produced_time,'
                    ' pass, revision_ver)'
                    ' VALUES (%s, %s, %s, %s, %s, %s)'
                    ' ON CONFLICT (item_id, produced_time) DO NOTHING'
                    ' RETURNING id',
                    (result_row.get('employee_id') or None,
                     int(result_row.get('item_id')),
                     result_row.get('test_type') or None,
                     result_row.get('produced_time'),
                     _flag(result_row.get('pass')),
                     int(result_row['revision_ver']) if result_row.get('revision_ver') else None))
                found = cur.fetchone()
                if found is None:
                    cur.execute('SELECT id FROM ft_result WHERE item_id = %s'
                                ' AND produced_time = %s',
                                (int(result_row.get('item_id')),
                                 result_row.get('produced_time')))
                    found = cur.fetchone()
                ft_result_id = found[0]

                if detail_rows:
                    values = [
                        (ft_result_id, int(row.get('step')), row.get('tested_at') or None)
                        + tuple(database._text(row.get(column))
                                for column in database.DETAIL_COLUMNS)
                        for row in detail_rows
                    ]
                    execute_values(
                        cur,
                        'INSERT INTO ft_detail (ft_result_id, step, tested_at, device, action,'
                        ' command, result, measurement_items, measurement_values,'
                        ' measurement_units, lower_limits, upper_limits, response, info,'
                        ' test_item, test_description) VALUES %s'
                        ' ON CONFLICT (ft_result_id, step) DO NOTHING',
                        values,
                    )
    finally:
        conn.close()
