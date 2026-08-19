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
    查询 PC_Access = True 的员工，返回 (id, name) 列表。
    按姓名排序。
    """
    conn = get_connection()
    cur = conn.cursor()
    # 注意：表名 employee 为小写，字段 ID 和 Name 为大写，故用双引号保留大小写
    cur.execute('SELECT "ID", "Name" FROM employee WHERE "PC_Access" = True ORDER BY "Name";')
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows

def check_unit_exists(unit_id):
    """
    检查 battery_unit 表中是否存在指定的 Unit_ID。
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT 1 FROM battery_unit WHERE "ID" = %s', (unit_id,))
    exists = cur.fetchone() is not None
    cur.close()
    conn.close()
    return exists

def check_unit_passed(unit_id):
    """
    Check if the unit has already passed by looking for a 'Pass' entry in pc_result.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT 1 FROM pc_result WHERE "Unit_ID" = %s AND "Result" = %s', (unit_id, 'Pass'))
    passed = cur.fetchone() is not None
    cur.close()
    conn.close()
    return passed

def save_result(employee_id, unit_id, check_time, result):
    """
    Insert a record into the pc_result table.
    Fields: Employee_ID, Unit_ID, Check_Time, Result, Image_Path='N/A'
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(
        'INSERT INTO pc_result ("Employee_ID", "Unit_ID", "Check_Time", "Result", "Image_Path") '
        'VALUES (%s, %s, %s, %s, %s)',
        (employee_id, unit_id, check_time, result, 'N/A')
    )
    conn.commit()
    cur.close()
    conn.close()