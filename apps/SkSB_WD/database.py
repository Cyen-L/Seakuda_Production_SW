# database.py
"""Reads the master data and writes the welding results to PostgreSQL."""
import pandas as pd
import psycopg2
from psycopg2.extras import execute_values

import config

# Connection trouble, as opposed to data that was rejected. The scanner keeps the
# export file in place for these, so the next start retries it.
TRANSIENT_DB_ERRORS = (psycopg2.OperationalError, psycopg2.InterfaceError)

# The stations write local wall-clock timestamps and the columns are timestamptz,
# so the session has to be told which zone that is. The server itself runs on UTC,
# which would read '2026-10-07 11:21:23' as 11:21 UTC and put every reading eight
# hours away from when it was taken. This matters most here: the welding times
# come out of an export that carries no offset at all.
STATION_TIMEZONE = 'Asia/Kuala_Lumpur'

WD_DETAIL_COLUMNS = (
    'wd_result_id, wd_num, welding_location, x_coordinate, y_coordinate, z_coordinate,'
    ' r_coordinate, welding_time, data_type, standard_number, power_code,'
    ' peak_current_ka, average_current_ka, peak_voltage_v, average_voltage_v,'
    ' power_kw, resistance_mo, pressure_1_n, pressure_2_n, result'
)


def build_pg_dsn(cfg):
    """[PostgreSQL] section -> arguments for psycopg2.connect."""
    return dict(
        host=cfg.get('PostgreSQL', 'host', fallback='127.0.0.1'),
        port=cfg.getint('PostgreSQL', 'port', fallback=5432),
        user=cfg.get('PostgreSQL', 'user', fallback='seakuda'),
        password=cfg.get('PostgreSQL', 'password', fallback=''),
        dbname=cfg.get('PostgreSQL', 'database', fallback='production_db'),
        connect_timeout=5,
        options=f'-c timezone={STATION_TIMEZONE}',
    )


def fetch_employees(cfg):
    """Load the employee list from PostgreSQL, returns [(id, name), ...].

    The optional [PostgreSQL] employee_filter is appended as a WHERE clause so a
    station only lists the employees allowed to work there. This tool is the
    welding station, so it filters on wd_access.
    """
    table = cfg.get('PostgreSQL', 'employee_table', fallback='employee')
    id_col = cfg.get('PostgreSQL', 'employee_id_column', fallback='id')
    name_col = cfg.get('PostgreSQL', 'employee_name_column', fallback='name')
    where = cfg.get('PostgreSQL', 'employee_filter', fallback='').strip()

    sql = f'SELECT {id_col}, {name_col} FROM {table}'
    if where:
        sql += f' WHERE {where}'
    sql += f' ORDER BY {id_col}'

    conn = psycopg2.connect(**build_pg_dsn(cfg))
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            return [(row[0], row[1]) for row in cur.fetchall()]
    finally:
        conn.close()


def employee_status(cfg, employee_id):
    """'ok' | 'unknown' | 'not_allowed' for an employee id, in one round trip.

    Same table and same employee_filter as the dropdown, so an id typed by hand
    cannot start a batch the dropdown would not have offered. wd_result.employee_id
    has a foreign key to employee, so an unknown id would fail the upload anyway -
    this turns that into a clear message before anything is attempted.
    """
    table = cfg.get('PostgreSQL', 'employee_table', fallback='employee')
    id_col = cfg.get('PostgreSQL', 'employee_id_column', fallback='id')
    where = cfg.get('PostgreSQL', 'employee_filter', fallback='').strip()
    allowed = f'({where})' if where else 'TRUE'

    conn = psycopg2.connect(**build_pg_dsn(cfg))
    try:
        with conn.cursor() as cur:
            cur.execute(f'SELECT {allowed} FROM {table} WHERE {id_col} = %s',
                        (employee_id,))
            row = cur.fetchone()
            if row is None:
                return 'unknown'
            return 'ok' if row[0] else 'not_allowed'
    finally:
        conn.close()


