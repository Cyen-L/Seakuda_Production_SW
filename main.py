# -*- coding: utf-8 -*-
"""
main.py
PyQt5 GUI with two tabs: Run and Log.

- Run:  parameters (Employee, Serial Number 1..N, Timestamp) + Start / Stop
- Log:  shows all run logs
- A run handles one batch: a background thread waits for an Excel file to appear in
  the configured folder (files already there when Start was pressed are ignored),
  parses it and uploads the result to PostgreSQL. The run then ends by itself; on a
  successful write the serial numbers are cleared and the cursor goes back to
  Serial Number 1.
"""

import os
import sys
import glob
import json
import shutil
import traceback
import configparser
from datetime import datetime

import pandas as pd
from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QTabWidget, QVBoxLayout, QHBoxLayout,
    QFormLayout, QLabel, QLineEdit, QComboBox, QPushButton, QPlainTextEdit,
    QGroupBox, QMessageBox, QFileDialog
)

# =============================================================================
# Paths / configuration file
# =============================================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, 'config.ini')

DEFAULT_CONFIG = """[Scan]
; Folder to scan (relative paths are resolved against the config.ini directory)
folder = ./scan
; File pattern to pick up (e.g. *.xls / *.xlsx / BAT*.xls)
file_pattern = *.xls
; Scan interval in seconds
interval_seconds = 5
; After processing: move the file or delete it. If both are false the file is
; kept in place but will never be processed twice.
move_after_process = true
processed_folder = ./processed
delete_after_process = false

[Products]
; Folder holding one JSON layout file per product. The "id" inside each file must
; match product.id in the database.
dir = ./products

[PostgreSQL]
; Source of the employee dropdown, and target of the weld upload
host = 127.0.0.1
port = 5432
user = postgres
password =
database = production_db
employee_table = employee
employee_id_column = id
employee_name_column = name
; Extra WHERE condition for the employee dropdown. This is the welding station, so
; only employees with welding access are listed. Leave empty to list everybody.
employee_filter = wd_access = TRUE

[App]
; Maximum number of lines kept in the Log tab
log_max_lines = 5000
"""


def load_config():
    """Read config.ini, creating a default one when it does not exist yet."""
    if not os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            f.write(DEFAULT_CONFIG)
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_FILE, encoding='utf-8')
    # Make sure the sections we rely on always exist
    for section in ('Scan', 'Products', 'PostgreSQL', 'App'):
        if not cfg.has_section(section):
            cfg.add_section(section)
    return cfg


def resolve_path(p):
    """Relative path -> absolute path based on the config.ini directory."""
    if not p:
        return p
    if os.path.isabs(p):
        return p
    return os.path.normpath(os.path.join(BASE_DIR, p))


# =============================================================================
# Excel layout / product layout definitions
# =============================================================================

# Column names of the exported Excel (order must match the file, 19 columns)
COLUMNS = [
    'Welding_Location', 'X_Coordinate', 'Y_Coordinate', 'Z_Coordinate', 'R_Coordinate',
    'Welding_Time', 'Model_Number', 'Data_Type', 'Standard_Number', 'Power_Code',
    'Peak_Current_KA', 'Average_Current_KA', 'Peak_Voltage_V', 'Average_Voltage_V',
    'Power_KW', 'Resistance_mO', 'Pressure_1_N', 'Pressure_2_N', 'Result',
]

# Product layouts are not hard-coded any more: one JSON file per product, in the
# folder given by [Products] dir in config.ini.
#   {
#     "id": "BAT28", "name": "BAT28", "cell_count": 28,
#     "units": [ [ [[y_min, y_max], [z_min, z_max]], ... 28 entries ], [ ... ] ]
#   }
# Each entry of "units" is one battery unit, so its length is also the number of
# serial numbers the operator has to enter. At run time the first serial number is
# looked up in the database to get the product id, which selects the layout.


def get_products_dir(cfg):
    return resolve_path(cfg.get('Products', 'dir', fallback='./products'))


def load_products(cfg):
    """Scan the products folder and return ({product_id: layout}, [errors])."""
    folder = get_products_dir(cfg)
    products, errors = {}, []
    if not os.path.isdir(folder):
        return products, [f'products folder not found: {folder}']

    for path in sorted(glob.glob(os.path.join(folder, '*.json'))):
        name = os.path.basename(path)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            errors.append(f'{name} could not be read: {e}')
            continue

        if not data.get('units'):
            errors.append(f'{name} has no "units"')
            continue

        pid = data.get('id') or os.path.splitext(name)[0]
        products[pid] = data

    return products, errors


