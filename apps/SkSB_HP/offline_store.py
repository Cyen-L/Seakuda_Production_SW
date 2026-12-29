"""Offline-first data layer for the HiPot station: a local CSV cache plus an upload queue.

The station has to be able to run and record a pass with the database unreachable,
so everything it needs lives in local CSVs under data/:

  employee.csv / model.csv / product_item.csv
      cache copies (database -> local). product_item.csv holds the serials of the
      finished products, so "this serial was built" can still be checked offline.
      The serial *shape* needs no cache: it is a constant in shared/serials.py.
  hp_result.csv / hp_detail.csv
      upload queues (local -> database), removed as they upload.

Reads use the database when reachable and fall back to the cache otherwise. A
finished pass goes straight to the database when it answers, and is queued
locally when it does not; store.py refreshes the cache and drains the queue on a
timer.

hp_result.csv holds one row per pass (who, which product, when, verdict);
hp_detail.csv holds one row per run, linked back to its header by
(product_serial, produced_time) - the same pair that is unique in hp_result. They
upload in that order, because a detail row needs its header's id.

Every pass also keeps a local archive copy in result/, one CSV per pass, named by
the product serial and the pass's timestamp - whether or not the database takes it.
The archive is never uploaded or removed.
"""
import csv
import os
import tempfile
import time

import psycopg2

import paths
import serials
from serials import KIND_PRODUCT
from config import CONFIG_FILE, revision, serial_settings
from shared import release

# The stations write local wall-clock timestamps and the columns are timestamptz,
# so the session has to be told which zone that is (the server runs on UTC).
STATION_TIMEZONE = 'Asia/Kuala_Lumpur'

# Seconds to wait for a TCP connection before treating the database as unreachable,
# and how long to skip further attempts after one fails (so an unreachable database
# does not stall every read/write for the full connect timeout).
CONNECT_TIMEOUT = 3
OFFLINE_BACKOFF = 5

# --- local CSV files ---
EMPLOYEE_CSV = 'employee.csv'
MODEL_CSV = 'model.csv'
PRODUCT_ITEM_CSV = 'product_item.csv'
HP_RESULT_CSV = 'hp_result.csv'
HP_DETAIL_CSV = 'hp_detail.csv'

# The employee row is cached whole, mirroring the table; the station only acts on
# hp_access and active.
EMPLOYEE_HEADER = ['id', 'name', 'bs_access', 'pc_access', 'wd_access', 'bc_access',
                   'ft_access', 'hp_access', 'active']
MODEL_HEADER = ['id', 'name', 'kind']
PRODUCT_ITEM_HEADER = ['serial']
HP_RESULT_HEADER = ['employee_id', 'product_serial', 'produced_time', 'pass',
                    'revision_ver']
# A run is linked to its header by (product_serial, produced_time); `step` is the
# run's ordinal, `test_kind` is ACW, DCW or GB, `set_value` the applied voltage (kV) or
# current (A), `high_limit` the limit the run was programmed with (mA or mΩ - from the
# station's programme, since the tester does not echo it), `measured_value` the
# leakage current (mA) or ground resistance (mΩ), `test_time` the run's duration in
# seconds.
HP_DETAIL_HEADER = ['product_serial', 'produced_time', 'step', 'test_kind',
                    'set_value', 'high_limit', 'measured_value', 'test_time', 'pass']
# The local archive copy in result/: each pass is one file, with the header's own
# fields repeated on every step row so a file can be read on its own.
ARCHIVE_HEADER = ['employee_id', 'product_serial', 'produced_time', 'revision_ver',
                  'overall_pass', 'step', 'test_kind', 'set_value', 'high_limit',
                  'measured_value', 'test_time', 'pass']

# psycopg2 raises these when the link itself is the problem, so a later retry can
# succeed. Every other failure - a constraint, a missing column, a permission - keeps
# failing, and must not be mistaken for "the database is unreachable".
TRANSIENT_ERRORS = tuple(
    error for error in (getattr(psycopg2, name, None)
                        for name in ('OperationalError', 'InterfaceError'))
    if error is not None
) or (ConnectionError, OSError)


def _csv_path(name):
    """Full path of one of the station's local CSV files under data/."""
    return str(paths.data_dir() / name)


