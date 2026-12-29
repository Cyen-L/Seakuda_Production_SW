"""Every database access the Production DB Manager makes, in one place.

Holds the shared psycopg2 session (one connection for the whole window, see
_ReusedConnection), the generic table-editing helpers behind the Tables/Data pages,
and the dedicated read/write functions for the item/composition schema: the raw
model/bom/product tables, the Trace view, the Change Work Order and Delete Linked
Unit plans, and the per-station test result lookups. Functions here do not talk to
the user interface; the tabs call them and show the results.
"""
import psycopg2
import psycopg2.extensions
from config import load_config

# The stations write local wall-clock timestamps and the columns are timestamptz,
# so the session has to be told which zone that is. The server itself runs on UTC,
# which would read '2026-10-07 11:21:23' as 11:21 UTC and put every reading eight
# hours away from when it was taken. It also decides how a stored timestamp is
# shown here.
STATION_TIMEZONE = 'Asia/Kuala_Lumpur'

# The one session this window talks to the database through. Opening a session costs
# a TCP handshake and an authentication round trip, and one action (reading a page,
# opening a form) made half a dozen of them.
_connection = None


class _ReusedConnection:
    """A connection that stays open between calls.

    Every query function ends with conn.close(), which used to end the session. Here it
    ends the transaction instead: a read is rolled back (so the server is not left
    holding its locks) and a committed write is already committed. close() on a real
    connection would also silently roll back whatever a failing function left open,
    which is what the rollback here preserves.
    """

    def __init__(self, conn):
        """Wrap an open psycopg2 connection; it is owned by module-level `_connection`."""
        self._conn = conn

    def __getattr__(self, name):
        """Forward everything else (commit, rollback, cursor, info...) to the real connection."""
        return getattr(self._conn, name)

    def __enter__(self):
        """Enter the underlying connection's transaction context (commits on exit)."""
        return self._conn.__enter__()

    def __exit__(self, *exc_info):
        """Leave the underlying connection's transaction context (rolls back on error)."""
        return self._conn.__exit__(*exc_info)

    def close(self):
        """End the transaction if one is open; the session itself stays alive."""
        try:
            if self._conn.closed:
                return
            status = self._conn.info.transaction_status
            if status != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
                self._conn.rollback()
        except psycopg2.Error:
            pass


def _connect():
    """Open a new psycopg2 connection from config.ini, pinned to the station timezone."""
    cfg = load_config()
    return psycopg2.connect(
        host=cfg['host'],
        port=int(cfg['port']),
        dbname=cfg['dbname'],
        user=cfg['user'],
        password=cfg['password'],
        options=f'-c timezone={STATION_TIMEZONE}'
    )


def get_connection():
    """The shared session, re-opened when it has gone away (server restart, network drop)."""
    global _connection
    if _connection is not None and not _connection.closed:
        try:
            cur = _connection.cursor()
            cur.execute('SELECT 1')
            cur.close()
            _connection.rollback()
            return _ReusedConnection(_connection)
        except psycopg2.Error:
            try:
                _connection.close()
            except psycopg2.Error:
                pass
            _connection = None
    _connection = _connect()
    return _ReusedConnection(_connection)


def close_connection():
    """End the shared session; called when the window closes."""
    global _connection
    if _connection is not None and not _connection.closed:
        try:
            _connection.close()
        except psycopg2.Error:
            pass
    _connection = None

def escape_like(text):
    """Make text safe inside a LIKE/ILIKE pattern (a typed % or _ is a literal)."""
    return text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def search_table_page(table_name, columns, pk_cols, needle):
    """Locate the first row of a table whose cells contain `needle`.

    Returns {'row_number': n, 'key': {pk column: value}} with n counted from 1 in
    primary key order (the order the pages are sliced in), or None. Only the
    non-binary columns are compared: a bytea payload is not something anyone types.
    """
    if not pk_cols:
        return None
    text_cols = [col['name'] for col in columns if col['kind'] != 'binary']
    if not text_cols:
        return None
    order = ', '.join(f'"{name}"' for name in pk_cols)
    pk_select = ', '.join(f'"{name}"' for name in pk_cols)
    joined = " || ' ' || ".join(f'COALESCE("{name}"::text, \'\')' for name in text_cols)
    sql = (
        f'SELECT {pk_select}, rn FROM ('
        f'  SELECT {pk_select}, row_number() OVER (ORDER BY {order}) AS rn,'
        f'         ({joined} ILIKE %s) AS hit'
        f'    FROM "{table_name}"'
        f') matched WHERE hit ORDER BY rn LIMIT 1'
    )
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(sql, ('%' + escape_like(needle) + '%',))
        row = cur.fetchone()
        cur.close()
        if row is None:
            return None
        return {'row_number': row[-1], 'key': dict(zip(pk_cols, row[:-1]))}
    finally:
        conn.close()


def set_work_order_status(work_order_id, status):
    """Close a PROCESSING work order as COMPLETED or CANCELLED; returns rows changed.

    Only PROCESSING can be closed from the page button: reopening or moving another
    status stays a raw table edit, so a shortcut cannot quietly reopen a closed order.
    """
    if status not in ('COMPLETED', 'CANCELLED'):
        raise ValueError(f"{status} is not a status this action can set")
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("UPDATE work_order SET status = %s"
                    " WHERE id = %s AND status = 'PROCESSING'",
                    (status, work_order_id))
        affected = cur.rowcount
        conn.commit()
        cur.close()
        return affected
    finally:
        conn.close()


ITEM_CHANGE_SELECT = """
    SELECT i.id, i.serial, i.model_id, m.name, m.kind, i.work_order_id
    FROM item i
    JOIN model m ON m.id = i.model_id
    WHERE i.id = %s
"""

ITEM_CHANGE_TREE = """
    WITH RECURSIVE tree AS (
        SELECT %s::bigint AS id, 0 AS depth
        UNION ALL
        SELECT c.component_item_id, t.depth + 1
        FROM tree t
        JOIN composition c ON c.parent_item_id = t.id AND c.removed_at IS NULL
        WHERE t.depth < %s
    )
    SELECT i.id, i.serial, i.model_id, m.name, m.kind, i.work_order_id
    FROM tree t
    JOIN item i ON i.id = t.id
    JOIN model m ON m.id = i.model_id
    ORDER BY (i.id = %s) DESC, m.kind, i.serial
"""


