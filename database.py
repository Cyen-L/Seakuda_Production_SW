# database.py
import psycopg2
from config import load_config

# Bound how long an unreachable database can block the application.
CONNECT_TIMEOUT = 5

def get_connection(timeout=CONNECT_TIMEOUT):
    """创建并返回数据库连接"""
    cfg = load_config()
    return psycopg2.connect(
        host=cfg['host'],
        port=int(cfg['port']),
        dbname=cfg['dbname'],
        user=cfg['user'],
        password=cfg['password'],
        connect_timeout=timeout
    )

def ping(timeout=3):
    """尝试连接数据库，能连上返回 True。"""
    try:
        conn = get_connection(timeout)
        conn.close()
        return True
    except Exception:
        return False

def is_connection_error(exc):
    """判断异常是否代表数据库连不上（而非 SQL/逻辑错误）。"""
    return isinstance(exc, (psycopg2.OperationalError, psycopg2.InterfaceError))

def fetch_all_employees():
    """
    查询全部员工，返回 (id, name, bs_access, pc_access, wd_access) 列表。
    按姓名排序。
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT id, name, bs_access, pc_access, wd_access FROM employee ORDER BY name;')
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows

def check_unit_exists(unit_id):
    """
    检查 battery_unit 表中是否存在指定的 id。
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT 1 FROM battery_unit WHERE id = %s', (unit_id,))
    exists = cur.fetchone() is not None
    cur.close()
    conn.close()
    return exists

def fetch_unit_product_id(unit_id):
    """
    product_id of the work order this unit belongs to, or None when the unit
    (or its work order) is unknown.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        'SELECT wo.product_id FROM battery_unit bu '
        'LEFT JOIN work_order wo ON wo.id = bu.wo_id '
        'WHERE bu.id = %s',
        (unit_id,)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    return None if row is None else row[0]

def check_unit_has_bs_result(unit_id):
    """
    Check that the unit already went through the BS station.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT 1 FROM bs_result WHERE unit_id = %s', (unit_id,))
    found = cur.fetchone() is not None
    cur.close()
    conn.close()
    return found

def check_unit_passed(unit_id):
    """
    Check if the unit already has a pc_result record.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT 1 FROM pc_result WHERE unit_id = %s', (unit_id,))
    passed = cur.fetchone() is not None
    cur.close()
    conn.close()
    return passed

def save_result(employee_id, unit_id, check_time, force_pass, image_bytes):
    """
    Insert a record into the pc_result table.
    Fields: employee_id, unit_id, check_time, force_pass (boolean), image_bytes (bytea).
    force_pass: True when the operator forced the pass.
    image_bytes: JPEG bytes of the captured frame, or None.
    Returns the id of the inserted row.
    """
    image = psycopg2.Binary(image_bytes) if image_bytes is not None else None
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        'INSERT INTO pc_result (employee_id, unit_id, check_time, force_pass, image_bytes) '
        'VALUES (%s, %s, %s, %s, %s) RETURNING id',
        (employee_id, unit_id, check_time, force_pass, image)
    )
    new_id = cur.fetchone()[0]
    conn.commit()
    cur.close()
    conn.close()
    return new_id