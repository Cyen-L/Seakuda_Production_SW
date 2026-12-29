# database.py
"""PostgreSQL access for the polarity checker.

Opens short-lived connections to production_db for employee lookup, serial-number and work
order validation, and writing pc_result / pc_image rows. All station timestamps are written
in the station's local timezone so they line up with the other stations' results.
"""
import psycopg2

from config import load_config
from shared import battery_specs

# Bound how long an unreachable database can block the application.
CONNECT_TIMEOUT = 5

# The stations write local wall-clock timestamps and the columns are timestamptz,
# so the session has to be told which zone that is. The server itself runs on UTC,
# which would read '2026-10-07 11:21:23' as 11:21 UTC and put every reading eight
# hours away from when it was taken.
STATION_TIMEZONE = 'Asia/Kuala_Lumpur'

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
        options=f'-c timezone={STATION_TIMEZONE}'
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

def fetch_all_employees():
    """
    Every employee as (id, name, bs_access, pc_access, wd_access, active), ordered
    by name.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT id, name, bs_access, pc_access, wd_access, active '
                'FROM employee ORDER BY name;')
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows

def check_unit_exists(battery_id):
    """
    Check the item table for this battery serial.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT 1 FROM item WHERE serial = %s', (battery_id,))
    exists = cur.fetchone() is not None
    cur.close()
    conn.close()
    return exists

def fetch_unit_work_order(battery_id):
    """
    (model_id, model_name, status, cell_count, has_battery) of the battery's item, or
    None when the serial is unknown.

    The model comes back as an id *and* a name: the checker decides on the id (a name can
    be edited in the catalogue, an id cannot) and shows the name in its messages.
    cell_count comes from the spec shipped with the software
    (shared/data/battery_spec.json), because the limits are how the station tests rather
    than what the line built; has_battery says whether a battery goes into the work order's
    product at all - directly or, as with UPS, through a sub-assembly.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        'SELECT i.model_id, m.name, wo.status,'
        ' EXISTS (SELECT 1 FROM model_battery mb WHERE mb.model_id = wo.product_model_id)'
        ' FROM item i '
        'LEFT JOIN model m ON m.id = i.model_id '
        'LEFT JOIN work_order wo ON wo.id = i.work_order_id '
        'WHERE i.serial = %s',
        (battery_id,)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    if row is None:
        return None
    spec = battery_specs.spec_for(row[0])
    return (row[0], row[1], row[2], spec['cell_count'] if spec else None, row[3])

def check_unit_has_bs_result(battery_id):
    """
    Check that the battery already went through the BS station.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT 1 FROM bs_result WHERE battery_id = %s', (battery_id,))
    found = cur.fetchone() is not None
    cur.close()
    conn.close()
    return found

def check_unit_passed(battery_id):
    """
    Check if the battery already has a pc_result record.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT 1 FROM pc_result WHERE battery_id = %s', (battery_id,))
    passed = cur.fetchone() is not None
    cur.close()
    conn.close()
    return passed

def save_result(employee_id, battery_id, check_time, force_pass, image_bytes,
                revision_ver=None):
    """
    Insert a record into the pc_result table and its image into pc_image.

    Fields: employee_id, battery_id, produced_time, force_pass (boolean), revision_ver.
    force_pass: True when the operator forced the pass.
    image_bytes: JPEG bytes of the captured frame, or None when no image is
    available.
    revision_ver: the revision the check ran under, or None only for a row queued
    by a build that predates revision tracking.
    Both inserts share one transaction, so a row is never left without the image
    that belongs to it. Returns the id of the inserted pc_result row.
    """
    image = psycopg2.Binary(image_bytes) if image_bytes is not None else None
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            'INSERT INTO pc_result (employee_id, battery_id, produced_time, force_pass,'
            ' revision_ver) '
            'VALUES (%s, %s, %s, %s, %s) RETURNING id',
            (employee_id, battery_id, check_time, force_pass, revision_ver or None)
        )
        new_id = cur.fetchone()[0]
        cur.execute(
            'INSERT INTO pc_image (pc_result_id, image_bytes) VALUES (%s, %s)',
            (new_id, image)
        )
        conn.commit()
        cur.close()
    finally:
        # Closing without a commit rolls the whole transaction back.
        conn.close()
    return new_id