def fetch_processing_work_orders():
    """(id, product model id, product name, status) for the open work orders only.

    The Change Work Order target list shows PROCESSING work orders only: a unit is
    moved to a work order the line is actually running.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT w.id, w.product_model_id, m.name, w.status
            FROM work_order w
            LEFT JOIN model m ON m.id = w.product_model_id
            WHERE w.status = 'PROCESSING'
            ORDER BY w.id
        """)
        return cur.fetchall()
    finally:
        conn.close()


def _change_plan(cur, item_id, lock=False):
    """The item and every live, non-part item under it, or a ValueError saying why not."""
    cur.execute(ITEM_CHANGE_SELECT + (' FOR UPDATE OF i' if lock else ''), (item_id,))
    row = cur.fetchone()
    if row is None:
        raise ValueError(f'item {item_id} does not exist')
    item = {'id': row[0], 'serial': row[1], 'model_id': row[2], 'model_name': row[3],
            'kind': row[4], 'work_order_id': row[5]}
    if item['kind'] == 'part':
        raise ValueError(f"{item['serial']} is a part: parts carry no work order")
    cur.execute(
        'SELECT pu.serial FROM composition co'
        ' JOIN item pu ON pu.id = co.parent_item_id'
        ' WHERE co.component_item_id = %s AND co.removed_at IS NULL LIMIT 1',
        (item_id,))
    parent = cur.fetchone()
    if parent is not None:
        raise ValueError(f"{item['serial']} is fitted in {parent[0]}; "
                         f"change that unit's work order instead")
    cur.execute(ITEM_CHANGE_TREE, (item_id, WORK_ORDER_DEPTH, item_id))
    targets = []
    seen = set()
    parts_untouched = 0
    for r in cur.fetchall():
        if r[0] in seen:
            continue
        seen.add(r[0])
        if r[4] == 'part':
            parts_untouched += 1
            continue
        targets.append({'id': r[0], 'serial': r[1], 'model_id': r[2],
                        'model_name': r[3], 'kind': r[4], 'work_order_id': r[5]})
    return {'item': item, 'targets': targets, 'parts_untouched': parts_untouched}


def preview_work_order_change(item_id):
    """What a Change Work Order would touch, without writing anything."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        plan = _change_plan(cur, item_id)
        cur.close()
        return plan
    finally:
        conn.close()


def change_work_order(item_id, new_work_order_id, operator):
    """Move a unit (and its fitted batteries/sub-assemblies) to another work order.

    One transaction: the unit row, its live non-part descendants and the check on the
    target work order all land together or not at all. Parts keep no work order,
    removed components keep the work order they were fitted under, and a component
    still fitted in a unit is refused here (move that unit instead).
    """
    operator = (operator or '').strip()
    if not operator:
        raise ValueError('an operator is required: it is written to the activity log')
    conn = get_connection()
    try:
        with conn:                      # commits on success, rolls back on any error
            with conn.cursor() as cur:
                plan = _change_plan(cur, item_id, lock=True)
                item = plan['item']
                if item['work_order_id'] == new_work_order_id:
                    raise ValueError(f"{item['serial']} is already in work order "
                                     f"{new_work_order_id}")
                cur.execute('SELECT product_model_id, status FROM work_order'
                            ' WHERE id = %s FOR SHARE', (new_work_order_id,))
                work_order = cur.fetchone()
                if work_order is None:
                    raise ValueError(f'work order {new_work_order_id} does not exist')
                product_model_id, status = work_order
                if status != 'PROCESSING':
                    raise ValueError(f'work order {new_work_order_id} is {status}; '
                                     f'only PROCESSING work orders can be chosen')
                if (item['kind'] == 'product' and product_model_id
                        and str(product_model_id) != str(item['model_id'])):
                    raise ValueError(f"{item['serial']} is model {item['model_id']}, "
                                     f"but work order {new_work_order_id} is for "
                                     f"{product_model_id}")
                ids = [target['id'] for target in plan['targets']]
                cur.execute(
                    'SELECT i.id, i.serial, m.kind, i.work_order_id'
                    ' FROM item i JOIN model m ON m.id = i.model_id'
                    ' WHERE i.id = ANY(%s::bigint[])'
                    ' ORDER BY (i.id = %s) DESC, i.id FOR UPDATE OF i',
                    (ids, item_id))
                rows = cur.fetchall()
                changed = [{'serial': row[1], 'kind': row[2], 'old_work_order': row[3]}
                           for row in rows if row[3] != new_work_order_id]
                update_ids = [row[0] for row in rows if row[3] != new_work_order_id]
                if update_ids:
                    cur.execute('UPDATE item SET work_order_id = %s'
                                ' WHERE id = ANY(%s::bigint[])',
                                (new_work_order_id, update_ids))
                old_work_order = next(
                    (row[3] for row in rows if row[0] == item_id),
                    item['work_order_id'])
        return {'item_id': item_id, 'serial': item['serial'],
                'old_work_order': old_work_order,
                'new_work_order': new_work_order_id,
                'changed': changed, 'operator': operator,
                'parts_untouched': plan['parts_untouched']}
    finally:
        conn.close()


def get_user_tables():
    """Retrieve a list of user-defined tables in the database, excluding system tables."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT tablename FROM pg_tables
        WHERE schemaname = 'public'
        AND tablename NOT LIKE 'pg_%'
        AND tablename NOT LIKE 'sql_%'
        -- the pre-item/composition tables, kept only so that migration can be undone;
        -- drop them and this line can go too.
        AND tablename NOT LIKE 'legacy%'
        -- the ops tables are Grafana's own metrics: they grow by themselves, they are not
        -- production records, and a tab each only buries the tables that are.
        AND tablename NOT IN ('ops_metrics', 'ops_os_metrics',
                              'ops_query_calls', 'ops_backup_health')
        ORDER BY tablename
    """)
    tables = [row[0] for row in cur.fetchall()]
    cur.close()
    conn.close()
    return tables

def get_table_columns(table_name):
    """Retrieve column information for a table, returning a list of (column_name, data_type) tuples."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_name = %s
        ORDER BY ordinal_position
    """, (table_name,))
    cols = cur.fetchall()
    cur.close()
    conn.close()
    return cols

def get_primary_keys(table_name):
    """Retrieve the primary key columns of a table, in constraint order.

    A key may span several columns (wd_detail is keyed by wd_result_id and wd_num),
    so anything that edits or deletes a single row has to use all of them.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT a.attname
        FROM   pg_index i
        JOIN   LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, position) ON TRUE
        JOIN   pg_attribute a ON a.attrelid = i.indrelid
                             AND a.attnum = k.attnum
        WHERE  i.indrelid = %s::regclass
        AND    i.indisprimary
        ORDER BY k.position
    """, (table_name,))
    cols = [row[0] for row in cur.fetchall()]
    cur.close()
    conn.close()
    return cols

def get_column_info(table_name):
    """Retrieve per-column metadata used to read and write a table's rows.

    Each entry carries the column name, its data_type (so the form can offer a
    checkbox for a boolean or a calendar for a date), whether the database generates
    the value, whether the value may be NULL, whether a default applies, and a kind
    that decides how the user interface handles the value:
      'scalar' - plain text
      'array'  - a PostgreSQL array, shown as comma-separated elements
      'binary' - a bytea payload, never editable (it cannot survive a text box)
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT column_name, data_type, is_nullable, column_default, is_identity
        FROM information_schema.columns
        WHERE table_name = %s
        ORDER BY ordinal_position
    """, (table_name,))

    columns = []
    for name, data_type, nullable, default, identity in cur.fetchall():
        if data_type == 'bytea':
            kind = 'binary'
        elif data_type == 'ARRAY':
            kind = 'array'
        else:
            kind = 'scalar'
        columns.append({
            'name': name,
            'kind': kind,
            'data_type': data_type,
            'nullable': nullable == 'YES',
            'has_default': default is not None,
            'identity': identity == 'YES',
        })

    cur.close()
    conn.close()
    return columns

def fetch_table_data(table_name, limit=500, offset=0, order_by=()):
    """Fetch one page of a table.

    order_by is the primary key, so a page is a stable slice of the rows: without
    an ORDER BY the database is free to hand back a different set after any
    rewrite, and "show the next 1000" would then skip or repeat rows.
    """
    conn = get_connection()
    cur = conn.cursor()
    # To avoid SQL injection, we use parameterized queries for the table name. However, since table names cannot be parameterized directly, we need to ensure that the table name is safe. Here, we assume that the table name is validated elsewhere in the application.
    order = ''
    if order_by:
        order = ' ORDER BY ' + ', '.join(f'"{name}"' for name in order_by)
    sql = (f'SELECT * FROM "{table_name}"{order}'
           f' LIMIT {int(limit)} OFFSET {int(offset)}')
    cur.execute(sql)
    rows = cur.fetchall()
    # Get column names
    col_names = [desc[0] for desc in cur.description]
    cur.close()
    conn.close()
    return col_names, rows


def count_table_rows(table_name):
    """How many rows the table holds, so a page can say what it is not showing."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(f'SELECT count(*) FROM "{table_name}"')
    total = cur.fetchone()[0]
    cur.close()
    conn.close()
    return total

