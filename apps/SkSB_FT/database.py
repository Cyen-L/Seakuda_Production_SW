"""Database access: who may run FT, which unit is under test, and the results.

The FT station writes one ft_result row per run plus one ft_detail row per step
(the tester's own log line, one column per field), exactly like the historical
exports already in those tables. Everything goes in one transaction, so a run is
never half-written.
"""
import os
import sys

import psycopg2
from psycopg2.extras import execute_values

# The shared package lives at the monorepo root. Add it to sys.path so the import works
# when running from source; build.bat passes the same folder via --paths.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import config
from config import load_config, revision as configured_revision
from shared import release  # noqa: E402

# Bound how long an unreachable database can block the application.
CONNECT_TIMEOUT = 5

# The station writes local wall-clock timestamps and the columns are timestamptz,
# so the session has to be told which zone that is. The server itself runs on UTC,
# which would read '2026-10-14 11:21:23' as 11:21 UTC and put every reading eight
# hours away from when it was taken.
STATION_TIMEZONE = 'Asia/Kuala_Lumpur'

# Every ft_detail text column is varchar(255); a long response is cut, not rejected.
TEXT_LIMIT = 255


def get_connection(timeout=CONNECT_TIMEOUT):
    """Open a database connection."""
    cfg = load_config()
    return psycopg2.connect(
        host=cfg['host'],
        port=int(cfg['port']),
        dbname=cfg['dbname'],
        user=cfg['user'],
        password=cfg['password'],
        connect_timeout=timeout,
        options=f'-c timezone={STATION_TIMEZONE}',
    )


def ping(timeout=3):
    """True when the database answers."""
    try:
        conn = get_connection(timeout)
        conn.close()
        return True
    except Exception:
        return False


def is_connection_error(exc):
    """True for trouble with the link itself, not SQL or logic."""
    return isinstance(exc, (psycopg2.OperationalError, psycopg2.InterfaceError))


def fetch_employees():
    """
    [(id, name)] for the operators allowed at this station: ft_access and active.

    An unreadable flag is not treated as a grant - only an explicit TRUE does,
    which is what the ft_access comment on the column says.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT id, name FROM employee '
                    'WHERE ft_access = TRUE AND active = TRUE ORDER BY name')
        rows = cur.fetchall()
        cur.close()
    finally:
        conn.close()
    return [(row[0], row[1]) for row in rows]


def fetch_item(serial):
    """
    The unit the scanned serial names, or None.

    Returns (item_id, serial, model_id, model_name, work_order_id). item.serial
    is unique, so the lookup is exact.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            'SELECT i.id, i.serial, i.model_id, m.name, i.work_order_id '
            'FROM item i LEFT JOIN model m ON m.id = i.model_id '
            'WHERE i.serial = %s',
            (serial,),
        )
        row = cur.fetchone()
        cur.close()
    finally:
        conn.close()
    return row


def station_code(program):
    """The revision ledger's station code for one FT program: 'ft-pcba-905051'."""
    return f"ft-{program}" if program else "ft"


def check_settings_ledger(program, revision_ver):
    """None when this build's settings match its ledger row, else a message.

    The comparison is the ledger's own (shared/release.check_ledger); the caller only
    logs the answer, because a station has to run with the database down.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        return release.check_ledger(cur, station_code(program), revision_ver,
                                    str(config.CONFIG_FILE))
    finally:
        conn.close()


def save_run(employee_id, item_id, test_type, produced_time, passed, details,
             program=None):
    """
    Write one run: its ft_result header and every ft_detail step row.

    `program` is the build's identity, 'pcba-905051' - the revision ledger is filed
    under it, so a result row can name the program that judged it without inferring it
    from the unit's model. `details` is a list of dicts with the tester's own columns
    (see DETAIL_COLUMNS). Returns the new ft_result id. One transaction for both
    inserts, so a result row never appears without its steps.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            'INSERT INTO ft_result (employee_id, item_id, test_type, produced_time, pass,'
            ' revision_ver, program) '
            'VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id',
            (employee_id, item_id, test_type, produced_time, bool(passed),
             configured_revision() or None, program or None),
        )
        ft_result_id = cur.fetchone()[0]

        if details:
            values = [
                (ft_result_id, row['step'], row['tested_at'])
                + tuple(_text(row.get(column)) for column in DETAIL_COLUMNS)
                for row in details
            ]
            execute_values(
                cur,
                'INSERT INTO ft_detail (ft_result_id, step, tested_at, device, action, command,'
                ' result, measurement_items, measurement_values, measurement_units,'
                ' lower_limits, upper_limits, response, info, test_item, test_description)'
                ' VALUES %s',
                values,
            )
        conn.commit()
        cur.close()
    except Exception:
        conn.rollback()
        raise
    finally:
        # Closing without a commit rolls the whole transaction back.
        conn.close()
    return ft_result_id


# The ft_detail columns after (ft_result_id, step, tested_at), in insert order.
DETAIL_COLUMNS = (
    'device', 'action', 'command', 'result', 'measurement_items', 'measurement_values',
    'measurement_units', 'lower_limits', 'upper_limits', 'response', 'info',
    'test_item', 'test_description',
)


def _text(value):
    """Blank becomes NULL; anything long is cut to the column width.

    NUL is dropped rather than stored: PostgreSQL refuses a string literal that
    contains one and rolls the whole transaction back over it, and the LCD board's
    stream is full of 0x00 padding that arrives in a BUTTON_CHECK response.
    """
    if value is None:
        return None
    text = str(value).replace('\x00', '')
    if not text:
        return None
    return text[:TEXT_LIMIT]