def fetch_battery_model_for_serial(cfg, serial):
    """Battery serial -> model name (item -> model).

    Returns None when the serial is not a known item. This name is the key that
    selects the product layout.
    """
    conn = psycopg2.connect(**build_pg_dsn(cfg))
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT m.name'
                ' FROM item i'
                ' JOIN model m ON m.id = i.model_id'
                ' WHERE i.serial = %s',
                (serial,),
            )
            row = cur.fetchone()
            return row[0] if row else None
    finally:
        conn.close()


def fetch_battery_models_for_serials(cfg, serials):
    """Battery serials -> {serial: model name}, in one round trip.

    Serials that are not a known item are simply absent from the result.
    """
    if not serials:
        return {}

    conn = psycopg2.connect(**build_pg_dsn(cfg))
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT i.serial, m.name'
                ' FROM item i'
                ' JOIN model m ON m.id = i.model_id'
                ' WHERE i.serial = ANY(%s)',
                (list(serials),),
            )
            return {row[0]: row[1] for row in cur.fetchall()}
    finally:
        conn.close()


def find_missing_station_results(cfg, serials, tables):
    """Return [(label, serial), ...] for serials with no record in the given table."""
    if not tables or not serials:
        return []

    missing = []
    conn = psycopg2.connect(**build_pg_dsn(cfg))
    try:
        with conn.cursor() as cur:
            for label, table in tables.items():
                cur.execute(f'SELECT DISTINCT battery_id FROM {table} WHERE battery_id = ANY(%s)',
                            (list(serials),))
                found = {row[0] for row in cur.fetchall()}
                missing.extend((label, s) for s in serials if s not in found)
    finally:
        conn.close()
    return missing


def find_already_passed(cfg, serials):
    """Return the battery ids that already have wd_result.pass = TRUE.

    Such a unit is finished and must not be welded again.
    """
    if not serials:
        return []

    conn = psycopg2.connect(**build_pg_dsn(cfg))
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT battery_id FROM wd_result'
                        ' WHERE pass AND battery_id = ANY(%s)',
                        (list(serials),))
            return sorted(row[0] for row in cur.fetchall())
    finally:
        conn.close()


class UnitAlreadyPassed(Exception):
    """The unit already has pass=TRUE in wd_result, so it is never overwritten."""


def find_work_orders_without_a_battery(cfg, serials):
    """Return the serials whose work order's product no battery goes into.

    The station's layouts are keyed by battery model and its job is welding one, so a
    unit whose work order is something else does not belong here. The battery may sit
    below the product rather than in it - UPS holds it inside its BUB.
    """
    if not serials:
        return []

    conn = psycopg2.connect(**build_pg_dsn(cfg))
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT i.serial FROM item i'
                ' JOIN work_order w ON w.id = i.work_order_id'
                ' WHERE i.serial = ANY(%s)'
                '   AND NOT EXISTS (SELECT 1 FROM model_battery mb'
                '                    WHERE mb.model_id = w.product_model_id)',
                (list(serials),))
            return sorted(row[0] for row in cur.fetchall())
    finally:
        conn.close()


def local_moment(timestamp):
    """A wall clock reading out of the export, as the moment it really happened.

    The export carries no timezone, and the welding machine keeps the station's
    clock, so what it reports is local time. Attaching the station's offset here is
    what makes welding_time and produced_time real instants: without it the naive
    value is stored as if it were UTC, and every timestamp this tool writes sits one
    offset away from the ones the other stations write with CURRENT_TIMESTAMP.
    """
    return timestamp.to_pydatetime().astimezone()