def insert_row(table_name, col_names, values):
    """Insert a row into the table, returns the number of rows written.

    With no column list the database fills in every default.
    """
    conn = get_connection()
    cur = conn.cursor()
    if col_names:
        placeholders = ','.join(['%s'] * len(col_names))
        cols = ','.join(f'"{c}"' for c in col_names)
        sql = f'INSERT INTO "{table_name}" ({cols}) VALUES ({placeholders})'
        cur.execute(sql, values)
    else:
        cur.execute(f'INSERT INTO "{table_name}" DEFAULT VALUES')
    affected = cur.rowcount
    conn.commit()
    cur.close()
    conn.close()
    return affected

def update_row(table_name, key_conditions, col_names, values):
    """Update the row identified by every (column, value) pair in key_conditions.

    The change is committed only when the key names exactly one row, so a key that
    matches several rows reports the count and leaves the data alone. Returns the
    number of rows the key matched.
    """
    if not col_names:
        return 0
    conn = get_connection()
    cur = conn.cursor()
    set_clause = ','.join(f'"{c}"=%s' for c in col_names)
    where_clause = ' AND '.join(f'"{c}"=%s' for c, _ in key_conditions)
    sql = f'UPDATE "{table_name}" SET {set_clause} WHERE {where_clause}'
    cur.execute(sql, values + [v for _, v in key_conditions])
    affected = cur.rowcount
    if affected == 1:
        conn.commit()
    else:
        conn.rollback()
    cur.close()
    conn.close()
    return affected

def delete_row(table_name, key_conditions):
    """Delete the row identified by every (column, value) pair in key_conditions.

    As with update_row, the delete is committed only when the key names exactly one
    row. Returns the number of rows the key matched.
    """
    conn = get_connection()
    cur = conn.cursor()
    where_clause = ' AND '.join(f'"{c}"=%s' for c, _ in key_conditions)
    sql = f'DELETE FROM "{table_name}" WHERE {where_clause}'
    cur.execute(sql, [v for _, v in key_conditions])
    affected = cur.rowcount
    if affected == 1:
        conn.commit()
    else:
        conn.rollback()
    cur.close()
    conn.close()
    return affected


# The model kind of a raw part: the only kind this tool may create itself, because
# a part has no station of its own that registers it.
PART_KIND = 'part'

# Work orders that still accept work; a unit whose order is closed is kept as it is.
OPEN_WORK_ORDER_STATUSES = ('PENDING', 'PROCESSING')


