import psycopg2
from config import load_config

def get_connection():
    cfg = load_config()
    return psycopg2.connect(
        host=cfg['host'],
        port=int(cfg['port']),
        dbname=cfg['dbname'],
        user=cfg['user'],
        password=cfg['password']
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

def get_primary_key(table_name):
    """Retrieve the primary key column name for a table, if it exists."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT a.attname
        FROM   pg_index i
        JOIN   pg_attribute a ON a.attrelid = i.indrelid
                             AND a.attnum = ANY(i.indkey)
        WHERE  i.indrelid = %s::regclass
        AND    i.indisprimary
    """, (table_name,))
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row[0] if row else None

def get_identity_columns(table_name):
    """Retrieve column names that are auto-generated identity columns."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT column_name
        FROM information_schema.columns
        WHERE table_name = %s
          AND is_identity = 'YES'
        ORDER BY ordinal_position
    """, (table_name,))
    cols = [row[0] for row in cur.fetchall()]
    cur.close()
    conn.close()
    return cols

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
    """Insert a row into the table."""
    conn = get_connection()
    cur = conn.cursor()
    placeholders = ','.join(['%s'] * len(col_names))
    cols = ','.join(f'"{c}"' for c in col_names)
    sql = f'INSERT INTO "{table_name}" ({cols}) VALUES ({placeholders})'
    cur.execute(sql, values)
    conn.commit()
    cur.close()
    conn.close()

def update_row(table_name, pk_col, pk_value, col_names, values):
    """Update a row based on the primary key."""
    conn = get_connection()
    cur = conn.cursor()
    set_clause = ','.join(f'"{c}"=%s' for c in col_names)
    sql = f'UPDATE "{table_name}" SET {set_clause} WHERE "{pk_col}"=%s'
    cur.execute(sql, values + [pk_value])
    conn.commit()
    cur.close()
    conn.close()

def delete_row(table_name, pk_col, pk_value):
    """Delete a row based on the primary key."""
    conn = get_connection()
    cur = conn.cursor()
    sql = f'DELETE FROM "{table_name}" WHERE "{pk_col}"=%s'
    cur.execute(sql, (pk_value,))
    conn.commit()
    cur.close()
    conn.close()