def _write_unit(conn, battery_id, part, welding_time, employee_id, expected, revision_ver):
    """Write one unit: one wd_result row plus all wd_detail rows, in its own transaction.

    battery_id is the serial number the operator entered; it is the value stored
    in wd_result.battery_id. expected is the set of welding numbers the unit has to
    report, or None when the layout is unknown. Returns whether the unit passed.
    """
    all_ok = bool((part['Result'].astype(str) == 'OK').all())
    # The set, not the row count: a missing position with a duplicated one elsewhere
    # keeps the count right, so only the numbers themselves show it up.
    complete = expected is not None and set(part['Welding_Number']) == expected
    passed = all_ok and complete
    # When the unit started welding, i.e. the earliest welding time it reports
    produced_time = local_moment(welding_time.loc[part.index].min())

    with conn:                                  # one transaction per unit
        with conn.cursor() as cur:
            cur.execute('SELECT pass FROM wd_result WHERE battery_id = %s', (battery_id,))
            row = cur.fetchone()
            if row is not None and row[0]:
                raise UnitAlreadyPassed('already pass=TRUE')

            cur.execute(
                'INSERT INTO wd_result (battery_id, employee_id, produced_time, pass,'
                ' revision_ver)'
                ' VALUES (%s, %s, %s, %s, %s)'
                ' ON CONFLICT (battery_id) DO UPDATE SET'
                '   employee_id = EXCLUDED.employee_id,'
                '   produced_time = EXCLUDED.produced_time,'
                '   pass = EXCLUDED.pass,'
                '   revision_ver = EXCLUDED.revision_ver'
                ' RETURNING id',
                (battery_id, employee_id, produced_time, passed, revision_ver or None),
            )
            wd_result_id = cur.fetchone()[0]
            cur.execute('DELETE FROM wd_detail WHERE wd_result_id = %s', (wd_result_id,))

            # astype(object) converts numpy scalars to native Python types,
            # because psycopg2 cannot adapt numpy values
            clean = part.astype(object).where(pd.notna(part), None)
            rows = [
                (
                    wd_result_id,
                    str(r['Welding_Number']),
                    r['Welding_Location'],
                    r['X_Coordinate'], r['Y_Coordinate'], r['Z_Coordinate'], r['R_Coordinate'],
                    local_moment(welding_time.loc[idx]),
                    r['Data_Type'], r['Standard_Number'], r['Power_Code'],
                    r['Peak_Current_KA'], r['Average_Current_KA'],
                    r['Peak_Voltage_V'], r['Average_Voltage_V'], r['Power_KW'],
                    r['Resistance_mO'], r['Pressure_1_N'], r['Pressure_2_N'],
                    r['Result'],
                )
                for idx, r in clean.iterrows()
            ]
            execute_values(cur, f'INSERT INTO wd_detail ({WD_DETAIL_COLUMNS}) VALUES %s', rows)

    return passed


def upload_to_db(df, cfg, expected_numbers):
    """
    Write the processed rows to wd_result / wd_detail, one transaction per unit.

    expected_numbers: {battery_id: set of welding numbers that unit has to report}
                      (see welding.expected_welding_numbers)
    Returns ([(battery_id, passed), ...] written, [(battery_id, reason), ...]).
    Every row carries a welding number by the time it gets here: welding.process_frame
    refuses a file in which any row or any pack is off, so a row without a number would
    be a bug and is reported as one instead of being dropped in silence.
    """
    unnumbered = df['Welding_Number'].isna()
    if unnumbered.any():
        raise ValueError(f'{int(unnumbered.sum())} row(s) reached the database without a '
                         f'welding number, which welding.process_frame should have refused')

    welding_time = pd.to_datetime(df['Welding_Time'],
                                  format='%Y-%m-%d_%H:%M:%S', errors='coerce')
    if welding_time.isna().any():
        bad = list(df.loc[welding_time.isna(), 'Welding_Time'].astype(str).unique()[:3])
        raise ValueError(f'Welding_Time could not be parsed, for example: {bad}')

    employee_id = str(df['EmployeeID'].iloc[0])
    # One read for the whole upload: every unit in one export was welded by the same
    # build, and a config edit landing mid-upload must not split a file across revisions.
    revision_ver = config.revision(cfg)

    written, problems = [], []
    conn = psycopg2.connect(**build_pg_dsn(cfg))
    try:
        # Model_Number holds the battery id of each unit at this point
        for battery_id, part in df.groupby('Model_Number', sort=False):
            battery_id = str(battery_id)
            try:
                passed = _write_unit(conn, battery_id, part, welding_time,
                                     employee_id, expected_numbers.get(battery_id),
                                     revision_ver)
            except UnitAlreadyPassed as e:
                conn.rollback()
                problems.append((battery_id, str(e)))
            except TRANSIENT_DB_ERRORS:
                raise                            # connection trouble: let the caller retry
            except Exception as e:
                conn.rollback()
                problems.append((battery_id, f'{type(e).__name__}: {e}'))
            else:
                written.append((battery_id, passed))
    finally:
        conn.close()

    return written, problems
