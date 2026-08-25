# database.py
import psycopg2
from config import load_config

def get_connection():
    """创建并返回数据库连接"""
    cfg = load_config()
    return psycopg2.connect(
        host=cfg['host'],
        port=int(cfg['port']),
        dbname=cfg['dbname'],
        user=cfg['user'],
        password=cfg['password']
    )

def fetch_active_employees():
    """
    查询 pc_access = True 的员工，返回 (id, name) 列表。
    按姓名排序。
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT id, name FROM employee WHERE pc_access = True ORDER BY name;')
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

def check_unit_passed(unit_id):
    """
    Check if the unit has already passed by looking for a result = True entry in pc_result.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT 1 FROM pc_result WHERE unit_id = %s AND result = %s', (unit_id, True))
    passed = cur.fetchone() is not None
    cur.close()
    conn.close()
    return passed

def save_result(employee_id, unit_id, check_time, result):
    """
    Insert a record into the pc_result table.
    Fields: employee_id, unit_id, check_time, result (boolean), image_path (NULL).
    result: "Pass" -> True, "Fail" -> False.
    """
    result_bool = (result == "Pass")
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        'INSERT INTO pc_result (employee_id, unit_id, check_time, result) '
        'VALUES (%s, %s, %s, %s)',
        (employee_id, unit_id, check_time, result_bool)
    )
    conn.commit()
    cur.close()
    conn.close()