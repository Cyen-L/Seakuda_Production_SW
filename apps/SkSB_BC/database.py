# database.py
"""Reads the master data and writes one assembled unit to PostgreSQL."""
import psycopg2

from config import load_config
from serials import CATALOGUES, KIND_BATTERY, KIND_PART, KIND_PRODUCT

# Bound how long an unreachable database can block the application.
CONNECT_TIMEOUT = 5

# The stations write local wall-clock timestamps and the columns are timestamptz,
# so the session has to be told which zone that is. The server itself runs on UTC,
# which would read '2026-10-07 11:21:23' as 11:21 UTC and put every reading eight
# hours away from when it was taken.
STATION_TIMEZONE = 'Asia/Kuala_Lumpur'

# Work orders that still accept new units.
OPEN_WORK_ORDER_STATUSES = ('PENDING', 'PROCESSING')


def get_connection(timeout=CONNECT_TIMEOUT):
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
    """True for trouble with the link itself (retryable), not SQL or permission."""
    return isinstance(exc, (psycopg2.OperationalError, psycopg2.InterfaceError))


def fetch_known_models():
    """{kind: {model id}} of the id catalogues the serial rules check against.

    These catalogues are small and rarely change, so the station reads them once
    and then accepts or refuses a scanned code without another round trip.
    """
    ids = ' UNION ALL '.join(f"SELECT '{kind}' AS kind, id FROM \"{table}\""
                             for kind, table in CATALOGUES.items())
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(ids)
        known = {kind: set() for kind in CATALOGUES}
        for kind, model_id in cur.fetchall():
            known[kind].add(model_id)
        return known
    finally:
        conn.close()


def fetch_all_employees():
    """(id, name, bc_access, active) for every employee, ordered by name."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT id, name, bc_access, active FROM employee ORDER BY name')
        return cur.fetchall()
    finally:
        conn.close()


def fetch_open_work_orders():
    """(id, product_id, product_name) for the work orders that still accept units."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            'SELECT w.id, w.product_id, p.name FROM work_order w '
            'LEFT JOIN product p ON p.id = w.product_id '
            'WHERE w.status = ANY(%s) ORDER BY w.id',
            (list(OPEN_WORK_ORDER_STATUSES),))
        return cur.fetchall()
    finally:
        conn.close()


def fetch_product_bom(product_id):
    """The product's BOM: {part_id: qty}, {child_product_id: qty} and its battery model.

    The battery is not a BOM line (it is given by product.battery_model_id), but the
    station treats it as one more line to scan, so it travels with the same answer.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT part_id, quantity FROM product_part WHERE product_id = %s',
                    (product_id,))
        parts = {row[0]: row[1] for row in cur.fetchall()}
        cur.execute('SELECT child_product_id, quantity FROM product_subassembly '
                    'WHERE parent_product_id = %s', (product_id,))
        units = {row[0]: row[1] for row in cur.fetchall()}
        cur.execute('SELECT battery_model_id FROM product WHERE id = %s', (product_id,))
        row = cur.fetchone()
        return {'parts': parts, 'units': units,
                'battery': row[0] if row else None}
    finally:
        conn.close()


def fetch_subassembly_products(product_id):
    """Every product reachable from product_id through product_subassembly,
    including product_id itself. Used to accept an intermediate product as the
    serial being assembled (some products have to be assembled more than once)."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            WITH RECURSIVE tree(child) AS (
                SELECT %s::varchar
              UNION
                SELECT ps.child_product_id
                FROM product_subassembly ps
                JOIN tree t ON ps.parent_product_id = t.child
            )
            SELECT child FROM tree
        """, (product_id,))
        return {row[0] for row in cur.fetchall()}
    finally:
        conn.close()


def fetch_unit_ids(serials):
    """{product_serial: product_unit_id} for the assembled units among `serials`."""
    if not serials:
        return {}
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT product_serial, product_unit_id FROM bc_assembly '
                    'WHERE product_serial = ANY(%s)', (list(serials),))
        return {row[0]: row[1] for row in cur.fetchall()}
    finally:
        conn.close()


def serial_in_use(product_serial):
    """True when an assembled unit already carries this serial."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT 1 FROM bc_assembly WHERE product_serial = %s', (product_serial,))
        return cur.fetchone() is not None
    finally:
        conn.close()


def battery_registered(battery_serial):
    """True when the battery already has a unit row (BS registers it, not BC).

    product_unit.battery_id is unique: a battery belongs to exactly one unit, and
    the row is created by the BS station when the battery is tested.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT 1 FROM product_unit WHERE battery_id = %s', (battery_serial,))
        return cur.fetchone() is not None
    finally:
        conn.close()


def save_assembly(employee_id, wo_id, product_serial, produced_time, components):
    """Write one assembled unit in a single transaction.

    components: (kind, model, ref) triples - (KIND_PART, part_id, part_serial) for a
    raw component, (KIND_PRODUCT, product_id, child_unit_id) for a sub-assembly, and
    (KIND_BATTERY, battery_model_id, battery_serial) for the battery.

    The printed serial is attached to the unit row with bc_assembly. Returns that
    product_unit id.
    """
    battery_serial = next((ref for kind, _, ref in components if kind == KIND_BATTERY), None)
    conn = get_connection()
    try:
        with conn:                                  # one transaction
            with conn.cursor() as cur:
                unit_id = _unit_id_for(cur, wo_id, battery_serial)
                cur.execute(
                    'INSERT INTO bc_assembly (product_serial, product_unit_id, employee_id, created_at)'
                    ' VALUES (%s, %s, %s, %s)',
                    (product_serial, unit_id, employee_id, produced_time))
                for kind, model, ref in components:
                    if kind == KIND_PART:
                        cur.execute(
                            'INSERT INTO part_unit (id, product_unit_id, part_id)'
                            ' VALUES (%s, %s, %s)',
                            (ref, unit_id, model))
                    elif kind == KIND_PRODUCT:
                        cur.execute(
                            'INSERT INTO unit_subassembly (parent_unit_id, child_unit_id)'
                            ' VALUES (%s, %s)',
                            (unit_id, ref))
                    # A battery is the unit row itself, chosen above; it adds no row.
        return unit_id
    finally:
        conn.close()


def _unit_id_for(cur, wo_id, battery_serial):
    """The unit row this assembly belongs to, created when there is not one yet.

    BS registers a battery in product_unit.battery_id before the battery goes into
    anything, so a product that holds a battery attaches to that row - BC only maps
    the printed serial onto it. A product without a battery has no row yet and gets
    a new one.
    """
    if battery_serial is None:
        cur.execute('INSERT INTO product_unit (wo_id) VALUES (%s) RETURNING id', (wo_id,))
        return cur.fetchone()[0]
    cur.execute('SELECT id FROM product_unit WHERE battery_id = %s', (battery_serial,))
    row = cur.fetchone()
    if row is None:
        raise ValueError(f'battery {battery_serial} has no unit in the database - run BS first')
    return row[0]
