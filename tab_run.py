# tab_run.py
"""The Run tab: batch parameters, the serial number fields and start/stop."""
from datetime import datetime

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
                             QLineEdit, QComboBox, QPushButton, QGroupBox, QMessageBox)

from config import load_config
from database import (fetch_employees, fetch_product_for_serial, find_already_passed,
                      find_missing_station_results)
from paths import resolve_path
from products import enabled_station_checks, get_products_dir, load_products
from scanner import ScannerWorker


class RunTab(QWidget):
    """Collect the parameters of one batch and run the scanner for one file."""

    log_signal = pyqtSignal(str, str)       # level, message
    status_signal = pyqtSignal(str)         # short status, shown in the status bar

    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.worker = None
        self.products = {}                  # product_id -> layout
        self._run_succeeded = False         # did the last run write anything?

        self.init_ui()

        # Read-only timestamp field, refreshed once per second
        self._ts_timer = QTimer(self)
        self._ts_timer.setInterval(1000)
        self._ts_timer.timeout.connect(self._tick_timestamp)
        self._ts_timer.start()
        self._tick_timestamp()

    def initialise(self):
        """Announce the scan folder, then load the layouts and the employee list."""
        folder = resolve_path(self.cfg.get('Scan', 'folder', fallback='./scan'))
        self._log('INFO', f'scan folder: {folder}')
        self._load_products()
        self._load_employees()
        self._refresh_status('Idle')

    # ------------------------------------------------------------------- UI
    def init_ui(self):
        root = QVBoxLayout(self)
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

    # ------------------------------------------------- employee / product / time
    def _load_employees(self):
        """Fill the dropdown from PostgreSQL; fall back to manual entry on failure."""
        self.cmb_emp.clear()
        try:
            rows = fetch_employees(self.cfg)
        except Exception as e:
            self.cmb_emp.setEditable(True)
            self._log('ERROR', f'could not load the employee list, '
                               f'falling back to manual entry: {e}')
            return

        if not rows:
            self.cmb_emp.setEditable(True)
            self._log('WARN', 'the employee table is empty, falling back to manual entry.')
            return

        self.cmb_emp.setEditable(False)
        for emp_id, emp_name in rows:
            label = f'{emp_id} - {emp_name}' if emp_name else str(emp_id)
            self.cmb_emp.addItem(label, emp_id)
        self._log('INFO', f'loaded {len(rows)} employees from the database.')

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
            self._log('ERROR', f'product layout: {msg}')
        if self.products:
            self._log('INFO', f'loaded product layouts: {", ".join(sorted(self.products))}')
            for pid, product in sorted(self.products.items()):
                checks = ', '.join(sorted(enabled_station_checks(product))) or 'none'
                self._log('INFO', f'  {pid}: pre-run checks = {checks}')
        else:
            self._log('WARN', f'no usable product layout, folder: {get_products_dir(self.cfg)}')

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
                    self._log('WARN', f'cannot resolve the product of serial number 1: {e}')
                    QMessageBox.warning(
                        self, 'Product not resolved',
                        f'{e}\n\nThe number of serial number fields cannot be '
                        f'determined yet.',
                    )
                    return
                if self.ed_product.text() != pid:
                    self.ed_product.setText(pid)
                    self._log('INFO', f'serial number 1 = {serial} -> product {pid}, '
                                      f'{len(product["units"])} serial numbers needed')
                    # Keep only Serial Number 1: the values after it belonged to the
                    # product that was resolved before and must not be carried over
                    self._rebuild_serial_fields(len(product['units']), [serial])
        elif serial:
            # Validate against the product that Serial Number 1 resolved
            try:
                pid, _ = self._lookup_product(serial)
            except Exception as e:
                self._log('WARN', f'serial number {idx + 1} ({serial}) rejected: {e}')
                QMessageBox.warning(self, 'Invalid serial number',
                                    f'Serial Number {idx + 1} ({serial}):\n\n{e}')
                return
            expected = self.ed_product.text()
            if expected and pid != expected:
                self._log('WARN', f'serial number {idx + 1} ({serial}) belongs to {pid}, '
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
    def _log(self, level, msg):
        self.log_signal.emit(level, msg)

    def _refresh_status(self, text):
        self.lbl_status.setText(f'Status: {text}')
        self.status_signal.emit(text)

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
            self._log('WARN', 'already pass=TRUE: ' + ', '.join(already))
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
            self._log('WARN', 'missing station results: '
                              + ', '.join(f'{label}={serial}' for label, serial in missing))
            QMessageBox.warning(
                self, 'Missing station result',
                'These battery units have no record yet, so they have not passed that '
                'test:\n\n  ' + '\n  '.join(f'{label}: {serial}'
                                            for label, serial in missing),
            )
            return

        self.ed_product.setText(pid)

        self._log('INFO', '=' * 60)
        self._log('INFO', f'run started | product={pid} | employee={employee_id} | '
                          f'serials={", ".join(serials)}')

        self.worker = ScannerWorker(self.cfg, params, units)
        self.worker.sig_log.connect(self.log_signal)
        self.worker.sig_done.connect(self._on_run_done)
        self.worker.finished.connect(self._on_worker_finished)
        self.worker.start()

        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self._set_inputs_enabled(False)
        self._refresh_status('Running...')

    def on_stop(self):
        if self.worker and self.worker.isRunning():
            self._log('INFO', 'stopping the scanner...')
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
    def shutdown(self):
        """Stop the scanner before the window goes away."""
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(3000)