def _read_csv(name, header):
    """Read a CSV into a list of dicts; [] when the file is missing or unreadable."""
    try:
        with open(_csv_path(name), 'r', newline='', encoding='utf-8') as f:
            return [dict(row) for row in csv.DictReader(f)]
    except (OSError, csv.Error):
        return []


def _write_csv_atomic(name, header, rows, folder=None):
    """Rewrite a CSV through a temp file plus an atomic replace."""
    folder = folder or paths.data_dir()
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(str(folder), name)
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


def _file_part(value):
    """A serial as a file name: without the characters Windows refuses."""
    text = str(value).strip()
    for char in '<>:"/\\|?*':
        text = text.replace(char, '_')
    return text or 'run'


def _name_stamp(value):
    """A pass timestamp as a file name wants it: '261015140000' (year cut to two)."""
    digits = ''.join(char for char in str(value) if char.isdigit())
    return digits[2:] or 'unknown'


def archive_result(employee_id, product_serial, produced_time, passed, steps,
                   revision_ver=''):
    """Write one pass as a file of its own under result/. Returns the path written."""
    folder = paths.result_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{_file_part(product_serial)}-{_name_stamp(produced_time)}"
    path = folder / f"{stem}.csv"
    suffix = 1
    while path.exists():
        suffix += 1
        path = folder / f"{stem}_{suffix}.csv"

    rows = []
    for ordinal, step in enumerate(steps, start=1):
        rows.append({
            'employee_id': employee_id or '',
            'product_serial': product_serial,
            'produced_time': produced_time,
            'revision_ver': revision_ver or '',
            'overall_pass': passed,
            'step': ordinal,
            'test_kind': step.kind,
            'set_value': _cell(step.set_value),
            'high_limit': _cell(step.high_limit),
            'measured_value': _cell(step.measured),
            'test_time': _cell(step.test_time),
            'pass': step.passed,
        })
    _write_csv_atomic(path.name, ARCHIVE_HEADER, rows, folder)
    return str(path)


def _append_csv(name, header, row):
    """Append a single row, writing the header when the file is new.

    A file an older version wrote keeps that version's header, and appending a row of
    the current shape to it would leave the file with rows of two widths - read back,
    the narrower ones would line up under the wrong columns. So a file whose header is
    not this one is rewritten first, its rows carried over with the new field blank.
    """
    path = _csv_path(name)
    if os.path.exists(path) and not _header_matches(path, header):
        _write_csv_atomic(name, header, _read_csv(name, header))
    is_new = not os.path.exists(path)
    with open(path, 'a', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=header)
        if is_new:
            writer.writeheader()
        writer.writerow({key: row.get(key, '') for key in header})


def _header_matches(path, header):
    """True when the file starts with exactly these column names."""
    try:
        with open(path, 'r', newline='', encoding='utf-8') as f:
            return next(csv.reader(f), None) == list(header)
    except (OSError, csv.Error):
        return False


def _to_int(value, default=0):
    """An int from a CSV field (accepting '9.0' too); `default` when blank or not a number."""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _to_float(value, default=None):
    """A float from a CSV field; `default` (usually None) when blank or not a number."""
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


def _cell(value):
    """A value as a CSV field: an absent number is written as an empty field."""
    return '' if value is None else value


