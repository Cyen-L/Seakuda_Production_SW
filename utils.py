# Import Libraries
import configparser
import csv
import os
import sys
from datetime import datetime

# Define constants for serial communication parameters
BAUDRATES = [4800, 9600, 19200, 38400, 115200]
BYTESIZES = [5, 6, 7, 8]
PARITIES = ['NONE', 'EVEN', 'ODD', 'MARK', 'SPACE']
STOPBITS = [1, 1.5, 2]

# Define constants for file paths of parts and results CSV files
PARTS_CSV = 'parts.csv'
RESULT_CSV = 'result.csv'
WORK_ORDER_CSV = 'work_order.csv'

# Define constants for headers used in parts and results CSV files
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

# Define constants for measurement intervals and chart duration for data visualization
MEASURE_INTERVAL = 0.5
CHART_DURATION = 60
MAX_POINTS = int(CHART_DURATION / MEASURE_INTERVAL)


def _app_base_dir():
    """
    Return the directory that holds config.ini in both source and frozen builds.
    """

    # When frozen by PyInstaller, use the executable's directory; otherwise use this file's directory.
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def load_db_config():
    """
    Read database settings from config.ini. Returns None if unavailable or invalid.
    """

    # Create a ConfigParser and attempt to read config.ini from the application directory.
    config = configparser.ConfigParser()
    if not config.read(os.path.join(_app_base_dir(), 'config.ini')):
        return None

    # Parse the database settings, returning None if any required value is missing or invalid.
    try:
        return {
            'host': config.get('database', 'host'),
            'port': config.getint('database', 'port'),
            'database': config.get('database', 'database'),
            'user': config.get('database', 'user'),
            'password': config.get('database', 'password'),
        }
    except (configparser.Error, ValueError):
        return None


def load_part_params(part_id):
    """
    * Load part parameters from parts.csv based on the provided part_id.
    * Returns a dictionary of part parameters if found, otherwise returns None.
    * Used in tab_measurement.py to load part parameters from parts.csv.
    """

    try:

        # Read the parts.csv file and search for the specified part_id, returning the corresponding parameters as a dictionary.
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
    # Handle exceptions that may occur during file reading or parsing by returning None, indicating that the part parameters could not be loaded.
    except Exception:
        return None
    
    return None

def load_work_orders():
    """
    * Load work orders from work_order.csv.
    * Returns a list of tuples (work_order_id, count) where count is not zero.
    * Used in tab_measurement.py to load work orders from work_order.csv.
    """

    # Initialize an empty list to hold work orders with non-zero counts
    orders = []

    try:

        # Read the work_order.csv file and collect work orders with a count that is not zero
        with open(WORK_ORDER_CSV, 'r') as f:
            reader = csv.DictReader(f)
            for row in reader:
                if row['count'] != '0':
                    orders.append((row['work_order_id'], int(row['count'])))

    # Handle exceptions that may occur during file reading or parsing by returning an empty list, indicating that no work orders could be loaded.
    except Exception:
        pass

    return orders

def update_work_order(work_order_id, delta=-1):
    """
    * Update the count of a specific work order in work_order.csv by the specified delta.
    * If the work order is found, its count is modified by delta (default is -1).
    * Used in tab_measurement.py to update work order counts after a test is completed.
    """

    # Initialize an empty list to hold all rows from the CSV file
    rows = []

    # Read the work_order.csv file
    with open(WORK_ORDER_CSV, 'r', newline='', encoding='utf-8') as f:
        reader = csv.reader(f)

        # Read the header row and append it to the rows list
        header = next(reader)
        rows.append(header)

        # Iterate through each row in the CSV file to find the specified work order and update its count
        for row in reader:
            if row[0].strip() == work_order_id:
                # 修改 count
                new_count = int(row[1]) + delta
                row[1] = str(new_count)
            rows.append(row)

    # Write the updated rows back to the work_order.csv file
    with open(WORK_ORDER_CSV, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerows(rows)
        
def get_all_part_ids():
    """
    * Load all part IDs from parts.csv.
    * Returns a list of part IDs.
    * Used in tab_measurement.py to populate the part ID selection dropdown.
    """

    # Initialize an empty list to hold part IDs
    part_ids = []

    try:

        # Read the parts.csv file
        with open(PARTS_CSV, 'r') as f:
            reader = csv.DictReader(f)

            # Iterate through each row in the CSV file and collect the part IDs into the part_ids list
            for row in reader:
                part_ids.append(row['part_id'])

    # Handle exceptions that may occur during file reading or parsing by returning an empty list, indicating that no part IDs could be loaded.
    except Exception:
        pass

    return part_ids


def save_test_result(part_params, serial_number, employee_id, work_order_id, results_list, voltage_list, voltage_max, voltage_min, voltage_mean, voltage_range, voltage_sd, voltage_cv,resistance_list,resistance_max, resistance_min, resistance_mean, resistance_range, resistance_sd, resistance_cv):
    """
    * Save the test result to result.csv.
    * The function appends a new row to the CSV file with the provided test result data.
    * Used in tab_measurement.py to save test results after a test is completed.
    """

    # Get the current date and time for the test result entry
    now = datetime.now()

    # Create a dictionary representing the row to be written to result.csv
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

        # Read the result.csv file to verify if it exists
        with open(RESULT_CSV, 'r') as f:
            file_exists = True

    # Handle the case where the result.csv file does not exist by setting file_exists to False
    except FileNotFoundError:
        file_exists = False

    # Write the new test result row to result.csv, creating the file with headers if it does not exist
    with open(RESULT_CSV, 'a', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=RESULT_HEADER)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)