def composition_details(composition_id):
    """The unit, the fitted component and its model, for the replace dialog.

    None when the row is gone. removed_at travels with it: a component that was
    already taken out cannot be replaced a second time.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            'SELECT co.id, pu.serial, cu.serial, m.id, m.name, m.kind,'
            '       co.installed_at, co.installed_by, co.removed_at'
            '  FROM composition co'
            '  JOIN item cu ON cu.id = co.component_item_id'
            '  JOIN item pu ON pu.id = co.parent_item_id'
            '  JOIN model m ON m.id = cu.model_id'
            ' WHERE co.id = %s', (composition_id,))
        row = cur.fetchone()
        cur.close()
    finally:
        conn.close()
    if row is None:
        return None
    return {'id': row[0], 'unit': row[1], 'component': row[2], 'model_id': row[3],
            'model': row[4], 'kind': row[5], 'installed_at': row[6],
            'installed_by': row[7], 'removed_at': row[8]}


def replace_component(composition_id, new_serial, operator):
    """Take the component out of its unit and fit another one in the same slot.

    The slot is the old component's model, so a replacement of another model is
    refused - it would no longer match the product's BOM. A part that has never been
    used gets its item here, the way BC creates it; a battery or a sub-assembly has
    to exist already, because its own station registers it.

    Both halves are one transaction: the old row is stamped removed_at/removed_by and
    the new composition row is inserted with installed_at/installed_by. The old row is
    kept - that is what the column is for, and it is the record of the swap.
    """
    new_serial = (new_serial or '').strip()
    operator = (operator or '').strip()
    if not new_serial:
        raise ValueError("a replacement serial is required")
    if not operator:
        raise ValueError("an operator is required: it is written to removed_by and installed_by")

    conn = get_connection()
    try:
        with conn:                      # commits on success, rolls back on any error
            with conn.cursor() as cur:
                cur.execute(
                    'SELECT co.parent_item_id, cu.serial, cu.model_id, m.kind, pu.serial'
                    '  FROM composition co'
                    '  JOIN item cu ON cu.id = co.component_item_id'
                    '  JOIN item pu ON pu.id = co.parent_item_id'
                    '  JOIN model m ON m.id = cu.model_id'
                    ' WHERE co.id = %s AND co.removed_at IS NULL'
                    ' FOR UPDATE OF co', (composition_id,))
                row = cur.fetchone()
                if row is None:
                    raise ValueError("that component is not fitted any more - refresh the table")
                parent_id, old_serial, model_id, kind, parent_serial = row
                if new_serial == old_serial:
                    raise ValueError(f"{new_serial} is already fitted in {parent_serial}")

                cur.execute('SELECT id, model_id FROM item WHERE serial = %s', (new_serial,))
                found = cur.fetchone()
                if found is not None:
                    new_item_id, new_model = found
                    if new_model != model_id:
                        raise ValueError(f"{new_serial} is model {new_model}, not {model_id}: "
                                         f"a slot holds one model")
                    cur.execute(
                        'SELECT pu.serial FROM composition co'
                        '  JOIN item pu ON pu.id = co.parent_item_id'
                        ' WHERE co.component_item_id = %s AND co.removed_at IS NULL',
                        (new_item_id,))
                    fitted = cur.fetchone()
                    if fitted is not None:
                        raise ValueError(f"{new_serial} is still fitted in {fitted[0]}")
                else:
                    if kind != PART_KIND:
                        raise ValueError(f"{new_serial} is not a registered item: a battery "
                                         f"or sub-assembly has to come from its own station")
                    cur.execute(
                        'INSERT INTO item (serial, model_id, registered_by)'
                        ' VALUES (%s, %s, %s) RETURNING id',
                        (new_serial, model_id, operator))
                    new_item_id = cur.fetchone()[0]

                cur.execute(
                    'UPDATE composition SET removed_at = now(), removed_by = %s WHERE id = %s',
                    (operator, composition_id))
                cur.execute(
                    'INSERT INTO composition (parent_item_id, component_item_id,'
                    ' installed_at, installed_by) VALUES (%s, %s, now(), %s)',
                    (parent_id, new_item_id, operator))
        return {'unit': parent_serial, 'removed': old_serial, 'installed': new_serial}
    finally:
        conn.close()


# The tables that hold a test run with its subject, and the column that names that
# subject: FT and BI point at item.id, the others at item.serial. Their detail rows
# follow the header through ON DELETE CASCADE.
TEST_RESULT_TABLES = (
    ('FT', 'ft_result', 'item_id'),
    ('HP', 'hp_result', 'product_serial'),
    ('BI', 'bi_result', 'item_id'),
    ('BS', 'bs_result', 'battery_id'),
    ('PC', 'pc_result', 'battery_id'),
    ('WD', 'wd_result', 'battery_id'),
)


ITEM_DELETE_SELECT = """
    SELECT i.id, i.serial, i.model_id, m.name, m.kind, i.work_order_id, w.status
    FROM item i
    JOIN model m ON m.id = i.model_id
    LEFT JOIN work_order w ON w.id = i.work_order_id
    WHERE i.id = %s
"""


def _result_counts(cur, item_id, serial):
    """How many test runs of each station have this item as their subject."""
    counts = {}
    for station, table, column in TEST_RESULT_TABLES:
        cur.execute(f'SELECT count(*) FROM {table} WHERE {column} = %s',
                    (item_id if column == 'item_id' else serial,))
        row = cur.fetchone()
        counts[station] = row[0] if row else 0
    return counts


def _delete_result_rows(cur, item_id, serial):
    """Delete every test run whose subject is this item; the detail rows follow."""
    for _station, table, column in TEST_RESULT_TABLES:
        cur.execute(f'DELETE FROM {table} WHERE {column} = %s',
                    (item_id if column == 'item_id' else serial,))


def _delete_plan(cur, item_id, lock=False):
    """The unit to delete, the components to unlink and what else goes with it."""
    cur.execute(ITEM_DELETE_SELECT + (' FOR UPDATE OF i' if lock else ''), (item_id,))
    row = cur.fetchone()
    if row is None:
        raise ValueError(f'item {item_id} does not exist')
    item = {'id': row[0], 'serial': row[1], 'model_id': row[2], 'model_name': row[3],
            'kind': row[4], 'work_order_id': row[5], 'work_order_status': row[6]}
    if item['kind'] != 'product':
        raise ValueError(f"{item['serial']} is a {item['kind']}: only a product "
                         f"can be deleted this way")

    cur.execute(
        'SELECT pu.serial FROM composition co'
        ' JOIN item pu ON pu.id = co.parent_item_id'
        ' WHERE co.component_item_id = %s AND co.removed_at IS NULL LIMIT 1',
        (item_id,))
    parent = cur.fetchone()
    if parent is not None:
        raise ValueError(f"{item['serial']} is fitted in {parent[0]}; "
                         f"unlink or delete that unit instead")

    if not item['work_order_id']:
        raise ValueError(f"{item['serial']} has no work order")
    if item['work_order_status'] not in OPEN_WORK_ORDER_STATUSES:
        raise ValueError(f"work order {item['work_order_id']} is "
                         f"{item['work_order_status']}; only "
                         f"{' or '.join(OPEN_WORK_ORDER_STATUSES)} can be deleted")

    cur.execute(
        'SELECT c.id, c.serial, m.id, m.name, m.kind'
        '  FROM composition co'
        '  JOIN item c ON c.id = co.component_item_id'
        '  JOIN model m ON m.id = c.model_id'
        ' WHERE co.parent_item_id = %s AND co.removed_at IS NULL'
        ' ORDER BY m.kind, m.id, c.serial', (item_id,))
    components = [{'id': r[0], 'serial': r[1], 'model_id': r[2],
                   'model_name': r[3], 'kind': r[4]}
                  for r in cur.fetchall()]
    if not components:
        raise ValueError(f"{item['serial']} has no linked components")

    cur.execute('SELECT count(*) FROM composition'
                ' WHERE parent_item_id = %s AND removed_at IS NOT NULL', (item_id,))
    history = cur.fetchone()
    history_rows = history[0] if history else 0
    return {'item': item, 'components': components, 'history_rows': history_rows,
            'tests': _result_counts(cur, item_id, item['serial'])}


def preview_delete_linked_unit(item_id):
    """What Delete Linked Unit would unlink and delete, without writing anything."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        plan = _delete_plan(cur, item_id)
        cur.close()
        return plan
    finally:
        conn.close()


