# database.py
"""Reads the master data and writes one assembled unit to PostgreSQL."""
import psycopg2

from config import load_config

# Bound how long an unreachable database can block the application.
CONNECT_TIMEOUT = 5

# A serial is <model id><YYMM><running>, so its first MODEL_PREFIX_LEN characters
# are the model id (a product id for assembled units, a part id for raw parts).
MODEL_PREFIX_LEN = 6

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


def model_of(serial):
    """The model id a serial starts with."""
    return (serial or '')[:MODEL_PREFIX_LEN]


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


def product_exists(product_id):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT 1 FROM product WHERE id = %s', (product_id,))
        return cur.fetchone() is not None
    finally:
        conn.close()


def fetch_product_bom(product_id):
    """{'parts': {part_id: quantity}, 'units': {child_product_id: quantity}}."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT part_id, quantity FROM product_part WHERE product_id = %s',
                    (product_id,))
        parts = {row[0]: row[1] for row in cur.fetchall()}
        cur.execute('SELECT child_product_id, quantity FROM product_subassembly '
                    'WHERE parent_product_id = %s', (product_id,))
        units = {row[0]: row[1] for row in cur.fetchall()}
        return {'parts': parts, 'units': units}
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


def resolve_serial(serial):
    """A scanned code -> (kind, model, unit_id) describing what it is.

    The model is the serial's first 6 characters. When that names a product the
    code is a unit serial; for a sub-assembly the already-assembled unit id is
    returned (None when that unit is not in the database yet). When it names a
    part model the code is a raw part.
    """
    model = model_of(serial)
    conn = get_connection()
    try:
        cur = conn.cursor()
        if product_exists_with(cur, model):
            cur.execute('SELECT pu.id FROM bc_assembly ba '
                        'JOIN product_unit pu ON pu.id = ba.product_unit_id '
                        'WHERE ba.product_serial = %s', (serial,))
            row = cur.fetchone()
            return 'unit', model, (row[0] if row else None)
        cur.execute('SELECT 1 FROM part WHERE id = %s', (model,))
        if cur.fetchone() is not None:
            return 'part', model, None
        return None, None, None
    finally:
        conn.close()


def product_exists_with(cur, product_id):
    cur.execute('SELECT 1 FROM product WHERE id = %s', (product_id,))
    return cur.fetchone() is not None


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


def save_assembly(employee_id, wo_id, product_serial, produced_time, components):
    """Write one assembled unit in a single transaction.

    components: (kind, ref) pairs - ('part', part_serial) or ('unit', child_unit_id).
    Returns the new product_unit id.
    """
    conn = get_connection()
    try:
        with conn:                                  # one transaction
            with conn.cursor() as cur:
                cur.execute('INSERT INTO product_unit (wo_id) VALUES (%s) RETURNING id',
                            (wo_id,))
                unit_id = cur.fetchone()[0]
                cur.execute(
                    'INSERT INTO bc_assembly (product_serial, product_unit_id, employee_id, created_at)'
                    ' VALUES (%s, %s, %s, %s)',
                    (product_serial, unit_id, employee_id, produced_time))
                for kind, ref in components:
                    if kind == 'part':
                        cur.execute(
                            'INSERT INTO part_unit (id, product_unit_id, part_id)'
                            ' VALUES (%s, %s, %s)',
                            (ref, unit_id, model_of(ref)))
                    else:                           # sub-assembly
                        cur.execute(
                            'INSERT INTO unit_subassembly (parent_unit_id, child_unit_id)'
                            ' VALUES (%s, %s)',
                            (unit_id, ref))
        return unit_id
    finally:
        conn.close()