def fetch_product_for_serial(cfg, serial):
    """Serial number -> product_id (battery_unit -> work_order -> product).

    Returns None when the serial number is not a known battery unit.
    """
    import psycopg2

    conn = psycopg2.connect(**build_pg_dsn(cfg))
    try:
        with conn.cursor() as cur:
            cur.execute(
                'SELECT wo.product_id'
                ' FROM battery_unit bu'
                ' JOIN work_order wo ON wo.id = bu.wo_id'
                ' WHERE bu.id = %s',
                (serial,),
            )
            row = cur.fetchone()
            return row[0] if row else None
    finally:
        conn.close()


def process_excel(filepath, params, units):
    """
    Read one Excel file and return the processed DataFrame.

    params: {'serials': [serial of group 1, serial of group 2, ...], 'employee_id'}
    """
    if not units or not any(units):
        raise ValueError('the current product has no usable layout, '
                         'check the "units" field of products/*.json')

    if len(params['serials']) != len(units):
        raise ValueError(
            f'got {len(params["serials"])} serial numbers but the product has '
            f'{len(units)} groups'
        )

    df = pd.read_excel(filepath)
    df = df.dropna(axis=1)

    if len(df.columns) != len(COLUMNS):
        raise ValueError(
            f'column count mismatch: the file has {len(df.columns)} columns, '
            f'{len(COLUMNS)} expected. Actual columns = {list(df.columns)}'
        )
    df.columns = COLUMNS

    # ---------- welding position matching ----------
    # Group k of "units" belongs to the k-th serial number
    serials = params['serials']

    df['Welding_Number'] = None
    for group_idx, group in enumerate(units, start=1):          # 1..N groups
        for unit_idx, ((y_min, y_max), (z_min, z_max)) in enumerate(group, start=1):
            mask = (
                (df['Y_Coordinate'] >= y_min) & (df['Y_Coordinate'] <= y_max) &
                (df['Z_Coordinate'] >= z_min) & (df['Z_Coordinate'] <= z_max)
            )
            df.loc[mask, 'Welding_Number'] = f"{group_idx}-{unit_idx}"

    for group_idx, serial in enumerate(serials, start=1):
        mask = df['Welding_Number'].str.startswith(f'{group_idx}-', na=False)
        df.loc[mask, 'Model_Number'] = serial

    # Drop the "<group>-" prefix, keep only the position number inside the group
    df['Welding_Number'] = df['Welding_Number'].str.split('-').str[-1]
    df['Welding_Number'] = df['Welding_Number'].str.zfill(2) + df['Welding_Location'].astype(str).str[0]
    # dropna=False matters: otherwise rows whose group key is empty are dropped from
    # the groupby, cumcount returns NaN, the whole column turns into float and
    # astype(str) yields numbers such as "01L1.0"
    seq = df.groupby(['Model_Number', 'Welding_Number'], dropna=False).cumcount() + 1
    df['Welding_Number'] = df['Welding_Number'].astype(str) + seq.astype(str)
    # ---------------------------------------------

    # Attach the parameters of this run so they can be stored together
    df['EmployeeID'] = params.get('employee_id', '')
    df['Timestamp'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    df['Source_File'] = os.path.basename(filepath)

    return df


def build_pg_dsn(cfg):
    """[PostgreSQL] section -> arguments for psycopg2.connect."""
    return dict(
        host=cfg.get('PostgreSQL', 'host', fallback='127.0.0.1'),
        port=cfg.getint('PostgreSQL', 'port', fallback=5432),
        user=cfg.get('PostgreSQL', 'user', fallback='postgres'),
        password=cfg.get('PostgreSQL', 'password', fallback=''),
        dbname=cfg.get('PostgreSQL', 'database', fallback='production_db'),
        connect_timeout=5,
    )


def fetch_employees(cfg):
    """Load the employee list from PostgreSQL, returns [(id, name), ...].

    The optional [PostgreSQL] employee_filter is appended as a WHERE clause so a
    station only lists the employees allowed to work there. This tool is the
    welding station, so it filters on wd_access.
    """
    import psycopg2

    table = cfg.get('PostgreSQL', 'employee_table', fallback='employee')
    id_col = cfg.get('PostgreSQL', 'employee_id_column', fallback='id')
    name_col = cfg.get('PostgreSQL', 'employee_name_column', fallback='name')
    where = cfg.get('PostgreSQL', 'employee_filter', fallback='').strip()

    sql = f'SELECT {id_col}, {name_col} FROM {table}'
    if where:
        sql += f' WHERE {where}'
    sql += f' ORDER BY {id_col}'

    conn = psycopg2.connect(**build_pg_dsn(cfg))
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            return [(row[0], row[1]) for row in cur.fetchall()]
    finally:
        conn.close()


# Optional pre-run checks, configured per product in products/*.json: a record in the
# given table means the battery unit already passed that test.
# (layout key, table, label)
STATION_CHECKS = (
    ('pc_result_check', 'pc_result', 'PC'),
    ('bs_result_check', 'bs_result', 'BS'),
)


def enabled_station_checks(product):
    """Which station result tables must already hold a record for every serial.

    Read from the product layout, so each product only lists what it really goes
    through. A missing (or falsy) key means "do not check that table" - BAT04 does
    not go through PC, so its file sets pc_result_check to false.
    """
    enabled = {}
    for key, table, label in STATION_CHECKS:
        if product.get(key):
            enabled[label] = table
    return enabled


def find_missing_station_results(cfg, serials, tables):
    """Return [(label, serial), ...] for serials with no record in the given table."""
    import psycopg2

    if not tables or not serials:
        return []

    missing = []
    conn = psycopg2.connect(**build_pg_dsn(cfg))
    try:
        with conn.cursor() as cur:
            for label, table in tables.items():
                cur.execute(f'SELECT DISTINCT unit_id FROM {table} WHERE unit_id = ANY(%s)',
                            (list(serials),))
                found = {row[0] for row in cur.fetchall()}
                missing.extend((label, s) for s in serials if s not in found)
    finally:
        conn.close()
    return missing


def find_already_passed(cfg, serials):
    """Return the serial numbers that already have wd_result.pass = TRUE.

    Such a unit is finished and must not be welded again.
    """
    import psycopg2

    if not serials:
        return []

    conn = psycopg2.connect(**build_pg_dsn(cfg))
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT unit_id FROM wd_result'
                        ' WHERE pass AND unit_id = ANY(%s)',
                        (list(serials),))
            return sorted(row[0] for row in cur.fetchall())
    finally:
        conn.close()


