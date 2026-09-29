# Offline-first data layer: local CSV cache plus an upload queue, backed by PostgreSQL.
#
# Five CSVs live in the data/ folder next to config.ini:
#   employee.csv / product.csv / work_order.csv  -> cache copies (DB -> local, never deleted)
#   battery_unit.csv / bs_result.csv             -> upload queues (local -> DB, deleted after upload)
#
# Reads use the database when reachable and fall back to the cache otherwise.
# Writes go straight to the database when reachable, otherwise they are queued locally.

import csv
import os
import tempfile
import time

import psycopg2

from utils import data_dir


# --- Local CSV file names ---
EMPLOYEE_CSV = 'employee.csv'
PRODUCT_CSV = 'product.csv'
WORK_ORDER_CSV = 'work_order.csv'
BATTERY_UNIT_CSV = 'battery_unit.csv'
BS_RESULT_CSV = 'bs_result.csv'

# The full employee row is cached so the CSV mirrors the table; the BS station only
# ever acts on bs_access.
EMPLOYEE_HEADER = ['id', 'name', 'bs_access', 'pc_access', 'wd_access']
PRODUCT_HEADER = [
    'id', 'cell_count', 'voltage_upper_limit', 'voltage_lower_limit',
    'resistance_upper_limit', 'resistance_lower_limit', 'holding_duration',
    'voltage_range_threshold', 'resistance_range_threshold',
]
# The trailing 'synced' flag is TRUE while the row matches the database; FALSE marks a
# locally decremented remaining count that has not been uploaded yet.
WORK_ORDER_HEADER = ['id', 'product_id', 'total', 'remaining', 'status', 'synced']
BATTERY_UNIT_HEADER = ['id', 'wo_id']
BS_RESULT_HEADER = [
    'employee_id', 'unit_id', 'produced_time',
    'voltage', 'voltage_max', 'voltage_min', 'voltage_mean', 'voltage_range',
    'resistance', 'resistance_max', 'resistance_min', 'resistance_mean', 'resistance_range',
]

# Columns holding one value per cell. They travel through the queue packed into a
# single CSV field and are uploaded as a PostgreSQL numeric[].
BS_RESULT_CELL_COLUMNS = ['voltage', 'resistance']

# Remaining measurement columns hold a single number, coerced back to float before upload.
BS_RESULT_NUMERIC = [name for name in BS_RESULT_HEADER[3:]
                     if name not in BS_RESULT_CELL_COLUMNS]

# Separator that packs a per-cell series into one CSV field.
CELL_SEPARATOR = '|'

# Seconds to wait for a TCP connection before treating the database as unreachable.
CONNECT_TIMEOUT = 3

# Local CSVs the application requires next to config.ini. They must already be present
# before the application starts; nothing recreates a missing one.
REQUIRED_FILES = (
    (EMPLOYEE_CSV, EMPLOYEE_HEADER),
    (PRODUCT_CSV, PRODUCT_HEADER),
    (WORK_ORDER_CSV, WORK_ORDER_HEADER),
    (BATTERY_UNIT_CSV, BATTERY_UNIT_HEADER),
    (BS_RESULT_CSV, BS_RESULT_HEADER),
)

# After a failed connection, skip further attempts for this long: without it, an
# unreachable database makes every read/write stall for the full connect timeout.
OFFLINE_BACKOFF = 5

# psycopg2 raises these when the link itself is the problem, so a later retry can succeed.
# Every other failure - wrong column, constraint violation, missing permission - would keep
# failing forever, and must not be mistaken for "the database is unreachable".
TRANSIENT_ERRORS = tuple(
    error for error in (getattr(psycopg2, name, None)
                        for name in ('OperationalError', 'InterfaceError'))
    if error is not None
) or (ConnectionError, OSError)


def _csv_path(name):
    return os.path.join(data_dir(), name)


def missing_files():
    """Return the names of the required local CSVs that are absent."""
    return [name for name, _ in REQUIRED_FILES if not os.path.exists(_csv_path(name))]


def _read_csv(name, header):
    """Read a CSV into a list of dicts; [] when the file is missing or unreadable."""
    try:
        with open(_csv_path(name), 'r', newline='', encoding='utf-8') as f:
            return [dict(row) for row in csv.DictReader(f)]
    except (OSError, csv.Error):
        return []


def _write_csv_atomic(name, header, rows):
    """Rewrite a CSV through a temp file plus an atomic replace."""
    path = _csv_path(name)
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