def delete_linked_unit(item_id, operator):
    """Delete a linked unit (Z): unlink its components, delete Z and Z's test results.

    The components stay as items with their own tests and become free to be fitted
    again. Every test run whose subject is Z is deleted in the same transaction: FT
    and BI by item id, HP/BS/PC/WD by the unit serial, with their detail rows
    following through ON DELETE CASCADE. All composition rows whose parent is Z -
    live and removed history alike - are deleted with it: a row cannot outlive its
    parent item. Refused for a component still fitted in another unit, a non-product,
    a unit with no live component, and a unit under a missing or closed work order.
    """
    operator = (operator or '').strip()
    if not operator:
        raise ValueError('an operator is required: it is written to the activity log')
    conn = get_connection()
    try:
        with conn:                      # commits on success, rolls back on any error
            with conn.cursor() as cur:
                plan = _delete_plan(cur, item_id, lock=True)
                item = plan['item']
                _delete_result_rows(cur, item_id, item['serial'])
                cur.execute('DELETE FROM composition WHERE parent_item_id = %s',
                            (item_id,))
                cur.execute('DELETE FROM item WHERE id = %s', (item_id,))
        return {'item_id': item['id'], 'serial': item['serial'],
                'model_id': item['model_id'], 'model_name': item['model_name'],
                'work_order_id': item['work_order_id'],
                'components': [c['serial'] for c in plan['components']],
                'history_rows': plan['history_rows'], 'tests': plan['tests'],
                'operator': operator}
    finally:
        conn.close()


def get_foreign_keys(table_name):
    """{column: (ref_table, ref_column)} for the table's single-column foreign keys.

    These columns are shown as dropdowns. A composite key cannot be a single
    dropdown and is left as plain text.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT a.attname, cl2.relname, a2.attname
            FROM pg_constraint c
            JOIN pg_class cl  ON cl.oid  = c.conrelid
            JOIN pg_namespace n ON n.oid = cl.relnamespace
            JOIN pg_class cl2 ON cl2.oid = c.confrelid
            JOIN pg_attribute a  ON a.attrelid  = c.conrelid  AND a.attnum  = c.conkey[1]
            JOIN pg_attribute a2 ON a2.attrelid = c.confrelid AND a2.attnum = c.confkey[1]
            WHERE c.contype = 'f'
              AND array_length(c.conkey, 1) = 1
              AND n.nspname = 'public' AND cl.relname = %s
        """, (table_name,))
        return {row[0]: (row[1], row[2]) for row in cur.fetchall()}
    finally:
        conn.close()


def _label_column(cur, table_name):
    """A readable column for a dropdown ('name' when the table has one)."""
    cur.execute("SELECT 1 FROM information_schema.columns "
                "WHERE table_name = %s AND column_name = 'name'", (table_name,))
    return 'name' if cur.fetchone() else None


def fetch_fk_options(ref_table, ref_column):
    """[(value, display)] for a foreign-key dropdown, capped at 1000 rows."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        label = _label_column(cur, ref_table)
        key = f'"{ref_column}"'
        if label:
            cur.execute(f'SELECT {key}, "{label}" FROM "{ref_table}" '
                        f'ORDER BY "{label}" NULLS LAST, {key} LIMIT 1000')
        else:
            cur.execute(f'SELECT {key} FROM "{ref_table}" ORDER BY {key} LIMIT 1000')
        options = []
        for row in cur.fetchall():
            value = row[0]
            text = row[1] if label else None
            options.append((value, f'{value}  ({text})' if text else str(value)))
        return options
    finally:
        conn.close()


def save_product(product_id, name, bom_lines):
    """Insert one product model and its whole BOM in a single transaction.

    bom_lines: [(component_model_id, quantity)] for bom_line. A battery is one of
    those rows, not a column on the product any more.

    The name is required, because model.name is NOT NULL for every kind.
    """
    conn = get_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO model (id, name, kind) VALUES (%s, %s, 'product')",
                    (product_id, name))
                for component_model_id, quantity in bom_lines:
                    cur.execute(
                        'INSERT INTO bom_line (parent_model_id, component_model_id, quantity)'
                        ' VALUES (%s, %s, %s)',
                        (product_id, component_model_id, int(quantity)))
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Trace view (read-only)
#
# The tree behind the Trace tab: work order -> unit -> component -> test result.
# The tab opens one node at a time, so each of these reads one node's children
# and stays small. None of them write.
# --------------------------------------------------------------------------- #

# A list node stops here. The tab expands a node only when the user asks, but a
# work order with years of units behind it must not build a hundred thousand rows.
TRACE_LIST_LIMIT = 2000


def fetch_work_orders():
    """(id, product_model_id, product_name, status) for every work order, by id."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT w.id, w.product_model_id, m.name, w.status'
                    ' FROM work_order w'
                    ' LEFT JOIN model m ON m.id = w.product_model_id'
                    ' ORDER BY w.id')
        return cur.fetchall()
    finally:
        conn.close()


def fetch_work_order_units(work_order_id, limit=TRACE_LIST_LIMIT):
    """What a work order holds that is not fitted inside another unit right now:
    its finished units, and the batteries and parts registered against it before
    assembly.

    Any kind is listed, not just products: BS registers a battery against the work
    order its unit will be built for, and hiding those rows leaves the work order
    looking empty until BC fits them. A sub-assembly has a live composition row
    naming its parent, so it is reached through that parent and is not listed here
    a second time.
    Returns (item id, serial, model_id, name, kind, registered_at,
    registered_by name).
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT i.id, i.serial, i.model_id, m.name, m.kind,
                   i.registered_at, e.name
            FROM item i
            JOIN model m ON m.id = i.model_id
            LEFT JOIN employee e ON e.id = i.registered_by
            WHERE i.work_order_id = %s
              AND NOT EXISTS (SELECT 1 FROM composition c
                              WHERE c.component_item_id = i.id AND c.removed_at IS NULL)
            ORDER BY i.serial
            LIMIT %s
        """, (work_order_id, limit))
        return cur.fetchall()
    finally:
        conn.close()