# Each welding position appears as L1/L2/R1/R2 in the file, i.e. 4 detail rows.
# Used as the expected record count when deciding "pass".
WELDS_PER_POSITION = 4

WD_DETAIL_COLUMNS = (
    'wd_result_id, wd_num, welding_location, x_coordinate, y_coordinate, z_coordinate,'
    ' r_coordinate, welding_time, data_type, standard_number, power_code,'
    ' peak_current_ka, average_current_ka, peak_voltage_v, average_voltage_v,'
    ' power_kw, resistance_mo, pressure_1_n, pressure_2_n, result'
)


class UnitAlreadyPassed(Exception):
    """The unit already has pass=TRUE in wd_result, so it is never overwritten."""


def _write_unit(conn, unit_id, part, welding_time, produced_time, employee_id, expected):
    """Write one unit: one wd_result row plus all wd_detail rows, in its own transaction.

    unit_id here is the serial number the operator entered; it is the value stored
    in wd_result.unit_id.
    """
    from psycopg2.extras import execute_values

    all_ok = bool((part['Result'].astype(str) == 'OK').all())
    count_ok = expected is not None and len(part) == expected
    passed = all_ok and count_ok

    with conn:                                  # one transaction per unit
        with conn.cursor() as cur:
            cur.execute('SELECT pass FROM wd_result WHERE unit_id = %s', (unit_id,))
            row = cur.fetchone()
            if row is not None and row[0]:
                raise UnitAlreadyPassed('already pass=TRUE')

            cur.execute(
                'INSERT INTO wd_result (unit_id, employee_id, produced_time, pass)'
                ' VALUES (%s, %s, %s, %s)'
                ' ON CONFLICT (unit_id) DO UPDATE SET'
                '   employee_id = EXCLUDED.employee_id,'
                '   produced_time = EXCLUDED.produced_time,'
                '   pass = EXCLUDED.pass'
                ' RETURNING id',
                (unit_id, employee_id, produced_time, passed),
            )
            wd_result_id = cur.fetchone()[0]
            cur.execute('DELETE FROM wd_detail WHERE wd_result_id = %s', (wd_result_id,))

            # astype(object) converts numpy scalars to native Python types,
            # because psycopg2 cannot adapt numpy values
            clean = part.astype(object).where(pd.notna(part), None)
            rows = [
                (
                    wd_result_id,
                    str(r['Welding_Number']),
                    r['Welding_Location'],
                    r['X_Coordinate'], r['Y_Coordinate'], r['Z_Coordinate'], r['R_Coordinate'],
                    welding_time.loc[idx].to_pydatetime(),
                    r['Data_Type'], r['Standard_Number'], r['Power_Code'],
                    r['Peak_Current_KA'], r['Average_Current_KA'],
                    r['Peak_Voltage_V'], r['Average_Voltage_V'], r['Power_KW'],
                    r['Resistance_mO'], r['Pressure_1_N'], r['Pressure_2_N'],
                    r['Result'],
                )
                for idx, r in clean.iterrows()
            ]
            execute_values(cur, f'INSERT INTO wd_detail ({WD_DETAIL_COLUMNS}) VALUES %s', rows)


