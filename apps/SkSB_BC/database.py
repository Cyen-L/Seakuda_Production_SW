# database.py
"""Reads the master data and writes one assembled unit as an item + composition."""

import psycopg2

from config import load_config
from serials import KIND_BATTERY, KIND_PART, KIND_PRODUCT, KINDS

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
    """{kind: {model id}} of the model catalogue, which the serial rules check.

    The catalogue is small and rarely changes, so the station reads it once and
    then accepts or refuses a scanned code without another round trip.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT kind, id FROM model')
        known = {kind: set() for kind in KINDS}
        for kind, model_id in cur.fetchall():
            known.setdefault(kind, set()).add(model_id)
        return known
    finally:
        conn.close()


def fetch_serial_rules():
    """(prefix_length, {kind: length}) from serial_rule, or (None, {}) when unset.

    The shape of a serial travels with the catalogue: every station reads the same
    numbers instead of each keeping its own copy. All rows carry the prefix length,
    because it is a property of the scheme rather than of a kind, so the first is as
    good as any.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT kind, prefix_length, length FROM serial_rule')
        rows = cur.fetchall()
        if not rows:
            return None, {}
        return rows[0][1], {kind: length for kind, _, length in rows}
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
    """(id, product_model_id, product_name) for the work orders that still accept units."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            'SELECT w.id, w.product_model_id, m.name FROM work_order w '
            'LEFT JOIN model m ON m.id = w.product_model_id '
            'WHERE w.status = ANY(%s) ORDER BY w.id',
            (list(OPEN_WORK_ORDER_STATUSES),))
        return cur.fetchall()
    finally:
        conn.close()


def fetch_product_bom(product_model_id):
    """The product's BOM: ({(kind, model_id): quantity}, {model_id: name}).

    What a product uses is a bom_line row, and a battery is a line like any other;
    there is no separate battery column to read. The component names travel with the
    lines so the operator sees "410025  PCBA (UPS)" rather than a bare id.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT m.kind, b.component_model_id, b.quantity, m.name '
                    'FROM bom_line b JOIN model m ON m.id = b.component_model_id '
                    'WHERE b.parent_model_id = %s', (product_model_id,))
        lines, names = {}, {}
        for kind, model, quantity, name in cur.fetchall():
            lines[(kind, model)] = quantity
            names[model] = name or ''
        # The product's own name as well: the BOM table's first row is the unit being built.
        cur.execute('SELECT name FROM model WHERE id = %s', (product_model_id,))
        row = cur.fetchone()
        if row is not None:
            names[product_model_id] = row[0] or ''
        return lines, names
    finally:
        conn.close()


def fetch_subassembly_products(product_model_id):
    """Every product model reachable through the BOM, including this one.

    Used to accept an intermediate product as the serial being assembled (some
    products have to be assembled more than once).
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            WITH RECURSIVE tree(child) AS (
                SELECT %s::varchar
              UNION
                SELECT b.component_model_id
                FROM tree t
                JOIN bom_line b ON b.parent_model_id = t.child
                JOIN model m ON m.id = b.component_model_id
                WHERE m.kind = %s
            )
            SELECT child FROM tree
        """, (product_model_id, KIND_PRODUCT))
        return {row[0] for row in cur.fetchall()}
    finally:
        conn.close()


def fetch_item_ids(serials):
    """{serial: item id} for the serials that are already registered as items."""
    if not serials:
        return {}
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT serial, id FROM item WHERE serial = ANY(%s)', (list(serials),))
        return {row[0]: row[1] for row in cur.fetchall()}
    finally:
        conn.close()


