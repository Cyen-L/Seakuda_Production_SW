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
    查询全部员工，返回 (id, name, bs_access, pc_access, wd_access, active) 列表。
    按姓名排序。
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
    Check the product_unit table for this battery id.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT 1 FROM product_unit WHERE battery_id = %s', (battery_id,))
    exists = cur.fetchone() is not None
    cur.close()
    conn.close()
    return exists

def fetch_unit_work_order(battery_id):
    """
    (battery_model_name, status, cell_count) of the battery's product, or None
    when the battery (or its work order) is unknown. The battery model comes from
    product.battery_model_id; cell_count is that model's cell count.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        'SELECT bm.name, wo.status, bm.cell_count FROM product_unit pu '
        'LEFT JOIN work_order wo ON wo.id = pu.wo_id '
        'LEFT JOIN product p ON p.id = wo.product_id '
        'LEFT JOIN battery_model bm ON bm.id = p.battery_model_id '
        'WHERE pu.battery_id = %s',
        (battery_id,)
    )
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row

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

def save_result(employee_id, battery_id, check_time, force_pass, image_bytes):
    """
    Insert a record into the pc_result table and its image into pc_image.

    Fields: employee_id, battery_id, produced_time, force_pass (boolean).
    force_pass: True when the operator forced the pass.
    image_bytes: JPEG bytes of the captured frame, or None when no image is
    available.
    Both inserts share one transaction, so a row is never left without the image
    that belongs to it. Returns the id of the inserted pc_result row.
    """
    image = psycopg2.Binary(image_bytes) if image_bytes is not None else None
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            'INSERT INTO pc_result (employee_id, battery_id, produced_time, force_pass) '
            'VALUES (%s, %s, %s, %s) RETURNING id',
            (employee_id, battery_id, check_time, force_pass)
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