def upload_to_db(df, cfg, expected_counts):
    """
    Write the processed rows to wd_result / wd_detail, one transaction per unit.

    expected_counts: {unit_id: expected number of detail rows}
                     (= number of positions in that group * WELDS_PER_POSITION)
    Returns (list of written units, [(unit_id, reason), ...], number of dropped rows).
    Rows that did not match a welding position have no wd_num, so they are dropped.
    """
    import psycopg2
    from psycopg2.extras import execute_values  # noqa: F401  (used in _write_unit)

    matched = df[df['Welding_Number'].notna()]
    dropped = len(df) - len(matched)
    if matched.empty:
        return [], [], dropped

    welding_time = pd.to_datetime(matched['Welding_Time'],
                                  format='%Y-%m-%d_%H:%M:%S', errors='coerce')
    if welding_time.isna().any():
        bad = list(matched.loc[welding_time.isna(), 'Welding_Time'].astype(str).unique()[:3])
        raise ValueError(f'Welding_Time could not be parsed, for example: {bad}')

    produced_time = pd.to_datetime(str(matched['Timestamp'].iloc[0])).to_pydatetime()
    employee_id = str(matched['EmployeeID'].iloc[0])

    written, problems = [], []
    conn = psycopg2.connect(**build_pg_dsn(cfg))
    try:
        # Model_Number holds the serial number of each unit at this point
        for unit_id, part in matched.groupby('Model_Number', sort=False):
            unit_id = str(unit_id)
            try:
                _write_unit(conn, unit_id, part, welding_time, produced_time,
                            employee_id, expected_counts.get(unit_id))
            except UnitAlreadyPassed as e:
                conn.rollback()
                problems.append((unit_id, str(e)))
            except (psycopg2.OperationalError, psycopg2.InterfaceError):
                raise                            # connection trouble: let the caller retry
            except Exception as e:
                conn.rollback()
                problems.append((unit_id, f'{type(e).__name__}: {e}'))
            else:
                written.append(unit_id)
    finally:
        conn.close()

    return written, problems, dropped


