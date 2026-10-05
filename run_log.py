# run_log.py
"""Append-only local record of what each run did.

The database holds results only: the serial numbers an operator enters live in the
input fields and nowhere else, so it is a poor place to answer "what was this batch,
and what happened to it?" after the fact. Every run therefore appends one line here,
and this file is the only place the inputs are kept. It is a plain CSV so the station
can open it in Excel.

Nothing rotates it: a run is a few hundred bytes, so even a busy station needs years
to make it awkward.
"""
import csv
import os
from datetime import datetime

from paths import resolve_path

COLUMNS = ('finished_at', 'employee_id', 'serials', 'outcome', 'file',
           'archived_to', 'units', 'passed', 'rows', 'detail')


def log_path(cfg):
    """Where the run log lives."""
    return resolve_path(cfg.get('App', 'run_log_file', fallback='./run_log.csv'))


def append_run(cfg, **record):
    """Append one line to the run log, writing the header when the file is new.

    finished_at is filled in here, with the station's UTC offset, so the file also
    shows which offset the timestamps in the database were written with. Fields left
    out become empty; an unknown field is a mistake worth raising, not ignoring.

    Raises OSError when the file cannot be written - the caller decides how loud that
    should be, because a run must not fail over its own bookkeeping.
    """
    unknown = sorted(set(record) - set(COLUMNS))
    if unknown:
        raise ValueError(f'unknown run log field(s): {", ".join(unknown)}')

    row = {column: '' for column in COLUMNS}
    row.update(record)
    row['finished_at'] = datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S%z')

    path = log_path(cfg)
    fresh = not os.path.exists(path)
    with open(path, 'a', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        if fresh:
            writer.writeheader()
        writer.writerow(row)
    return path
