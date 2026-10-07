import psycopg2
from config import load_config

# The stations write local wall-clock timestamps and the columns are timestamptz,
# so the session has to be told which zone that is. The server itself runs on UTC,
# which would read '2026-10-07 11:21:23' as 11:21 UTC and put every reading eight
# hours away from when it was taken. It also decides how a stored timestamp is
# shown here.
STATION_TIMEZONE = 'Asia/Kuala_Lumpur'

def get_connection():
    cfg = load_config()
    return psycopg2.connect(
        host=cfg['host'],
        port=int(cfg['port']),
        dbname=cfg['dbname'],
        user=cfg['user'],
        password=cfg['password'],
        options=f'-c timezone={STATION_TIMEZONE}'
    )

def get_user_tables():
    """Retrieve a list of user-defined tables in the database, excluding system tables."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT tablename FROM pg_tables
        WHERE schemaname = 'public'
        AND tablename NOT LIKE 'pg_%'
        AND tablename NOT LIKE 'sql_%'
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

    Each entry carries the column name, whether the database generates the value,
    whether the value may be NULL, whether a default applies, and a kind that
    decides how the user interface handles the value:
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
            'nullable': nullable == 'YES',
            'has_default': default is not None,
            'identity': identity == 'YES',
        })

    cur.close()
    conn.close()
    return columns

def fetch_table_data(table_name, limit=500):
    """Fetch table data (default maximum 500 rows)."""
    conn = get_connection()
    cur = conn.cursor()
    # To avoid SQL injection, we use parameterized queries for the table name. However, since table names cannot be parameterized directly, we need to ensure that the table name is safe. Here, we assume that the table name is validated elsewhere in the application.
    sql = f'SELECT * FROM "{table_name}" LIMIT {limit}'
    cur.execute(sql)
    rows = cur.fetchall()
    # Get column names
    col_names = [desc[0] for desc in cur.description]
    cur.close()
    conn.close()
    return col_names, rows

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


def save_product(product_id, name, battery_model_id, parts, units):
    """Insert one product and its whole BOM in a single transaction.

    parts / units: [(model_id, quantity)] for product_part / product_subassembly.
    Returns nothing; raises when the database rejects any row, so a product is
    never left half-built.
    """
    conn = get_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    'INSERT INTO product (id, name, battery_model_id) VALUES (%s, %s, %s)',
                    (product_id, name or None, battery_model_id or None))
                for part_id, quantity in parts:
                    cur.execute(
                        'INSERT INTO product_part (product_id, part_id, quantity)'
                        ' VALUES (%s, %s, %s)', (product_id, part_id, int(quantity)))
                for child_id, quantity in units:
                    cur.execute(
                        'INSERT INTO product_subassembly (parent_product_id, child_product_id, quantity)'
                        ' VALUES (%s, %s, %s)', (product_id, child_id, int(quantity)))
    finally:
        conn.close()