def component_status(serial):
    """(is this serial an item, is it fitted in a unit right now).

    Both facts in one round trip, because a scan needs both and each kind of component
    answers them differently:

      * a raw part has no item until it is first built into something, and a part taken out,
        repaired and fitted again keeps the same one - that is what composition.removed_at is
        for, so for a part only the second fact matters;
      * a battery is registered by BS and a sub-assembly by an earlier BC, so both have to
        exist before they can be built into anything;
      * and none of the three may be sitting in another unit at the same time. That is a live
        composition row, and the same thing the database refuses at save time through
        uq_composition_live - asking here is what turns it into a message at the scan.

    Asking only "does this serial exist" was the bug: a battery already built into another
    unit exists, so it was accepted, and the operator only found out when the save failed.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            'SELECT'
            '  EXISTS (SELECT 1 FROM item WHERE serial = %s),'
            '  EXISTS (SELECT 1 FROM item i'
            '            JOIN composition c ON c.component_item_id = i.id'
            '           WHERE i.serial = %s AND c.removed_at IS NULL)',
            (serial, serial))
        return cur.fetchone()
    finally:
        conn.close()


def find_unit(product_serial):
    """The components already fitted in this unit, or None when it is not one.

    A unit that already exists is one somebody has started - the application was closed
    mid-assembly, or it came back for repair - so the station shows what is in it and lets the
    operator carry on with what is missing. None means the serial is still free, which is the
    ordinary case of a new unit.

    Returns [(kind, model id, serial)] for the components with a live composition row.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT id FROM item WHERE serial = %s', (product_serial,))
        row = cur.fetchone()
        if row is None:
            return None
        cur.execute('SELECT m.kind, m.id, c.serial'
                    ' FROM composition co'
                    ' JOIN item c ON c.id = co.component_item_id'
                    ' JOIN model m ON m.id = c.model_id'
                    ' WHERE co.parent_item_id = %s AND co.removed_at IS NULL'
                    ' ORDER BY m.kind, m.id, c.serial', (row[0],))
        return [(kind, model, code) for kind, model, code in cur.fetchall()]
    finally:
        conn.close()


def save_assembly(employee_id, wo_id, product_model_id, product_serial, produced_time,
                  components):
    """Write one assembled unit in a single transaction.

    The unit becomes an item whose serial is the printed one, and every component
    becomes a composition row, so the whole assembly is one transaction and the
    unit is reachable by its serial straight away. An item is never assumed: the
    product gets a new one, and each component is linked to the item it already is.

    A unit whose serial is already an item is one this station started earlier, or one come
    back for repair: the components go on that same unit rather than a second one, and any
    component already fitted in it is left as it is - the operator carried it over from the
    table, not from a fresh scan.

    components: (kind, model, ref) triples - for a part, ref is the scanned barcode
    (the item is created here the first time the part is used); for a battery or a
    sub-assembly, ref is the item id the caller resolved, because those are made and
    registered by an earlier station.

    Returns the product item id.
    """
    conn = get_connection()
    try:
        with conn:                                  # one transaction
            with conn.cursor() as cur:
                cur.execute(
                    'INSERT INTO item (serial, model_id, work_order_id, registered_at,'
                    ' registered_by) VALUES (%s, %s, %s, %s, %s)'
                    ' ON CONFLICT (serial) DO NOTHING',
                    (product_serial, product_model_id, wo_id, produced_time, employee_id))
                cur.execute('SELECT id FROM item WHERE serial = %s', (product_serial,))
                product_item = cur.fetchone()[0]
                for kind, model, ref in components:
                    if kind == KIND_PART:
                        component_item = _item_id_for_part(cur, ref, model)
                    else:                           # a battery or a sub-assembly
                        component_item = ref
                    # A component already in the unit is skipped: one part cannot be in two
                    # units at once, and this is the same one coming round again.
                    cur.execute(
                        'INSERT INTO composition (parent_item_id, component_item_id,'
                        ' installed_at, installed_by) VALUES (%s, %s, %s, %s)'
                        ' ON CONFLICT (component_item_id) WHERE removed_at IS NULL'
                        ' DO NOTHING',
                        (product_item, component_item, produced_time, employee_id))
        return product_item
    finally:
        conn.close()


def _item_id_for_part(cur, part_serial, part_model_id):
    """The item of a raw part, created the first time that barcode is used.

    A part has no item until it is built into something. Using it again later (a
    part taken out, repaired and fitted into another product) finds the same item
    instead of making a second one, and composition keeps both installs.
    """
    cur.execute('SELECT id FROM item WHERE serial = %s', (part_serial,))
    row = cur.fetchone()
    if row is not None:
        return row[0]
    cur.execute('INSERT INTO item (serial, model_id) VALUES (%s, %s) RETURNING id',
                (part_serial, part_model_id))
    return cur.fetchone()[0]
