"""Database access: who may run FT, which unit is under test, and the results.

The FT station writes one ft_result row per run plus one ft_detail row per step
(the tester's own log line, one column per field), exactly like the historical
exports already in those tables. Everything goes in one transaction, so a run is
never half-written.
"""
import csv
import os
import sys
import tempfile
import threading

import psycopg2
from psycopg2.extras import execute_values

# The shared package lives at the monorepo root. Add it to sys.path so the import works
# when running from source; build.bat passes the same folder via --paths.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import config
import paths
from config import load_config, revision as configured_revision
from shared import release  # noqa: E402
from shared.serials import KIND_PRODUCT  # noqa: E402

# Bound how long an unreachable database can block the application.
CONNECT_TIMEOUT = 5

# The station writes local wall-clock timestamps and the columns are timestamptz,
# so the session has to be told which zone that is. The server itself runs on UTC,
# which would read '2026-10-14 11:21:23' as 11:21 UTC and put every reading eight
# hours away from when it was taken.
STATION_TIMEZONE = 'Asia/Kuala_Lumpur'

# Every ft_detail text column is varchar(255); a long response is cut, not rejected.
TEXT_LIMIT = 255

# Offline lookup cache. The operator list and every finished product item are kept
# in data/, refreshed while the database answers, so a disconnected station can
# still resolve an employee and a scanned serial and queue the run.
EMPLOYEE_CACHE = 'employee.csv'
EMPLOYEE_CACHE_HEADER = ['id', 'name']
ITEM_CACHE = 'item.csv'
ITEM_CACHE_HEADER = ['id', 'serial', 'model_id', 'model_name', 'work_order_id']
_CACHE_LOCK = threading.RLock()


def _cache_path(name):
    """Full path of one cache CSV under the application's data/ folder."""
    return paths.data_dir() / name


def _write_cache(name, header, rows):
    """Replace one cache CSV with `rows`, writing atomically.

    The rows go to a temporary file that is swapped in with os.replace, so a
    station that loses power mid-write still has the previous cache rather than a
    truncated one. _CACHE_LOCK keeps the health-check thread and the GUI thread
    from interleaving a read with the swap.
    """
    with _CACHE_LOCK:
        folder = paths.data_dir()
        os.makedirs(folder, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=str(folder), suffix='.tmp')
        try:
            with os.fdopen(fd, 'w', newline='', encoding='utf-8') as handle:
                writer = csv.DictWriter(handle, fieldnames=header)
                writer.writeheader()
                for row in rows:
                    writer.writerow({key: '' if row.get(key) is None else row.get(key)
                                     for key in header})
            os.replace(tmp_path, str(_cache_path(name)))
        except Exception:
            # Leave no stray .tmp behind; the old cache is still in place.
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            raise


def _read_cache(name):
    """Every row of a cache CSV as dicts; an absent or broken file reads as empty."""
    with _CACHE_LOCK:
        try:
            with open(_cache_path(name), 'r', newline='', encoding='utf-8') as handle:
                return list(csv.DictReader(handle))
        except (OSError, csv.Error):
            return []


def sync_cache():
    """Refresh the employee and finished-product item caches from the database."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT id, name FROM employee '
                    'WHERE ft_access = TRUE AND active = TRUE ORDER BY name')
        employees = [{'id': row[0], 'name': row[1]} for row in cur.fetchall()]
        cur.execute(
            'SELECT i.id, i.serial, i.model_id, COALESCE(m.name, \'\'), i.work_order_id '
            'FROM item i JOIN model m ON m.id = i.model_id '
            'WHERE m.kind = %s ORDER BY i.serial',
            (KIND_PRODUCT,),
        )
        items = [{'id': row[0], 'serial': row[1], 'model_id': row[2],
                  'model_name': row[3], 'work_order_id': row[4]}
                 for row in cur.fetchall()]
        cur.close()
    finally:
        conn.close()
    _write_cache(EMPLOYEE_CACHE, EMPLOYEE_CACHE_HEADER, employees)
    _write_cache(ITEM_CACHE, ITEM_CACHE_HEADER, items)
    return len(employees), len(items)


def _cached_item(serial, cause):
    """The item row for `serial` from the local cache, or an error naming `cause`.

    Only reached when the database link is down; the result has the same shape as
    fetch_item()'s row so the caller cannot tell the two answers apart.
    """
    rows = _read_cache(ITEM_CACHE)
    if not rows:
        raise RuntimeError(
            'database unreachable and no local item cache yet - connect once so the '
            f'cache fills ({cause})') from cause
    for row in rows:
        if row.get('serial') == serial:
            try:
                item_id = int(row.get('id') or '')
            except ValueError:
                continue
            return (item_id, row.get('serial', ''), row.get('model_id', ''),
                    row.get('model_name', ''), row.get('work_order_id', ''))
    raise RuntimeError(
        f'serial {serial} is not in the local item cache (database unreachable) - '
        'connect once to refresh the cache') from cause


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
    try:
        conn = get_connection()
        try:
            cur = conn.cursor()
            cur.execute('SELECT id, name FROM employee '
                        'WHERE ft_access = TRUE AND active = TRUE ORDER BY name')
            rows = cur.fetchall()
            cur.close()
        finally:
            conn.close()
    except Exception as exc:
        if not is_connection_error(exc):
            raise
        cached = _read_cache(EMPLOYEE_CACHE)
        if not cached:
            raise RuntimeError(
                'database unreachable and no local employee cache yet - connect once '
                f'so the cache fills ({exc})') from exc
        return [(row.get('id', ''), row.get('name', '')) for row in cached
                if row.get('id', '') != '']
    result = [(row[0], row[1]) for row in rows]
    try:
        _write_cache(EMPLOYEE_CACHE, EMPLOYEE_CACHE_HEADER,
                     [{'id': row[0], 'name': row[1]} for row in result])
    except OSError:
        pass
    return result


def fetch_item(serial):
    """
    The unit the scanned serial names, or None.

    Returns (item_id, serial, model_id, model_name, work_order_id). item.serial
    is unique, so the lookup is exact. If the database link is down, the local
    cache answers; a cache that has never been filled or lacks the serial raises
    a clear error instead of reporting a network failure.
    """
    try:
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
    except Exception as exc:
        if not is_connection_error(exc):
            raise
        return _cached_item(serial, exc)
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


def save_run(employee_id, item_id, test_type, produced_time, passed, details):
    """
    Write one run: its ft_result header and every ft_detail step row.

    `details` is a list of dicts with the tester's own columns (see DETAIL_COLUMNS).
    Returns the new ft_result id. One transaction for both inserts, so a result row
    never appears without its steps.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            'INSERT INTO ft_result (employee_id, item_id, test_type, produced_time, pass,'
            ' revision_ver) '
            'VALUES (%s, %s, %s, %s, %s, %s) RETURNING id',
            (employee_id, item_id, test_type, produced_time, bool(passed),
             configured_revision() or None),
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