def fetch_work_order_transfers(work_order_id, limit=TRACE_LIST_LIMIT):
    """The items of a work order that are fitted, right now, into a unit of
    another work order (or of none): where they actually ended up.

    The tree lists them under their own work order too, one 'Assembled in
    <work order>' row per destination, so a work order whose units were built
    elsewhere is not empty. An item fitted into a unit of its own work order is
    left out: it is reached under that unit already.
    Returns (item id, serial, model_id, name, kind, registered_at,
    registered_by name, the outermost unit's serial, its work_order_id).
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            WITH RECURSIVE chain AS (
                SELECT i.id AS item_id, i.id AS current_id
                FROM item i
                WHERE i.work_order_id = %s
                  AND EXISTS (SELECT 1 FROM composition c
                              WHERE c.component_item_id = i.id
                                AND c.removed_at IS NULL)
                UNION ALL
                SELECT chain.item_id, c.parent_item_id
                FROM chain
                JOIN composition c ON c.component_item_id = chain.current_id
                                  AND c.removed_at IS NULL
            )
            SELECT i.id, i.serial, i.model_id, m.name, m.kind,
                   i.registered_at, e.name, top.serial, top.work_order_id
            FROM chain
            JOIN item top ON top.id = chain.current_id
            JOIN item i ON i.id = chain.item_id
            JOIN model m ON m.id = i.model_id
            LEFT JOIN employee e ON e.id = i.registered_by
            WHERE NOT EXISTS (SELECT 1 FROM composition c
                              WHERE c.component_item_id = chain.current_id
                                AND c.removed_at IS NULL)
              AND top.work_order_id IS DISTINCT FROM i.work_order_id
            ORDER BY i.serial
            LIMIT %s
        """, (work_order_id, limit))
        return cur.fetchall()
    finally:
        conn.close()


def fetch_unbuilt_items(limit=TRACE_LIST_LIMIT):
    """Items that carry no work order and are inside nothing right now: batteries
    BS registered without one, parts taken off for repair, sub-assemblies pulled
    back out, and any unit with no work order.

    Anything with a work order is left out, because the tree shows it under that
    work order (the unfitted rows there, the fitted ones through their parent);
    everything else with no live parent lands here, so no item is unreachable.
    Returns (id, serial, model_id, name, kind, registered_at, registered_by name).
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT i.id, i.serial, i.model_id, m.name, m.kind,
                   i.registered_at, e.name
            FROM item i
            JOIN model m ON m.id = i.model_id
            LEFT JOIN employee e ON e.id = i.registered_by
            WHERE NOT EXISTS (SELECT 1 FROM composition c
                              WHERE c.component_item_id = i.id AND c.removed_at IS NULL)
              AND i.work_order_id IS NULL
            ORDER BY m.kind, i.serial
            LIMIT %s
        """, (limit,))
        return cur.fetchall()
    finally:
        conn.close()


def fetch_item(serial):
    """(id, serial, model_id, name, kind, work_order_id, registered_at,
    registered_by name) for one serial, or None."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT i.id, i.serial, i.model_id, m.name, m.kind, i.work_order_id,
                   i.registered_at, e.name
            FROM item i
            JOIN model m ON m.id = i.model_id
            LEFT JOIN employee e ON e.id = i.registered_by
            WHERE i.serial = %s
        """, (serial,))
        return cur.fetchone()
    finally:
        conn.close()


def search_item_serials(fragment, limit=5):
    """The serials that contain `fragment`, for the search box when there is no
    exact match. Kept short: the caller only has to tell "one" from "several"."""
    escaped = (fragment.replace('\\', '\\\\')
                       .replace('%', '\\%')
                       .replace('_', '\\_'))
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(r"SELECT serial FROM item WHERE serial LIKE %s ESCAPE '\' "
                    'ORDER BY serial LIMIT %s',
                    (f'%{escaped}%', limit))
        return [row[0] for row in cur.fetchall()]
    finally:
        conn.close()


def fetch_item_ancestors(item_id):
    """The chain from the outermost item down to this one, following live
    composition rows: the first row is the top of the chain, the last the item.

    Returns (id, serial, model_id, name, kind, work_order_id). A sub-assembly
    that was fitted and later taken out is no longer an ancestor, which is what
    the tree shows too.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            WITH RECURSIVE up AS (
                SELECT i.id, i.serial, i.model_id, i.work_order_id, 0 AS depth
                FROM item i
                WHERE i.id = %s
                UNION ALL
                SELECT p.id, p.serial, p.model_id, p.work_order_id, up.depth + 1
                FROM up
                JOIN composition c ON c.component_item_id = up.id
                                  AND c.removed_at IS NULL
                JOIN item p ON p.id = c.parent_item_id
            )
            SELECT up.id, up.serial, up.model_id, m.name, m.kind, up.work_order_id
            FROM up
            JOIN model m ON m.id = up.model_id
            ORDER BY up.depth DESC
        """, (item_id,))
        return cur.fetchall()
    finally:
        conn.close()


def fetch_components(parent_item_id):
    """The components fitted in a unit right now, with when and by whom.

    Returns (component item id, kind, model_id, name, serial, installed_at,
    installed_by name).
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT c.component_item_id, m.kind, i.model_id, m.name, i.serial,
                   c.installed_at, e.name
            FROM composition c
            JOIN item i ON i.id = c.component_item_id
            JOIN model m ON m.id = i.model_id
            LEFT JOIN employee e ON e.id = c.installed_by
            WHERE c.parent_item_id = %s AND c.removed_at IS NULL
            ORDER BY m.kind, i.serial
        """, (parent_item_id,))
        return cur.fetchall()
    finally:
        conn.close()


def fetch_bs_result(battery_serial):
    """(id, employee name, produced_time, voltage_max, voltage_min, voltage_mean,
    resistance_mean, has_cells) for the battery, or None.

    has_cells is False for a historical row that carries no per-cell data; the
    row still means the battery went through BS.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT b.id, e.name, b.produced_time, b.voltage_max, b.voltage_min,
                   b.voltage_mean, b.resistance_mean,
                   coalesce(array_length(b.voltage, 1), 0) > 0
            FROM bs_result b
            LEFT JOIN employee e ON e.id = b.employee_id
            WHERE b.battery_id = %s
        """, (battery_serial,))
        return cur.fetchone()
    finally:
        conn.close()


