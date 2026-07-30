# utils.py
import csv
import os
from datetime import datetime

BAUDRATES = [4800, 9600, 19200, 38400, 115200]
BYTESIZES = [5, 6, 7, 8]
PARITIES = ['NONE', 'EVEN', 'ODD', 'MARK', 'SPACE']
STOPBITS = [1, 1.5, 2]

PARTS_CSV = 'parts.csv'
RESULT_CSV = 'result.csv'

PARTS_HEADER = ['part_id', 'cell_count', 'voltage_upper', 'voltage_lower',
                'resistance_upper', 'resistance_lower', 'duration']
RESULT_HEADER = [
    'date', 'time', 'part_id', 'serial_number', 'employee_id', 'work_order_id',
    'voltage_upper', 'voltage_lower', 'resistance_upper', 'resistance_lower', 'duration', 
    'voltage_range_threshold', 'voltage_sd_threshold', 'voltage_cv_threshold', 'resistance_range_threshold', 'resistance_sd_threshold', 'resistance_cv_threshold',
    'result',
    'voltage', 'voltage_max', 'voltage_min', 'voltage_mean', 'voltage_range', 'voltage_sd', 'voltage_cv',
    'resistance', 'resistance_max', 'resistance_min', 'resistance_mean', 'resistance_range', 'resistance_sd', 'resistance_cv'
]

MEASURE_INTERVAL = 0.5
CHART_DURATION = 60
MAX_POINTS = int(CHART_DURATION / MEASURE_INTERVAL)


def load_part_params(part_id):
    try:
        with open(PARTS_CSV, 'r') as f:
            reader = csv.DictReader(f)
            for row in reader:
                if row['part_id'] == part_id:
                    return {
                        'part_id': row['part_id'],
                        'cell_count': int(row['cell_count']),
                        'voltage_upper': float(row['voltage_upper']),
                        'voltage_lower': float(row['voltage_lower']),
                        'resistance_upper': float(row['resistance_upper']),
                        'resistance_lower': float(row['resistance_lower']),
                        'duration': float(row['duration']),
                        'voltage_range_threshold': float(row['voltage_range_threshold']),
                        'voltage_sd_threshold': float(row['voltage_sd_threshold']),
                        'voltage_cv_threshold': float(row['voltage_cv_threshold']),
                        'resistance_range_threshold': float(row['resistance_range_threshold']),
                        'resistance_sd_threshold': float(row['resistance_sd_threshold']),
                        'resistance_cv_threshold': float(row['resistance_cv_threshold'])
                    }
    except Exception:
        return None
    return None

# utils.py 新增
def load_work_orders():
    """读取 work_order.csv，返回 (work_order_id, count) 列表"""
    orders = []
    try:
        with open('work_order.csv', 'r') as f:
            reader = csv.DictReader(f)
            for row in reader:
                if row['count'] != '0':
                    orders.append((row['work_order_id'], int(row['count'])))
    except Exception:
        pass
    return orders

def update_work_order(work_order_id, delta=-1):
    filename = "work_order.csv"
    # 读取所有行到内存
    rows = []
    with open(filename, 'r', newline='', encoding='utf-8') as f:
        reader = csv.reader(f)
        header = next(reader)  # 读取标题行
        rows.append(header)

        for row in reader:
            if row[0].strip() == work_order_id:
                # 修改 count
                new_count = int(row[1]) + delta
                row[1] = str(new_count)
            rows.append(row)

    # 写回文件
    with open(filename, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerows(rows)
        
def get_all_part_ids():
    """返回 parts.csv 中所有 part_id 列表"""
    part_ids = []
    try:
        with open(PARTS_CSV, 'r') as f:
            reader = csv.DictReader(f)
            for row in reader:
                part_ids.append(row['part_id'])
    except Exception:
        pass
    return part_ids


def save_test_result(part_params, serial_number, employee_id, work_order_id, results_list, voltage_list, voltage_max, voltage_min, voltage_mean, voltage_range, voltage_sd, voltage_cv,resistance_list,resistance_max, resistance_min, resistance_mean, resistance_range, resistance_sd, resistance_cv):
    now = datetime.now()
    row = {
        'date': now.strftime("%Y-%m-%d"),
        'time': now.strftime("%H:%M:%S"),
        'part_id': part_params['part_id'],
        'serial_number': serial_number,
        'employee_id': employee_id,
        'work_order_id': work_order_id,
        'voltage_upper': part_params['voltage_upper'],
        'voltage_lower': part_params['voltage_lower'],
        'resistance_upper': part_params['resistance_upper'],
        'resistance_lower': part_params['resistance_lower'],
        'voltage_range_threshold': part_params['voltage_range_threshold'],
        'voltage_sd_threshold': part_params['voltage_sd_threshold'],
        'voltage_cv_threshold': part_params['voltage_cv_threshold'],
        'resistance_range_threshold': part_params['resistance_range_threshold'],
        'resistance_sd_threshold': part_params['resistance_sd_threshold'],
        'resistance_cv_threshold': part_params['resistance_cv_threshold'],
        'duration': part_params['duration'],
        'result': str(results_list),
        'voltage': str(voltage_list),
        'voltage_max': str(voltage_max),
        'voltage_min': str(voltage_min),
        'voltage_mean': str(voltage_mean),
        'voltage_range': str(voltage_range),
        'voltage_sd': str(voltage_sd),
        'voltage_cv': str(voltage_cv),
        'resistance': str(resistance_list),
        'resistance_max': str(resistance_max),
        'resistance_min': str(resistance_min),
        'resistance_mean': str(resistance_mean),
        'resistance_range': str(resistance_range),
        'resistance_sd': str(resistance_sd),
        'resistance_cv': str(resistance_cv)
    }
    try:
        with open(RESULT_CSV, 'r') as f:
            file_exists = True
    except FileNotFoundError:
        file_exists = False

    with open(RESULT_CSV, 'a', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=RESULT_HEADER)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)