class OfflineStore:
    """Offline-first access layer: PostgreSQL when reachable, local CSVs otherwise."""

    def __init__(self, db_config, offline_backoff=OFFLINE_BACKOFF):
        """db_config: the [database] settings ({} keeps the store permanently offline);
        offline_backoff: seconds to skip further connects after one fails."""
        self.db_config = db_config or {}
        self.offline_backoff = offline_backoff
        self._offline_until = 0.0
        # Permanent upload failures awaiting a log entry, and everything reported once.
        self._pending_alerts = []
        self._alerted = set()

    # ------------------------------ alerting -------------------------------
    def pop_alerts(self):
        """Return and clear the permanent failures recorded since the last call."""
        alerts, self._pending_alerts = self._pending_alerts, []
        return alerts

    def _note_permanent(self, detail):
        """Record a failure a retry cannot fix, once (it would otherwise repeat forever)."""
        if detail not in self._alerted:
            self._alerted.add(detail)
            self._pending_alerts.append(detail)

    def _note_row_failure(self, table, row, exc):
        """Record a failed upload unless it was only the connection that broke."""
        if isinstance(exc, TRANSIENT_ERRORS):
            return
        self._note_permanent(
            f"{table} row {row.get('product_serial') or row.get('serial') or '?'}: "
            f"{type(exc).__name__}: {exc}")

    # ------------------------------ connection ------------------------------
    def _kwargs(self):
        """psycopg2 connect arguments, with the session timezone set to the station's."""
        cfg = self.db_config
        return dict(host=cfg['host'], port=int(cfg['port']), dbname=cfg['dbname'],
                    user=cfg['user'], password=cfg['password'],
                    options=f'-c timezone={STATION_TIMEZONE}')

    def connect(self):
        """Return a new connection, or None when the database is unreachable."""
        if not self.db_config:
            return None
        if time.monotonic() < self._offline_until:
            return None
        try:
            conn = psycopg2.connect(connect_timeout=CONNECT_TIMEOUT, **self._kwargs())
            self._offline_until = 0.0
            return conn
        except Exception:
            self._offline_until = time.monotonic() + self.offline_backoff
            return None

    def is_online(self):
        """True when a connection can be established right now."""
        conn = self.connect()
        if conn is None:
            return False
        conn.close()
        return True

    # --------------------------- cache sync (DB) ----------------------------
    def sync_cache(self):
        """Refresh the employee / model / product caches. True when it ran."""
        conn = self.connect()
        if conn is None:
            return False
        try:
            cur = conn.cursor()
            self._sync_employees(cur)
            self._sync_models(cur)
            self._sync_product_items(cur)
            self._check_release(cur)
            cur.close()
            return True
        except Exception as exc:
            # A refresh can fail for a reason a retry never fixes (a renamed column
            # say); reporting that as "offline" hides it and leaves the cache stale.
            if not isinstance(exc, TRANSIENT_ERRORS):
                self._note_permanent(f'cache refresh failed: {type(exc).__name__}: {exc}')
            return False
        finally:
            conn.close()

    def _sync_employees(self, cur):
        """Rewrite employee.csv with the whole employee table (the offline cache)."""
        cur.execute('SELECT ' + ', '.join(EMPLOYEE_HEADER) + ' FROM employee')
        rows = [dict(zip(EMPLOYEE_HEADER, row)) for row in cur.fetchall()]
        _write_csv_atomic(EMPLOYEE_CSV, EMPLOYEE_HEADER, rows)

    def _sync_models(self, cur):
        """Rewrite model.csv with the whole model table (the offline cache)."""
        cur.execute('SELECT ' + ', '.join(MODEL_HEADER) + ' FROM model')
        rows = [dict(zip(MODEL_HEADER, row)) for row in cur.fetchall()]
        _write_csv_atomic(MODEL_CSV, MODEL_HEADER, rows)

    def _sync_product_items(self, cur):
        """Rewrite product_item.csv with every finished-product serial for the offline check."""
        # Only the finished products: those are what this station scans.
        cur.execute('SELECT i.serial FROM item i JOIN model m ON m.id = i.model_id'
                    ' WHERE m.kind = %s', (KIND_PRODUCT,))
        rows = [{'serial': row[0]} for row in cur.fetchall()]
        _write_csv_atomic(PRODUCT_ITEM_CSV, PRODUCT_ITEM_HEADER, rows)

    def _check_release(self, cur):
        """Report a settings/revision mismatch once, through the usual alert path.

        This station keeps running: the [hipot]/[ground] program is what it must have, and
        stopping the line over a paperwork gap costs more than the warning is worth.
        """
        message = release.check_ledger(cur, 'hp', revision(), CONFIG_FILE)
        if message:
            self._note_permanent(message)

    # -------------------------------- reads --------------------------------
    def load_employees(self):
        """[(id, name)] for the hp_access employees who are still active."""
        conn = self.connect()
        if conn is not None:
            try:
                cur = conn.cursor()
                cur.execute('SELECT id, name FROM employee '
                            'WHERE hp_access = TRUE AND active = TRUE ORDER BY name')
                rows = cur.fetchall()
                cur.close()
                return rows
            finally:
                conn.close()
        # An unreadable active flag counts as active: only an explicit FALSE disables.
        return [(row.get('id'), row.get('name'))
                for row in _read_csv(EMPLOYEE_CSV, EMPLOYEE_HEADER)
                if _to_bool(row.get('hp_access')) and _to_bool(row.get('active'), default=True)]

    def serial_rules(self):
        """(prefix_length, {kind: length}) for the line - see shared/serials.py.

        The shared rule with this station's [serial] pins laid over it; a pin of 0
        (or a missing key) leaves the shared length alone.
        """
        return serials.line_rules(serial_settings())

    def known_models(self):
        """{kind: {model id}} from the cache, which a scanned code's prefix is checked against."""
        known = {}
        for row in _read_csv(MODEL_CSV, MODEL_HEADER):
            kind = (row.get('kind') or '').strip()
            model_id = (row.get('id') or '').strip()
            if kind and model_id:
                known.setdefault(kind, set()).add(model_id)
        return known

    def product_exists(self, serial):
        """True/False when it can be told; None when offline and the cache is not filled.

        Online the database answers. Offline the cached product list answers, but only
        once it has been synced at least once - a station whose cache is not there yet
        says so (None) rather than pretending the serial is fine.
        """
        conn = self.connect()
        if conn is not None:
            try:
                cur = conn.cursor()
                cur.execute('SELECT 1 FROM item WHERE serial = %s', (serial,))
                found = cur.fetchone() is not None
                cur.close()
                return found
            finally:
                conn.close()
        if not os.path.exists(_csv_path(PRODUCT_ITEM_CSV)):
            return None
        return any(row.get('serial') == serial
                   for row in _read_csv(PRODUCT_ITEM_CSV, PRODUCT_ITEM_HEADER))

    # -------------------------------- writes -------------------------------
    def save_result(self, employee_id, product_serial, produced_time, passed, steps):
        """Persist one pass (header + one detail row per run) as a single transaction.

        steps: StepOutcome-like rows with attributes kind, step, measured, passed.

        Returns (mode, detail):
          ('db', None)      the rows are in the database
          ('db', detail)    in the database, but the local archive copy failed
          ('queue', None)   buffered locally, the database was unreachable
          ('queue', detail) buffered locally, but the write failed for a permanent
                            reason (schema mismatch, constraint, permission) a retry
                            cannot fix; the caller has to tell the operator.

        Whether online or offline, the pass is also written to result/ as a local
        archive copy (see archive_result).
        """
        detail = None
        # Read once, so the row and its queued copy name the same revision even if
        # config.ini is edited while the station sits on the offline path.
        revision_ver = revision()
        archive_error = None
        try:
            archive_result(employee_id, product_serial, produced_time, passed, steps,
                           revision_ver)
        except Exception as exc:
            archive_error = f'local archive failed: {type(exc).__name__}: {exc}'
        conn = self.connect()
        if conn is not None:
            try:
                with conn:                          # one transaction
                    with conn.cursor() as cur:
                        cur.execute(
                            'INSERT INTO hp_result (employee_id, product_serial,'
                            ' produced_time, pass, revision_ver)'
                            ' VALUES (%s, %s, %s, %s, %s)'
                            ' ON CONFLICT (product_serial, produced_time) DO NOTHING'
                            ' RETURNING id',
                            (employee_id, product_serial, produced_time, passed,
                             revision_ver or None))
                        row = cur.fetchone()
                        if row is None:             # already there - re-running is idempotent
                            cur.execute(
                                'SELECT id FROM hp_result WHERE product_serial = %s'
                                ' AND produced_time = %s', (product_serial, produced_time))
                            row = cur.fetchone()
                        result_id = row[0]
                        for ordinal, step in enumerate(steps, start=1):
                            cur.execute(
                                'INSERT INTO hp_detail (hp_result_id, step, test_kind,'
                                ' set_value, high_limit, measured_value, test_time, pass)'
                                ' VALUES (%s, %s, %s, %s, %s, %s, %s, %s)'
                                ' ON CONFLICT (hp_result_id, step) DO NOTHING',
                                (result_id, ordinal, step.kind, step.set_value,
                                 step.high_limit, step.measured, step.test_time,
                                 step.passed))
                return ('db', archive_error)
            except Exception as exc:
                if not isinstance(exc, TRANSIENT_ERRORS):
                    detail = f'{type(exc).__name__}: {exc}'
            finally:
                conn.close()

        # Offline, or the online write failed: buffer it locally instead of losing it.
        self._queue_result(employee_id, product_serial, produced_time, passed, steps,
                           revision_ver)
        detail = '; '.join(part for part in (detail, archive_error) if part) or None
        return ('queue', detail)

    def _queue_result(self, employee_id, product_serial, produced_time, passed, steps,
                      revision_ver=''):
        """Append a pass to hp_result.csv and each of its runs to hp_detail.csv so the
        upload queue can replay them once the database is reachable again."""
        _append_csv(HP_RESULT_CSV, HP_RESULT_HEADER, {
            'employee_id': employee_id or '',
            'product_serial': product_serial,
            'produced_time': produced_time,
            'pass': passed,
            'revision_ver': revision_ver,
        })
        for ordinal, step in enumerate(steps, start=1):
            _append_csv(HP_DETAIL_CSV, HP_DETAIL_HEADER, {
                'product_serial': product_serial,
                'produced_time': produced_time,
                'step': ordinal,
                'test_kind': step.kind,
                'set_value': _cell(step.set_value),
                'high_limit': _cell(step.high_limit),
                'measured_value': _cell(step.measured),
                'test_time': _cell(step.test_time),
                'pass': step.passed,
            })

    # ---------------------------- upload queue ----------------------------
    def flush_queue(self):
        """Upload buffered rows (headers, then their details).

        Rows that upload are removed from their CSV; rows that fail stay for the next
        round. Returns True when the database was reachable.
        """
        conn = self.connect()
        if conn is None:
            return False
        try:
            self._flush_results(conn)
            self._flush_details(conn)
            return True
        finally:
            conn.close()

    def _flush_results(self, conn):
        """Upload queued hp_result headers; uploaded rows leave the CSV, failed rows stay."""
        rows = _read_csv(HP_RESULT_CSV, HP_RESULT_HEADER)
        if not rows:
            return
        pending = []
        for row in rows:
            try:
                cur = conn.cursor()
                # (product_serial, produced_time) is unique, so a row the server already
                # holds drains from the queue instead of failing forever on the constraint.
                cur.execute(
                    'INSERT INTO hp_result (employee_id, product_serial, produced_time, pass,'
                    ' revision_ver)'
                    ' VALUES (%s, %s, %s, %s, %s)'
                    ' ON CONFLICT (product_serial, produced_time) DO NOTHING',
                    (row.get('employee_id') or None, row.get('product_serial'),
                     row.get('produced_time'), _to_bool(row.get('pass')),
                     row.get('revision_ver') or None))
                conn.commit()
                cur.close()
            except Exception as exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                self._note_row_failure('hp_result', row, exc)
                pending.append(row)
        if len(pending) != len(rows):
            _write_csv_atomic(HP_RESULT_CSV, HP_RESULT_HEADER, pending)

    def _flush_details(self, conn):
        """Upload queued hp_detail rows after their header exists (looked up by
        product_serial + produced_time); rows whose header is still missing stay queued."""
        rows = _read_csv(HP_DETAIL_CSV, HP_DETAIL_HEADER)
        if not rows:
            return
        pending = []
        for row in rows:
            try:
                cur = conn.cursor()
                cur.execute('SELECT id FROM hp_result WHERE product_serial = %s'
                            ' AND produced_time = %s',
                            (row.get('product_serial'), row.get('produced_time')))
                found = cur.fetchone()
                if found is None:
                    # Its header has not uploaded yet; try again next round.
                    cur.close()
                    pending.append(row)
                    continue
                cur.execute(
                    'INSERT INTO hp_detail (hp_result_id, step, test_kind, set_value,'
                    ' high_limit, measured_value, test_time, pass)'
                    ' VALUES (%s, %s, %s, %s, %s, %s, %s, %s)'
                    ' ON CONFLICT (hp_result_id, step) DO NOTHING',
                    (found[0], _to_int(row.get('step')), row.get('test_kind'),
                     _to_float(row.get('set_value')), _to_float(row.get('high_limit')),
                     _to_float(row.get('measured_value')),
                     _to_float(row.get('test_time')), _to_bool(row.get('pass'))))
                conn.commit()
                cur.close()
            except Exception as exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                self._note_row_failure('hp_detail', row, exc)
                pending.append(row)
        if len(pending) != len(rows):
            _write_csv_atomic(HP_DETAIL_CSV, HP_DETAIL_HEADER, pending)