def fetch_bs_cells(bs_result_id):
    """(voltage[], resistance[]) for one BS row, or None."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT voltage, resistance FROM bs_result WHERE id = %s',
                    (bs_result_id,))
        return cur.fetchone()
    finally:
        conn.close()


def fetch_pc_result(battery_serial):
    """(id, employee name, produced_time, force_pass, image size) or None.

    Only the image size is read here; the bytes come from fetch_pc_image when the
    operator opens the picture.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT p.id, e.name, p.produced_time, p.force_pass,
                   octet_length(i.image_bytes)
            FROM pc_result p
            LEFT JOIN employee e ON e.id = p.employee_id
            LEFT JOIN pc_image i ON i.pc_result_id = p.id
            WHERE p.battery_id = %s
        """, (battery_serial,))
        return cur.fetchone()
    finally:
        conn.close()


def fetch_pc_image(pc_result_id):
    """The stored PC image bytes for one result, or None."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT image_bytes FROM pc_image WHERE pc_result_id = %s',
                    (pc_result_id,))
        row = cur.fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def fetch_wd_result(battery_serial):
    """(id, employee name, produced_time, pass, weld count) or None."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT w.id, e.name, w.produced_time, w.pass,
                   (SELECT count(*) FROM wd_detail d WHERE d.wd_result_id = w.id)
            FROM wd_result w
            LEFT JOIN employee e ON e.id = w.employee_id
            WHERE w.battery_id = %s
        """, (battery_serial,))
        return cur.fetchone()
    finally:
        conn.close()


def fetch_wd_details(wd_result_id):
    """One row per weld: (wd_num, welding_location, result, peak_current_ka,
    resistance_mo, x, y, z, r)."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT wd_num, welding_location, result, peak_current_ka,
                   resistance_mo, x_coordinate, y_coordinate, z_coordinate,
                   r_coordinate
            FROM wd_detail
            WHERE wd_result_id = %s
            ORDER BY wd_num
        """, (wd_result_id,))
        return cur.fetchall()
    finally:
        conn.close()


def fetch_ft_results(item_id):
    """Every FT run on the unit (a unit may be tested more than once):
    (id, employee name, produced_time, pass, test_type). Keyed by item.id: the FT
    tester's own serial is not always the one the item carries, so only the item row
    is trusted."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT f.id, e.name, f.produced_time, f.pass, f.test_type
            FROM ft_result f
            LEFT JOIN employee e ON e.id = f.employee_id
            WHERE f.item_id = %s
            ORDER BY f.produced_time
        """, (item_id,))
        return cur.fetchall()
    finally:
        conn.close()


def fetch_ft_details(ft_result_id):
    """(step, device, action, result)."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute('SELECT step, device, action, result FROM ft_detail'
                    ' WHERE ft_result_id = %s ORDER BY step', (ft_result_id,))
        return cur.fetchall()
    finally:
        conn.close()


def fetch_ft_models(work_order_id=None):
    """Models that have FT runs, optionally only the ones a work order holds.

    (model id, name, kind). Parts are in here as well as products - a board's PCBA run is
    an ft_result too - so the list is what an export can be filtered by, not what the
    catalogue calls a product.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT DISTINCT m.id, m.name, m.kind
            FROM ft_result f
            JOIN item i ON i.id = f.item_id
            JOIN model m ON m.id = i.model_id
            WHERE (%s::text IS NULL OR i.work_order_id = %s::text)
            ORDER BY m.id
        """, (work_order_id, work_order_id))
        return cur.fetchall()
    finally:
        conn.close()


STATION_MODEL_SOURCES = {
    'BS': ('bs_result', 'battery_id'),
    'PC': ('pc_result', 'battery_id'),
    'WD': ('wd_result', 'battery_id'),
    'FT': ('ft_result', 'item_id'),
    'HP': ('hp_result', 'product_serial'),
}


def fetch_result_models(work_order_id=None, stations=('FT',)):
    """Models that have runs in the selected stations, optionally for one work order.

    Unlike fetch_ft_models this looks at every station asked for, so an export that
    includes BS or HP still offers the models those stations actually tested.
    """
    queries = []
    for station in stations:
        table, link = STATION_MODEL_SOURCES[station]
        join_item = ('JOIN item i ON i.id = r.item_id'
                     if link == 'item_id' else
                     f'JOIN item i ON i.serial = r.{link}')
        queries.append(f'SELECT m.id, m.name, m.kind FROM {table} r {join_item}'
                       f' JOIN model m ON m.id = i.model_id'
                       f' WHERE (%s::text IS NULL OR i.work_order_id = %s::text)')
    if not queries:
        return []
    sql = ('SELECT DISTINCT id, name, kind FROM (' + ' UNION '.join(queries) + ') u'
           ' ORDER BY id')
    params = []
    for _ in queries:
        params.extend((work_order_id, work_order_id))
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        return cur.fetchall()
    finally:
        conn.close()


def fetch_ft_test_types(work_order_id=None, model_id=None):
    """The test types FT recorded, optionally only for one work order and/or model."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT DISTINCT f.test_type
            FROM ft_result f
            JOIN item i ON i.id = f.item_id
            WHERE f.test_type IS NOT NULL
              AND (%s::text IS NULL OR i.work_order_id = %s::text)
              AND (%s::text IS NULL OR i.model_id = %s::text)
            ORDER BY 1
        """, (work_order_id, work_order_id, model_id, model_id))
        return [row[0] for row in cur.fetchall()]
    finally:
        conn.close()


def fetch_hp_results(product_serial):
    """Every HiPot run on the product: (id, employee name, produced_time, pass)."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT h.id, e.name, h.produced_time, h.pass
            FROM hp_result h
            LEFT JOIN employee e ON e.id = h.employee_id
            WHERE h.product_serial = %s
            ORDER BY h.produced_time
        """, (product_serial,))
        return cur.fetchall()
    finally:
        conn.close()


def fetch_hp_details(hp_result_id):
    """(step, test_kind, set_value, measured_value, test_time, pass)."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT step, test_kind, set_value, measured_value, test_time, pass
            FROM hp_detail
            WHERE hp_result_id = %s
            ORDER BY step
        """, (hp_result_id,))
        return cur.fetchall()
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Work order overview (read-only)
# --------------------------------------------------------------------------- #

# How deep below a work order's own items the components are followed. A product
# holds a board, a board holds nothing, so three levels is already generous; the
# limit is what stops a composition cycle from looping for ever.
WORK_ORDER_DEPTH = 6


WORK_ORDER_SERIAL_SQL = """
WITH RECURSIVE root AS (
    -- The items the work order itself registered: the batteries BS sorted for it and
    -- the units BC linked to it. An item fitted inside another item of the same work
    -- order is left out here, because it is listed under that parent instead.
    SELECT i.id, i.serial AS root_serial
    FROM item i
    WHERE i.work_order_id = %s
      AND NOT EXISTS (
            SELECT 1 FROM composition c
            JOIN item p ON p.id = c.parent_item_id
            WHERE c.component_item_id = i.id
              AND c.removed_at IS NULL
              AND p.work_order_id = i.work_order_id)
), tree AS (
    SELECT r.id, r.root_serial, 0 AS depth
    FROM root r
    UNION ALL
    SELECT c.component_item_id, t.root_serial, t.depth + 1
    FROM tree t
    JOIN composition c ON c.parent_item_id = t.id AND c.removed_at IS NULL
    WHERE t.depth < %s
)
SELECT i.serial, i.model_id, m.name, m.kind, t.depth,
       i.registered_at, i.registered_by,
       par.serial, par.installed_at, par.work_order_id,
       (SELECT count(*) FROM composition c2
         WHERE c2.parent_item_id = i.id AND c2.removed_at IS NULL) AS parts_inside,
       bs.produced_time, bs.runs, bs.voltage_mean, bs.resistance_mean,
       pc.produced_time, pc.runs, pc.force_pass,
       wd.produced_time, wd.runs, wd.pass, wd.welds,
       ft.produced_time, ft.runs, ft.pass, ft.steps, ft.failed,
       pb.produced_time, pb.runs, pb.pass, pb.steps, pb.failed