def _append_csv(name, header, row):
    """Append a single row, writing the header when the file is new."""
    path = _csv_path(name)
    is_new = not os.path.exists(path)
    with open(path, 'a', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=header)
        if is_new:
            writer.writeheader()
        writer.writerow({key: row.get(key, '') for key in header})


def _to_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _to_float(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _to_bool(value, default=False):
    """Parse a CSV flag; blank or unrecognised values fall back to `default`."""
    text = str(value).strip().lower()
    if text in ('true', 't', '1', 'yes'):
        return True
    if text in ('false', 'f', '0', 'no'):
        return False
    return default


def _join_cells(values):
    """Pack a per-cell measurement series into a single CSV field."""
    return CELL_SEPARATOR.join(str(value) for value in values)


def _parse_cells(text):
    """
    Unpack a CSV field written by _join_cells; None when it holds no usable values.
    Unreadable entries are dropped rather than raised, so one bad row cannot abort
    the whole upload cycle.
    """
    if not text:
        return None
    values = [_to_float(value) for value in str(text).split(CELL_SEPARATOR)]
    values = [value for value in values if value is not None]
    return values or None


def _product_dict(product_id, values):
    """Map a product row (dict keyed by PRODUCT_HEADER) to the dict the UI expects."""
    def num(key):
        return _to_float(values.get(key), 0.0)

    return {
        'part_id': product_id,
        'cell_count': _to_int(values.get('cell_count')),
        'voltage_upper': num('voltage_upper_limit'),
        'voltage_lower': num('voltage_lower_limit'),
        'resistance_upper': num('resistance_upper_limit'),
        'resistance_lower': num('resistance_lower_limit'),
        'duration': num('holding_duration'),
        'voltage_range_threshold': num('voltage_range_threshold'),
        'resistance_range_threshold': num('resistance_range_threshold'),
    }


class OfflineStore:
    """Offline-first access layer: PostgreSQL when reachable, local CSVs otherwise."""

    def __init__(self, db_config, offline_backoff=OFFLINE_BACKOFF):
        self.db_config = db_config
        self.offline_backoff = offline_backoff
        self._offline_until = 0.0
        # Permanent upload failures awaiting a log entry, and everything already reported.
        self._pending_alerts = []
        self._alerted = set()

    # ------------------------------ alerting -------------------------------
    def pop_alerts(self):
        """
        Return and clear the permanent failures recorded since the last call.
        """

        alerts, self._pending_alerts = self._pending_alerts, []
        return alerts

    def _note_permanent(self, detail):
        """
        Record a failure a retry cannot fix, once.

        Such a row stays in the queue and is retried every cycle; reporting it every time
        would bury the rest of the activity log, so each distinct detail is reported once.
        """

        if detail not in self._alerted:
            self._alerted.add(detail)
            self._pending_alerts.append(detail)

    def _note_row_failure(self, table, row, exc):
        """
        Record a failed upload unless it was only the connection that broke.
        """

        if isinstance(exc, TRANSIENT_ERRORS):
            return
        self._note_permanent(f"{table} row {row.get('id') or row.get('unit_id')}: "
                             f"{type(exc).__name__}: {exc}")

    # ------------------------------ connection ------------------------------
    def connect(self):
        """Return a new connection, or None when the database is unreachable."""
        if not self.db_config:
            return None
        # Skip reconnecting while a recent attempt is still known to have failed.
        if time.monotonic() < self._offline_until:
            return None
        try:
            conn = psycopg2.connect(connect_timeout=CONNECT_TIMEOUT, **self.db_config)
            self._offline_until = 0.0
            return conn
        except Exception:
            self._offline_until = time.monotonic() + self.offline_backoff
            return None

    def is_online(self):
        """Return True when a connection can be established right now."""
        conn = self.connect()
        if conn is None:
            return False
        conn.close()
        return True

    def has_cache(self):
        """True when the essential offline caches (employees, products) are present."""
        return (bool(_read_csv(EMPLOYEE_CSV, EMPLOYEE_HEADER))
                and bool(_read_csv(PRODUCT_CSV, PRODUCT_HEADER)))

    # --------------------------- cache sync (DB) ----------------------------
    def sync_cache(self):
        """Refresh the employee/product/work_order caches from the database."""
        conn = self.connect()
        if conn is None:
            return False
        try:
            cur = conn.cursor()
            self._sync_employees(cur)
            self._sync_products(cur)
            self._sync_work_orders(cur)
            cur.close()
            return True
        except Exception:
            return False
        finally:
            conn.close()

    def _sync_employees(self, cur):
        cur.execute('SELECT ' + ', '.join(EMPLOYEE_HEADER) + ' FROM employee')
        rows = [dict(zip(EMPLOYEE_HEADER, row)) for row in cur.fetchall()]
        _write_csv_atomic(EMPLOYEE_CSV, EMPLOYEE_HEADER, rows)

    def _sync_products(self, cur):
        cur.execute('SELECT ' + ', '.join(PRODUCT_HEADER) + ' FROM product')
        rows = [dict(zip(PRODUCT_HEADER, row)) for row in cur.fetchall()]
        _write_csv_atomic(PRODUCT_CSV, PRODUCT_HEADER, rows)

    def _sync_work_orders(self, cur):
        cur.execute('SELECT id, product_id, total, remaining, status FROM work_order')
        # Rows whose synced flag is FALSE carry a local decrement that is not uploaded
        # yet; keep their remaining count so the pending change is not lost. Anything
        # unreadable counts as synced, so a hand-edited file cannot push a stale count.
        local = {row['id']: row for row in _read_csv(WORK_ORDER_CSV, WORK_ORDER_HEADER)}
        rows = []
        for wo_id, product_id, total, remaining, status in cur.fetchall():
            existing = local.get(wo_id)
            if existing is not None and not _to_bool(existing.get('synced'), default=True):
                rows.append({'id': wo_id, 'product_id': product_id, 'total': total,
                             'remaining': existing.get('remaining', remaining),
                             'status': status, 'synced': 'FALSE'})
            else:
                rows.append({'id': wo_id, 'product_id': product_id, 'total': total,
                             'remaining': remaining, 'status': status, 'synced': 'TRUE'})
        _write_csv_atomic(WORK_ORDER_CSV, WORK_ORDER_HEADER, rows)

    # -------------------------------- reads --------------------------------
    def load_employees(self):
        """Return [(id, name)] for BS-enabled employees."""
        conn = self.connect()
        if conn is not None:
            try:
                cur = conn.cursor()
                cur.execute('SELECT id, name FROM employee WHERE bs_access = TRUE ORDER BY name')
                rows = cur.fetchall()
                cur.close()
                return rows
            finally:
                conn.close()
        return [(row.get('id'), row.get('name'))
                for row in _read_csv(EMPLOYEE_CSV, EMPLOYEE_HEADER)
                if _to_bool(row.get('bs_access'))]

    def load_work_orders(self):
        """Return [(id, remaining)] for work orders that still have stock."""
        conn = self.connect()
        if conn is not None:
            try:
                cur = conn.cursor()
                cur.execute('SELECT id, remaining FROM work_order WHERE remaining != 0')
                rows = cur.fetchall()
                cur.close()
                return rows
            finally:
                conn.close()
        return [(row.get('id'), _to_int(row.get('remaining')))
                for row in _read_csv(WORK_ORDER_CSV, WORK_ORDER_HEADER)
                if _to_int(row.get('remaining')) != 0]

    def get_work_order_product_id(self, wo_id):
        """Return the product id linked to a work order, or None."""
        conn = self.connect()
        if conn is not None:
            try:
                cur = conn.cursor()
                cur.execute('SELECT product_id FROM work_order WHERE id = %s', (wo_id,))
                row = cur.fetchone()
                cur.close()
                return row[0] if row else None
            finally:
                conn.close()
        for row in _read_csv(WORK_ORDER_CSV, WORK_ORDER_HEADER):
            if row.get('id') == wo_id:
                return row.get('product_id') or None
        return None

    def load_product(self, product_id):
        """Return the product parameter dict, or None."""
        conn = self.connect()
        if conn is not None:
            try:
                cur = conn.cursor()
                cur.execute('SELECT ' + ', '.join(PRODUCT_HEADER) + ' FROM product WHERE id = %s',
                            (product_id,))
                row = cur.fetchone()
                cur.close()
                if row is None:
                    return None
                return _product_dict(product_id, dict(zip(PRODUCT_HEADER, row)))
            finally:
                conn.close()
        for row in _read_csv(PRODUCT_CSV, PRODUCT_HEADER):
            if row.get('id') == product_id:
                return _product_dict(product_id, row)
        return None

    def get_remaining(self, wo_id):
        """Return the remaining quantity for a work order."""
        conn = self.connect()
        if conn is not None:
            try:
                cur = conn.cursor()
                cur.execute('SELECT remaining FROM work_order WHERE id = %s', (wo_id,))
                row = cur.fetchone()
                cur.close()
                return row[0] if row else 0
            finally:
                conn.close()
        for row in _read_csv(WORK_ORDER_CSV, WORK_ORDER_HEADER):
            if row.get('id') == wo_id:
                return _to_int(row.get('remaining'))
        return 0

    def unit_exists(self, serial_number):
        """Check for an existing battery unit (DB when online, local queue when offline)."""
        conn = self.connect()
        if conn is not None:
            try:
                cur = conn.cursor()
                cur.execute('SELECT 1 FROM battery_unit WHERE id = %s', (serial_number,))
                found = cur.fetchone() is not None
                cur.close()
                return found
            finally:
                conn.close()
        return any(row.get('id') == serial_number
                   for row in _read_csv(BATTERY_UNIT_CSV, BATTERY_UNIT_HEADER))

    # -------------------------------- writes -------------------------------
    def save_test(self, employee_id, wo_id, serial_number, produced_time,
                  v_cells, v_max, v_min, v_mean, v_range,
                  r_cells, r_max, r_min, r_mean, r_range):
        """
        Persist one completed test as a single transaction.
        v_cells / r_cells are the per-cell series (one value per cell).

        Returns (mode, detail):
          ('db', None)      the row is in the database
          ('queue', None)   buffered locally, the database was unreachable
          ('queue', detail) buffered locally, but the write failed for a permanent reason
                            (schema mismatch, constraint, permission) that a retry cannot
                            fix. The caller has to tell the operator; there is no point
                            waiting for the queue to drain on its own.
        """
        detail = None
        conn = self.connect()
        if conn is not None:
            try:
                cur = conn.cursor()
                # Re-running a test the server already committed must not write it twice
                # nor decrement the remaining count a second time.
                cur.execute('SELECT 1 FROM bs_result WHERE unit_id = %s', (serial_number,))
                if cur.fetchone() is not None:
                    cur.close()
                    return ('db', None)
                cur.execute('INSERT INTO battery_unit (id, wo_id) VALUES (%s, %s)',
                            (serial_number, wo_id))
                cur.execute(
                    'INSERT INTO bs_result ('
                    'employee_id, unit_id, produced_time, '
                    'voltage, voltage_max, voltage_min, voltage_mean, voltage_range, '
                    'resistance, resistance_max, resistance_min, resistance_mean, resistance_range'
                    ') VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)',
                    (employee_id, serial_number, produced_time,
                     v_cells, v_max, v_min, v_mean, v_range,
                     r_cells, r_max, r_min, r_mean, r_range))
                cur.execute('SELECT remaining FROM work_order WHERE id = %s', (wo_id,))
                row = cur.fetchone()
                if row is not None:
                    cur.execute('UPDATE work_order SET remaining = %s WHERE id = %s',
                                (max(0, _to_int(row[0]) - 1), wo_id))
                conn.commit()
                cur.close()
                return ('db', None)
            except Exception as exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                if not isinstance(exc, TRANSIENT_ERRORS):
                    detail = f"{type(exc).__name__}: {exc}"
            finally:
                conn.close()

        # Offline, or the online write failed: buffer it locally instead of losing it.
        self._queue_battery_unit(serial_number, wo_id)
        self._queue_bs_result(employee_id, serial_number, produced_time,
                              v_cells, v_max, v_min, v_mean, v_range,
                              r_cells, r_max, r_min, r_mean, r_range)
        self._decrement_local_remaining(wo_id)
        return ('queue', detail)

    def _queue_battery_unit(self, serial_number, wo_id):
        _append_csv(BATTERY_UNIT_CSV, BATTERY_UNIT_HEADER,
                    {'id': serial_number, 'wo_id': wo_id})

    def _queue_bs_result(self, employee_id, serial_number, produced_time,
                         v_cells, v_max, v_min, v_mean, v_range,
                         r_cells, r_max, r_min, r_mean, r_range):
        # voltage / resistance carry the per-cell series, packed into one field each.
        _append_csv(BS_RESULT_CSV, BS_RESULT_HEADER, {
            'employee_id': employee_id,
            'unit_id': serial_number,
            'produced_time': produced_time,
            'voltage': _join_cells(v_cells), 'voltage_max': v_max, 'voltage_min': v_min,
            'voltage_mean': v_mean, 'voltage_range': v_range,
            'resistance': _join_cells(r_cells), 'resistance_max': r_max, 'resistance_min': r_min,
            'resistance_mean': r_mean, 'resistance_range': r_range,
        })

    def _decrement_local_remaining(self, wo_id):
        rows = _read_csv(WORK_ORDER_CSV, WORK_ORDER_HEADER)
        for row in rows:
            if row.get('id') == wo_id:
                row['remaining'] = str(max(0, _to_int(row.get('remaining')) - 1))
                row['synced'] = 'FALSE'
                break
        _write_csv_atomic(WORK_ORDER_CSV, WORK_ORDER_HEADER, rows)

    # ---------------------------- upload queue ----------------------------
    def flush_queue(self):
        """
        Upload buffered rows in dependency order (battery_unit -> bs_result -> work_order).
        Rows upload successfully are removed from their CSV; failed rows stay for retry.
        Returns True when the database was reachable.
        """
        conn = self.connect()
        if conn is None:
            return False
        try:
            self._flush_battery_units(conn)
            self._flush_bs_results(conn)
            self._flush_work_orders(conn)
            return True
        finally:
            conn.close()

    def _flush_battery_units(self, conn):
        rows = _read_csv(BATTERY_UNIT_CSV, BATTERY_UNIT_HEADER)
        if not rows:
            return
        pending = []
        for row in rows:
            try:
                cur = conn.cursor()
                # ON CONFLICT keeps a retried row idempotent.
                cur.execute('INSERT INTO battery_unit (id, wo_id) VALUES (%s, %s) '
                            'ON CONFLICT (id) DO NOTHING',
                            (row.get('id'), row.get('wo_id') or None))
                conn.commit()
                cur.close()
            except Exception as exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                self._note_row_failure('battery_unit', row, exc)
                pending.append(row)
        if len(pending) != len(rows):
            _write_csv_atomic(BATTERY_UNIT_CSV, BATTERY_UNIT_HEADER, pending)

    def _flush_bs_results(self, conn):
        rows = _read_csv(BS_RESULT_CSV, BS_RESULT_HEADER)
        if not rows:
            return
        placeholders = ', '.join(['%s'] * len(BS_RESULT_HEADER))
        # unit_id is unique in bs_result, so a row the server already holds drains from the
        # queue instead of failing forever on the constraint.
        insert_sql = ('INSERT INTO bs_result (' + ', '.join(BS_RESULT_HEADER) + ') '
                      'VALUES (' + placeholders + ') ON CONFLICT (unit_id) DO NOTHING')
        pending = []
        for row in rows:
            # Build the values in header order: the cell series are unpacked back into
            # lists, the measurement columns into floats, the rest stay text.
            values = []
            for name in BS_RESULT_HEADER:
                if name in BS_RESULT_CELL_COLUMNS:
                    values.append(_parse_cells(row.get(name)))
                elif name in BS_RESULT_NUMERIC:
                    values.append(_to_float(row.get(name)))
                else:
                    values.append(row.get(name))
            try:
                cur = conn.cursor()
                cur.execute(insert_sql, values)
                conn.commit()
                cur.close()
            except Exception as exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                self._note_row_failure('bs_result', row, exc)
                pending.append(row)
        if len(pending) != len(rows):
            _write_csv_atomic(BS_RESULT_CSV, BS_RESULT_HEADER, pending)

    def _flush_work_orders(self, conn):
        rows = _read_csv(WORK_ORDER_CSV, WORK_ORDER_HEADER)
        if not rows:
            return
        changed = False
        for row in rows:
            if _to_bool(row.get('synced'), default=True):
                continue
            try:
                cur = conn.cursor()
                # Uploading the absolute value is idempotent: recurring retries write the same number.
                cur.execute('UPDATE work_order SET remaining = %s WHERE id = %s',
                            (_to_int(row.get('remaining')), row.get('id')))
                conn.commit()
                cur.close()
                row['synced'] = 'TRUE'
                changed = True
            except Exception as exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                self._note_row_failure('work_order', row, exc)
        if changed:
            _write_csv_atomic(WORK_ORDER_CSV, WORK_ORDER_HEADER, rows)