# =============================================================================
# Background scanner thread
# =============================================================================
class ScannerWorker(QThread):
    """Wait for the next file to show up, process it, then end the run.

    One run handles exactly one file: a batch is one exported Excel file plus the
    serial numbers typed before Start. Files that were already in the folder when
    Start was pressed belong to an earlier batch and are left alone.
    """

    sig_log = pyqtSignal(str, str)          # level, message
    sig_done = pyqtSignal(bool)             # True when at least one unit was written

    def __init__(self, cfg, params, units, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._params = params
        self._units = units
        self._running = False
        self._preexisting = set()           # files already present when the run started

    # ---- called from outside ----
    def stop(self):
        self._running = False

    # ---- thread body ----
    def run(self):
        self._running = True
        cfg = self._cfg

        folder = resolve_path(cfg.get('Scan', 'folder', fallback='./scan'))
        pattern = cfg.get('Scan', 'file_pattern', fallback='*.xls')
        interval = cfg.getfloat('Scan', 'interval_seconds', fallback=5.0)

        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            self.sig_log.emit('ERROR', f'cannot create scan folder {folder}: {e}')
            return

        # Snapshot what is already there: only files that turn up later belong to this
        # batch and are processed
        self._preexisting = {
            os.path.abspath(p) for p in glob.glob(os.path.join(folder, pattern))
            if not os.path.basename(p).startswith(('~$', '.'))
        }
        if self._preexisting:
            self.sig_log.emit('WARN', 'ignoring file(s) already in the folder: '
                                      + ', '.join(sorted(os.path.basename(p)
                                                         for p in self._preexisting)))

        self.sig_log.emit('INFO', f'scanner started | folder: {folder} | '
                                  f'pattern: {pattern} | interval: {interval}s | '
                                  f'waiting for a new file')

        while self._running:
            try:
                self._scan_once(folder, pattern)
            except Exception:
                self.sig_log.emit('ERROR', 'scan failed:\n' + traceback.format_exc())

            # interruptible wait so Stop takes effect immediately
            waited = 0.0
            while self._running and waited < interval:
                self.msleep(100)
                waited += 0.1

        self.sig_log.emit('INFO', 'run finished, scanner stopped.')

    # ---- one scan pass ----
    def _scan_once(self, folder, pattern):
        for fp in sorted(glob.glob(os.path.join(folder, pattern))):
            if not self._running:
                return
            name = os.path.basename(fp)
            # skip Excel temporary files, hidden files and leftovers from earlier runs
            if name.startswith('~$') or name.startswith('.'):
                continue
            if os.path.abspath(fp) in self._preexisting:
                continue

            self._process(fp)
            return                          # one file per run

    # ---- process a single file ----
    def _process(self, filepath):
        name = os.path.basename(filepath)
        self.sig_log.emit('INFO', f'new file found: {name}, processing...')
        try:
            df = process_excel(filepath, self._params, self._units)
            expected = {
                serial: len(group) * WELDS_PER_POSITION
                for serial, group in zip(self._params['serials'], self._units)
            }
            written, problems, dropped = upload_to_db(df, self._cfg, expected)
        except Exception:
            self.sig_log.emit('ERROR', f'processing failed: {name}\n' + traceback.format_exc())
            self.sig_done.emit(False)
            self._running = False           # end the run, the file stays in place
            return

        if dropped:
            self.sig_log.emit('WARN', f'{name}: {dropped} rows did not match any welding '
                                      f'position and were dropped')
        for unit_id, reason in problems:
            self.sig_log.emit('ERROR', f'{name}: unit {unit_id} not written - {reason}')

        if not written:
            self.sig_log.emit('ERROR', f'nothing was written for {name}, '
                                       f'the file stays in the folder for inspection')
            self.sig_done.emit(False)
            self._running = False
            return

        self.sig_log.emit('SUCCESS', f'processed and uploaded: {name} '
                                     f'({len(df)} rows, {len(written)}/{len(self._units)} units)')
        self._post_process(filepath)
        self.sig_done.emit(True)
        self._running = False               # one file per run

    # ---- what to do with the file afterwards ----
    def _post_process(self, filepath):
        cfg = self._cfg
        name = os.path.basename(filepath)

        if cfg.getboolean('Scan', 'delete_after_process', fallback=False):
            try:
                os.remove(filepath)
                self.sig_log.emit('INFO', f'deleted file: {name}')
            except OSError as e:
                self.sig_log.emit('WARN', f'could not delete {name}: {e}')

        elif cfg.getboolean('Scan', 'move_after_process', fallback=False):
            dst_dir = resolve_path(cfg.get('Scan', 'processed_folder', fallback='./processed'))
            try:
                os.makedirs(dst_dir, exist_ok=True)
                dst = os.path.join(dst_dir, name)
                if os.path.exists(dst):     # never overwrite an existing archive
                    base, ext = os.path.splitext(name)
                    dst = os.path.join(dst_dir, f"{base}_{datetime.now():%Y%m%d%H%M%S}{ext}")
                shutil.move(filepath, dst)
                self.sig_log.emit('INFO', f'archived: {name} -> {dst}')
            except OSError as e:
                self.sig_log.emit('WARN', f'could not archive {name}: {e}')


# =============================================================================
# Main window
# =============================================================================
class MainWindow(QMainWindow):

    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.worker = None
        self.products = {}                  # product_id -> layout
        self._run_succeeded = False         # did the last run write anything?

        self.setWindowTitle('Welding Data Tool')
        self.resize(880, 620)

        self._build_ui()

        # Read-only timestamp field, refreshed once per second
        self._ts_timer = QTimer(self)
        self._ts_timer.setInterval(1000)
        self._ts_timer.timeout.connect(self._tick_timestamp)
        self._ts_timer.start()
        self._tick_timestamp()

        self.log('INFO', 'application started.')
        self.log('INFO', f'config file: {CONFIG_FILE}')
        folder = resolve_path(self.cfg.get('Scan', 'folder', fallback='./scan'))
        self.log('INFO', f'scan folder: {folder}')
        self._load_products()
        self._load_employees()
        self._refresh_status('Idle')

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        tabs = QTabWidget()
        tabs.addTab(self._build_run_tab(), '  Run  ')
        tabs.addTab(self._build_log_tab(), '  Log  ')
        self.setCentralWidget(tabs)

        self.statusBar().showMessage('Ready')

    # ---- Run tab ----
    def _build_run_tab(self):
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(18)

        # ----- parameters -----
        # Layout: [Employee form] + [dynamic Serial Number area] + [Product / Timestamp]
        box = QGroupBox('Parameters')
        box_layout = QVBoxLayout(box)
        box_layout.setSpacing(12)

        self.cmb_emp = QComboBox()
        self.cmb_emp.setMinimumWidth(240)
        emp_form = self._make_form()
        emp_form.addRow('Employee :', self.cmb_emp)
        box_layout.addLayout(emp_form)

        # Serial Number area, rebuilt whenever the product changes
        # (see _rebuild_serial_fields)
        self.serial_box = QWidget()
        self.serial_form = self._make_form()
        self.serial_form.setContentsMargins(0, 0, 0, 0)
        self.serial_box.setLayout(self.serial_form)
        box_layout.addWidget(self.serial_box)

        self.ed_ts = QLineEdit()
        self.ed_product = QLineEdit()
        self.ed_ts.setReadOnly(True)
        self.ed_ts.setToolTip('read-only, follows the system clock; '
                              'the value used is taken when a file is processed')
        self.ed_product.setReadOnly(True)
        self.ed_product.setToolTip('product resolved from the database by serial number')
        info_form = self._make_form()
        info_form.addRow('Product :', self.ed_product)
        info_form.addRow('Timestamp :', self.ed_ts)
        box_layout.addLayout(info_form)

        self._box_layout = box_layout
        self.serial_edits = []
        self._rebuild_serial_fields(1)

        root.addWidget(box)

        # ----- buttons -----
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        self.btn_start = QPushButton('Start')
        self.btn_stop = QPushButton('Stop')
        self.btn_start.setFixedSize(140, 44)
        self.btn_stop.setFixedSize(140, 44)
        self.btn_start.setStyleSheet(
            'QPushButton{background:#2e8b57;color:white;font-size:15px;font-weight:bold;'
            'border-radius:6px;} QPushButton:hover{background:#38a169;}'
            'QPushButton:disabled{background:#bfbfbf;}'
        )
        self.btn_stop.setStyleSheet(
            'QPushButton{background:#c0392b;color:white;font-size:15px;font-weight:bold;'
            'border-radius:6px;} QPushButton:hover{background:#e04b3a;}'
            'QPushButton:disabled{background:#bfbfbf;}'
        )
        self.btn_stop.setEnabled(False)

        self.btn_start.clicked.connect(self.on_start)
        self.btn_stop.clicked.connect(self.on_stop)

        btn_row.addWidget(self.btn_start)
        btn_row.addSpacing(20)
        btn_row.addWidget(self.btn_stop)
        btn_row.addStretch(1)
        root.addLayout(btn_row)

        # ----- status -----
        self.lbl_status = QLabel('Status: Idle')
        self.lbl_status.setAlignment(Qt.AlignCenter)
        f = QFont()
        f.setPointSize(11)
        self.lbl_status.setFont(f)
        self.lbl_status.setStyleSheet('color:#555;')
        root.addWidget(self.lbl_status)

        root.addStretch(1)
        return page

    # ---- Log tab ----
    def _build_log_tab(self):
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(12, 12, 12, 12)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(
            self.cfg.getint('App', 'log_max_lines', fallback=5000)
        )
        mono = QFont('Consolas')
        mono.setStyleHint(QFont.Monospace)
        mono.setPointSize(10)
        self.log_view.setFont(mono)
        self.log_view.setStyleSheet(
            'QPlainTextEdit{background:#1e1e1e;color:#dcdcdc;border:1px solid #333;}'
        )
        root.addWidget(self.log_view)

        row = QHBoxLayout()
        row.addStretch(1)

        btn_clear = QPushButton('Clear Log')
        btn_save = QPushButton('Export Log')
        btn_clear.clicked.connect(self.log_view.clear)
        btn_save.clicked.connect(self.on_save_log)
        row.addWidget(btn_clear)
        row.addWidget(btn_save)
        root.addLayout(row)

        return page

    # ------------------------------------------------- employee / product / time
    def _load_employees(self):
        """Fill the dropdown from PostgreSQL; fall back to manual entry on failure."""
        self.cmb_emp.clear()
        try:
            rows = fetch_employees(self.cfg)
        except Exception as e:
            self.cmb_emp.setEditable(True)
            self.log('ERROR', f'could not load the employee list, '
                              f'falling back to manual entry: {e}')
            return

        if not rows:
            self.cmb_emp.setEditable(True)
            self.log('WARN', 'the employee table is empty, falling back to manual entry.')
            return

        self.cmb_emp.setEditable(False)
        for emp_id, emp_name in rows:
            label = f'{emp_id} - {emp_name}' if emp_name else str(emp_id)
            self.cmb_emp.addItem(label, emp_id)
        self.log('INFO', f'loaded {len(rows)} employees from the database.')

    def _current_employee(self):
        """Selected employee id (falls back to the text when the box is editable)."""
        data = self.cmb_emp.currentData()
        if data is not None:
            return str(data)
        return self.cmb_emp.currentText().strip()

    def _tick_timestamp(self):
        self.ed_ts.setText(datetime.now().strftime('%Y-%m-%d %H:%M:%S'))

    # ------------------------------------------------------------ product lookup
    def _load_products(self):
        """Load the product layout JSON files."""
        self.products, errors = load_products(self.cfg)
        for msg in errors:
            self.log('ERROR', f'product layout: {msg}')
        if self.products:
            self.log('INFO', f'loaded product layouts: {", ".join(sorted(self.products))}')
            for pid, product in sorted(self.products.items()):
                checks = ', '.join(sorted(enabled_station_checks(product))) or 'none'
                self.log('INFO', f'  {pid}: pre-run checks = {checks}')
        else:
            self.log('WARN', f'no usable product layout, folder: {get_products_dir(self.cfg)}')

    def _lookup_product(self, serial):
        """Serial number -> (product_id, layout). Raises when it cannot be resolved."""
        pid = fetch_product_for_serial(self.cfg, serial)
        if not pid:
            raise LookupError(f'battery unit {serial} was not found in the database')
        product = self.products.get(pid)
        if not product:
            raise LookupError(f'product {pid} has no layout file '
                              f'({get_products_dir(self.cfg)})')
        return pid, product

    def _make_form(self):
        f = QFormLayout()
        f.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        f.setHorizontalSpacing(16)
        f.setVerticalSpacing(12)
        return f

    def _rebuild_serial_fields(self, count, texts=None):
        """Rebuild the serial number inputs to match the group count of the product.

        Existing values are kept where possible.
        """
        texts = list(texts or [])
        self._box_layout.removeWidget(self.serial_box)
        self.serial_box.deleteLater()

        self.serial_box = QWidget()
        self.serial_form = self._make_form()
        self.serial_form.setContentsMargins(0, 0, 0, 0)
        self.serial_box.setLayout(self.serial_form)

        self.serial_edits = []
        for i in range(count):
            ed = QLineEdit()
            if i < len(texts):
                ed.setText(texts[i])
            if count == 1:
                ed.setPlaceholderText('enter the serial number, press Enter')
            elif i == count - 1:
                ed.setPlaceholderText('press Enter to start scanning')
            else:
                ed.setPlaceholderText('press Enter for the next field')
            ed.returnPressed.connect(lambda idx=i: self._on_serial_enter(idx))
            self.serial_form.addRow(f'Serial Number {i + 1} :', ed)
            self.serial_edits.append(ed)

        self._box_layout.insertWidget(1, self.serial_box)

    def _on_serial_enter(self, idx):
        """Enter pressed in a serial field.

        Serial Number 1 resolves the product and therefore decides how many fields
        are needed. Every following field is validated as soon as it is entered, so a
        typo is caught before Start is pressed. Pressing Enter in the last field
        starts the scan.
        """
        serial = self.serial_edits[idx].text().strip()

        if idx == 0:
            if serial:
                try:
                    pid, product = self._lookup_product(serial)
                except Exception as e:
                    self.ed_product.clear()
                    self.log('WARN', f'cannot resolve the product of serial number 1: {e}')
                    QMessageBox.warning(
                        self, 'Product not resolved',
                        f'{e}\n\nThe number of serial number fields cannot be '
                        f'determined yet.',
                    )
                    return
                if self.ed_product.text() != pid:
                    self.ed_product.setText(pid)
                    self.log('INFO', f'serial number 1 = {serial} -> product {pid}, '
                                     f'{len(product["units"])} serial numbers needed')
                    # Keep only Serial Number 1: the values after it belonged to the
                    # product that was resolved before and must not be carried over
                    self._rebuild_serial_fields(len(product['units']), [serial])
        elif serial:
            # Validate against the product that Serial Number 1 resolved
            try:
                pid, _ = self._lookup_product(serial)
            except Exception as e:
                self.log('WARN', f'serial number {idx + 1} ({serial}) rejected: {e}')
                QMessageBox.warning(self, 'Invalid serial number',
                                    f'Serial Number {idx + 1} ({serial}):\n\n{e}')
                return
            expected = self.ed_product.text()
            if expected and pid != expected:
                self.log('WARN', f'serial number {idx + 1} ({serial}) belongs to {pid}, '
                                 f'not {expected}')
                QMessageBox.warning(
                    self, 'Product mismatch',
                    f'Serial Number {idx + 1} ({serial}) belongs to product {pid}, '
                    f'which does not match {expected}.')
                return

        if idx + 1 < len(self.serial_edits):
            self.serial_edits[idx + 1].setFocus()
        else:
            self.on_start()

    # ------------------------------------------------------------------- logging
    def log(self, level, msg):
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        for line in str(msg).splitlines():
            self.log_view.appendPlainText(f'[{ts}] [{level.upper():<7}] {line}')
        # scroll to the bottom
        sb = self.log_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _refresh_status(self, text):
        self.lbl_status.setText(f'Status: {text}')
        self.statusBar().showMessage(text)

    def on_save_log(self):
        path, _ = QFileDialog.getSaveFileName(
            self, 'Export Log',
            os.path.join(BASE_DIR, f'log_{datetime.now():%Y%m%d_%H%M%S}.txt'),
            'Text (*.txt)'
        )
        if not path:
            return
        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(self.log_view.toPlainText())
            self.log('INFO', f'log exported: {path}')
        except OSError as e:
            QMessageBox.critical(self, 'Export failed', str(e))

    # ----------------------------------------------------------------- start/stop
    def on_start(self):
        if self.worker and self.worker.isRunning():
            return

        self._run_succeeded = False

        # Reload the config so edits to config.ini do not require a restart
        self.cfg = load_config()

        # The dropdown was empty because the database was unreachable at start up;
        # give it another try now.
        if self.cmb_emp.count() == 0:
            self._load_employees()

        # Collect parameters. Timestamp is not a parameter: it is taken from the
        # clock when a file is processed.
        serials = [ed.text().strip() for ed in self.serial_edits]
        employee_id = self._current_employee()
        params = {'serials': serials, 'employee_id': employee_id}

        # Required fields
        missing = [f'Serial Number {i + 1}' for i, v in enumerate(serials) if not v]
        if not employee_id:
            missing.append('Employee')
        if missing:
            QMessageBox.warning(self, 'Incomplete parameters',
                                'Please fill in the following:\n\n  ' + '\n  '.join(missing))
            return

        # The serial numbers must be distinct. Repeating one would make two groups of
        # the product share a Model_Number, and their welds would be merged under a
        # single unit id.
        duplicates = sorted({s for s in serials if serials.count(s) > 1})
        if duplicates:
            QMessageBox.warning(
                self, 'Duplicate serial numbers',
                'The same serial number was entered more than once:\n\n  '
                + '\n  '.join(duplicates),
            )
            return

        # Resolve the product from the database using the serial numbers
        try:
            pid, product = self._lookup_product(serials[0])
            for serial in serials[1:]:
                other, _ = self._lookup_product(serial)
                if other != pid:
                    QMessageBox.warning(
                        self, 'Product mismatch',
                        f'{serial} belongs to product {other}, which does not match '
                        f'{pid} of {serials[0]}.',
                    )
                    return
        except LookupError as e:
            QMessageBox.warning(self, 'Product not resolved', str(e))
            return
        except Exception as e:
            QMessageBox.critical(self, 'Database error', f'product lookup failed:\n{e}')
            return

        units = product.get('units') or []
        if len(units) != len(serials):
            QMessageBox.warning(
                self, 'Wrong number of serial numbers',
                f'product {pid} needs {len(units)} serial numbers but there are '
                f'{len(serials)} input fields.\n'
                f'Press Enter once in Serial Number 1 to refresh the fields.',
            )
            return

        # A unit that already passed welding is finished and must not be welded again
        try:
            already = find_already_passed(self.cfg, serials)
        except Exception as e:
            QMessageBox.critical(self, 'Database error',
                                 f'wd_result lookup failed:\n{e}')
            return
        if already:
            self.log('WARN', 'already pass=TRUE: ' + ', '.join(already))
            QMessageBox.warning(
                self, 'Already passed welding',
                'These battery units already have pass=TRUE in wd_result:\n\n  '
                + '\n  '.join(already),
            )
            return

        # Some battery units must have passed an earlier station before welding
        tables = enabled_station_checks(product)
        try:
            missing = find_missing_station_results(self.cfg, serials, tables)
        except Exception as e:
            QMessageBox.critical(self, 'Database error',
                                 f'station result lookup failed:\n{e}')
            return
        if missing:
            self.log('WARN', 'missing station results: '
                             + ', '.join(f'{label}={serial}' for label, serial in missing))
            QMessageBox.warning(
                self, 'Missing station result',
                'These battery units have no record yet, so they have not passed that '
                'test:\n\n  ' + '\n  '.join(f'{label}: {serial}'
                                            for label, serial in missing),
            )
            return

        self.ed_product.setText(pid)

        self.log('INFO', '=' * 60)
        self.log('INFO', f'run started | product={pid} | employee={employee_id} | '
                         f'serials={", ".join(serials)}')

        self.worker = ScannerWorker(self.cfg, params, units)
        self.worker.sig_log.connect(self.log)
        self.worker.sig_done.connect(self._on_run_done)
        self.worker.finished.connect(self._on_worker_finished)
        self.worker.start()

        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self._set_inputs_enabled(False)
        self._refresh_status('Running...')

    def on_stop(self):
        if self.worker and self.worker.isRunning():
            self.log('INFO', 'stopping the scanner...')
            self.btn_stop.setEnabled(False)
            self._refresh_status('Stopping...')
            self.worker.stop()
            self.worker.wait(5000)
        self._after_stop()

    def _on_worker_finished(self):
        self._after_stop()

    def _on_run_done(self, success):
        self._run_succeeded = success

    def _after_stop(self):
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self._set_inputs_enabled(True)
        self._refresh_status('Idle')
        if self._run_succeeded:
            # The batch was written successfully, so start the next one from scratch
            self._run_succeeded = False
            for ed in self.serial_edits:
                ed.clear()
        # Ready for the next batch: put the cursor back on Serial Number 1
        if self.serial_edits:
            self.serial_edits[0].setFocus()
            self.serial_edits[0].selectAll()

    def _set_inputs_enabled(self, enabled):
        # Timestamp is a read-only display field, it is never disabled
        self.cmb_emp.setEnabled(enabled)
        for ed in self.serial_edits:
            ed.setEnabled(enabled)

    # -------------------------------------------------------------------- closing
    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(3000)
        event.accept()


# =============================================================================
def main():
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    win = MainWindow()
    win.show()
    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