FROM tree t
JOIN item i ON i.id = t.id
JOIN model m ON m.id = i.model_id
-- Where the item is fitted right now, if anywhere: the parent a component was linked
-- into, or the unit a battery of this work order went into when that unit belongs to
-- another work order.
LEFT JOIN LATERAL (
    SELECT p.serial, c.installed_at, p.work_order_id
    FROM composition c
    JOIN item p ON p.id = c.parent_item_id
    WHERE c.component_item_id = i.id AND c.removed_at IS NULL
    LIMIT 1
) par ON TRUE
-- Each station is its own lateral: the latest run only, plus how many runs there were,
-- because a unit may be tested again after a repair and the last run is the verdict.
LEFT JOIN LATERAL (
    SELECT b.produced_time, b.voltage_mean, b.resistance_mean,
           (SELECT count(*) FROM bs_result x WHERE x.battery_id = i.serial) AS runs
    FROM bs_result b
    WHERE b.battery_id = i.serial
    ORDER BY b.produced_time DESC, b.id DESC
    LIMIT 1
) bs ON TRUE
LEFT JOIN LATERAL (
    SELECT p.produced_time, p.force_pass,
           (SELECT count(*) FROM pc_result x WHERE x.battery_id = i.serial) AS runs
    FROM pc_result p
    WHERE p.battery_id = i.serial
    ORDER BY p.produced_time DESC, p.id DESC
    LIMIT 1
) pc ON TRUE
LEFT JOIN LATERAL (
    SELECT w.produced_time, w.pass,
           (SELECT count(*) FROM wd_detail d WHERE d.wd_result_id = w.id) AS welds,
           (SELECT count(*) FROM wd_result x WHERE x.battery_id = i.serial) AS runs
    FROM wd_result w
    WHERE w.battery_id = i.serial
    ORDER BY w.produced_time DESC, w.id DESC
    LIMIT 1
) wd ON TRUE
LEFT JOIN LATERAL (
    SELECT f.produced_time, f.pass,
           (SELECT count(*) FROM ft_detail d WHERE d.ft_result_id = f.id) AS steps,
           (SELECT count(*) FROM ft_detail d
             WHERE d.ft_result_id = f.id AND d.result = 'FAIL') AS failed,
           (SELECT count(*) FROM ft_result x
             WHERE x.item_id = i.id AND x.test_type = 'Functional') AS runs
    FROM ft_result f
    WHERE f.item_id = i.id AND f.test_type = 'Functional'
    ORDER BY f.produced_time DESC, f.id DESC
    LIMIT 1
) ft ON TRUE
LEFT JOIN LATERAL (
    SELECT f.produced_time, f.pass,
           (SELECT count(*) FROM ft_detail d WHERE d.ft_result_id = f.id) AS steps,
           (SELECT count(*) FROM ft_detail d
             WHERE d.ft_result_id = f.id AND d.result = 'FAIL') AS failed,
           (SELECT count(*) FROM ft_result x
             WHERE x.item_id = i.id AND x.test_type = 'PCBA') AS runs
    FROM ft_result f
    WHERE f.item_id = i.id AND f.test_type = 'PCBA'
    ORDER BY f.produced_time DESC, f.id DESC
    LIMIT 1
) pb ON TRUE
ORDER BY t.root_serial, t.depth, i.serial
"""


WORK_ORDER_SERIAL_KEYS = (
    'serial', 'model_id', 'model_name', 'kind', 'depth',
    'registered_at', 'registered_by',
    'parent_serial', 'installed_at', 'parent_work_order_id', 'parts_inside',
    'bs_time', 'bs_runs', 'bs_voltage', 'bs_resistance',
    'pc_time', 'pc_runs', 'pc_forced',
    'wd_time', 'wd_runs', 'wd_pass', 'wd_welds',
    'ft_time', 'ft_runs', 'ft_pass', 'ft_steps', 'ft_failed',
    'pcba_time', 'pcba_runs', 'pcba_pass', 'pcba_steps', 'pcba_failed',
)


def fetch_work_order_serials(work_order_id, depth=WORK_ORDER_DEPTH):
    """Every serial a work order covers, with the latest run at each station.

    The rows are the items the work order registered (the batteries BS sorted for it,
    the units BC linked to it) followed by the components fitted inside those units: a
    board's PCBA run is written against the board, which has no work order of its own,
    so it is only visible as its own row. Two rows never share a serial - an item fitted
    into a unit of its own work order is listed under that unit, not twice.

    Each value is that station's latest run, with `runs` saying how many there were: a
    unit retested after a repair is judged by the last run, but the earlier failures are
    still worth seeing. Nothing here writes.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(WORK_ORDER_SERIAL_SQL, (work_order_id, depth))
        return [dict(zip(WORK_ORDER_SERIAL_KEYS, row)) for row in cur.fetchall()]
    finally:
        conn.close()
