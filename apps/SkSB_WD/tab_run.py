# tab_run.py
"""The Run tab: batch parameters, the serial number fields and start/stop."""
from datetime import datetime

from PyQt5.QtCore import QThread, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
                             QLineEdit, QComboBox, QPushButton, QGroupBox, QMessageBox)

from config import load_config, revision as configured_revision
from database import (employee_status, fetch_employees, fetch_battery_model_for_serial,
                      fetch_battery_models_for_serials, find_already_passed,
                      find_missing_station_results, find_work_orders_without_a_battery)
from paths import resolve_path
from products import enabled_station_checks, get_products_dir, load_products
from scanner import ScannerWorker


class StartBlocked(Exception):
    """A database check refused the batch; the message is meant for the operator."""


class DbTask(QThread):
    """Run one database callable off the GUI thread and report what it returned.

    Every round trip used to happen on the GUI thread, where a slow or unreachable
    server froze the window for the connection timeout - once per serial number.
    """

    sig_done = pyqtSignal(object)
    sig_error = pyqtSignal(object)          # the exception, for the caller to classify

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self):
        try:
            result = self._fn()
        except Exception as e:
            self.sig_error.emit(e)
        else:
            self.sig_done.emit(result)


def check_parameters(cfg, serials, employee_id, products):
    """The database half of a start press, done off the GUI thread.

    Returns (battery_model, units) when the batch may start. Raises StartBlocked with
    an operator-readable reason when it may not, and lets database trouble
    propagate unchanged.
    """
    # Every wd_result row names the revision it was welded under, so the batch cannot
    # start without one. Checked before anything is read from the database: it is a
    # local setting, and finding it out later would only waste the operator's time.
    if not configured_revision(cfg):
        raise StartBlocked('config.ini [App] revision is not a number - give the revision '
                           'this copy runs as a whole number (see db/docs/revision_policy.md) '
                           'before welding')

    # The employee has to exist and be allowed at this station. Normally the id
    # comes out of the dropdown, but the dropdown falls back to manual entry when
    # the database was unreachable at start up - and wd_result.employee_id has a
    # foreign key to employee, so a wrong id would fail the upload per unit.
    status = employee_status(cfg, employee_id)
    if status == 'unknown':
        raise StartBlocked(f'employee {employee_id!r} was not found in the employee '
                           f'table')
    if status == 'not_allowed':
        raise StartBlocked(f'employee {employee_id!r} is not allowed at this station '
                           f'(employee_filter in config.ini)')

    found = fetch_battery_models_for_serials(cfg, serials)
    unknown = [serial for serial in serials if not found.get(serial)]
    if unknown:
        raise StartBlocked('these battery units were not found in the database: '
                           + ', '.join(unknown))

    without_battery = find_work_orders_without_a_battery(cfg, serials)
    if without_battery:
        raise StartBlocked('these battery units belong to a work order that is not built '
                           'from a battery: ' + ', '.join(without_battery))

    model = found[serials[0]]
    offender = next((s for s in serials if found[s] != model), None)
    if offender:
        raise StartBlocked(f'{offender} uses battery model {found[offender]}, which '
                           f'does not match {model} of {serials[0]}.')

    product = products.get(model)
    if not product:
        raise StartBlocked(f'battery model {model} has no layout file '
                           f'({get_products_dir(cfg)})')

    units = product.get('units') or []
    # Fewer serial numbers than the layout has packs is a single-pack run: the export
    # file decides which slot of the fixture that pack sat in (welding.assign_units).
    if not serials:
        raise StartBlocked('no serial number was entered')
    if len(serials) > len(units):
        raise StartBlocked(f'battery model {model} holds {len(units)} battery packs but '
                           f'{len(serials)} serial numbers were entered')

    already = find_already_passed(cfg, serials)
    if already:
        raise StartBlocked('these battery units already have pass=TRUE in wd_result: '
                           + ', '.join(already))

    missing = find_missing_station_results(cfg, serials, enabled_station_checks(product))
    if missing:
        raise StartBlocked('these battery units have no record yet, so they have not '
                           'passed that test: '
                           + ', '.join(f'{label}={serial}' for label, serial in missing))

    return model, units


class RunTab(QWidget):
    """Collect the parameters of one batch and run the scanner for one file."""

    log_signal = pyqtSignal(str, str)       # level, message
    status_signal = pyqtSignal(str)         # short status, shown in the status bar

    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.worker = None
        self._preflight = None              # DbTask while the start checks run
        self._employee_task = None          # DbTask while the dropdown loads
        self.products = {}                  # battery model -> layout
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
        # The export carries no timezone, so its readings are taken as this station's
        # local time. Saying the offset out loud makes a wrongly configured clock
        # visible here rather than in a traceability report months later.
        offset = datetime.now().astimezone().strftime('%z')
        self._log('INFO', f'station time: local time is UTC{offset}, welding times in '
                          f'the export are read as local time')
        self._load_products()
        self._reload_employees()
        self._refresh_status('Idle')

    # ------------------------------------------------------------------- UI
    def init_ui(self):
        """Build the parameter form (employee, serials, product, time) and the buttons."""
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
        self.ed_ts.setToolTip('read-only, follows the system clock; it is only a display, '
                              'the stored produced_time comes from the welding file')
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
    def _reload_employees(self):
        """Load the dropdown from PostgreSQL in the background.

        The window stays responsive while this runs; on failure the box becomes
        editable so an id can be typed by hand instead.
        """
        task = DbTask(lambda: fetch_employees(self.cfg), self)
        self._employee_task = task
        task.sig_done.connect(self._apply_employees)
        task.sig_error.connect(self._on_employees_failed)
        task.start()

    def _apply_employees(self, rows):
        """Fill the dropdown. A name typed by hand meanwhile is left alone."""
        if self.cmb_emp.isEditable() and self.cmb_emp.currentText().strip():
            self._log('INFO', 'employee list loaded, keeping the name entered by hand')
            return

        if not rows:
            self.cmb_emp.setEditable(True)
            self._log('WARN', 'the employee table is empty, falling back to manual entry.')
            return

        self.cmb_emp.setEditable(False)
        self.cmb_emp.clear()
        for emp_id, emp_name in rows:
            label = f'{emp_id} - {emp_name}' if emp_name else str(emp_id)
            self.cmb_emp.addItem(label, emp_id)
        self._log('INFO', f'loaded {len(rows)} employees from the database.')

    def _on_employees_failed(self, exc):
        """Fall back to manual employee-id entry when the list cannot be loaded."""
        self.cmb_emp.setEditable(True)
        self._log('ERROR', f'could not load the employee list, '
                           f'falling back to manual entry: {exc}')

    def _current_employee(self):
        """Selected employee id (falls back to the text when the box is editable)."""
        data = self.cmb_emp.currentData()
        if data is not None:
            return str(data)
        return self.cmb_emp.currentText().strip()

    def _tick_timestamp(self):
        """Refresh the display-only timestamp field from the system clock."""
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
        """Serial number -> (battery model, layout). Raises when it cannot be resolved."""
        model = fetch_battery_model_for_serial(self.cfg, serial)
        if not model:
            raise LookupError(f'battery unit {serial} was not found in the database')
        product = self.products.get(model)
        if not product:
            raise LookupError(f'battery model {model} has no layout file '
                              f'({get_products_dir(self.cfg)})')
        return model, product

    def _make_form(self):
        """A QFormLayout with the spacing and alignment used throughout the tab."""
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
                                      f'up to {len(product["units"])} serial numbers, '
                                      f'one per battery pack')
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
        """Send one message to the Log tab."""
        self.log_signal.emit(level, msg)

    def _refresh_status(self, text):
        """Show a short state in the label and mirror it in the status bar."""
        self.lbl_status.setText(f'Status: {text}')
        self.status_signal.emit(text)

    # ----------------------------------------------------------------- start/stop
    def on_start(self):
        """Validate the form locally, then run the database start checks in the background."""
        if self._busy():
            return

        self._run_succeeded = False

        # Reload the config so edits to config.ini do not require a restart
        self.cfg = load_config()

        # The dropdown is empty because the database was unreachable at start up;
        # try once more, unless one is already loading or an id has been typed by hand.
        if (self.cmb_emp.count() == 0 and not self.cmb_emp.currentText().strip()
                and not (self._employee_task and self._employee_task.isRunning())):
            self._reload_employees()

        if not self.products:
            QMessageBox.warning(self, 'No product layout',
                                'No usable product layout was loaded, check the products '
                                f'folder:\n\n{get_products_dir(self.cfg)}')
            return

        fields = [ed.text().strip() for ed in self.serial_edits]
        employee_id = self._current_employee()

        # A run may cover a single battery pack, so the trailing serial number fields
        # may be left empty. Only a gap in front of a filled one is an error: it would
        # leave the packs behind it unlabelled.
        used = len(fields)
        while used and not fields[used - 1]:
            used -= 1
        serials = fields[:used]
        gaps = [f'Serial Number {i + 1}' for i in range(used) if not fields[i]]

        if not serials:
            QMessageBox.warning(self, 'Incomplete parameters',
                                'Please fill in at least Serial Number 1.')
            return
        if not employee_id:
            QMessageBox.warning(self, 'Incomplete parameters',
                                'Please select an employee.')
            return
        if gaps:
            QMessageBox.warning(
                self, 'Incomplete parameters',
                'The serial numbers have to be filled in starting at Serial Number 1, '
                'without gaps:\n\n  ' + '\n  '.join(gaps))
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

        # Everything else needs the database, which must not block the window
        self._log('INFO', '=' * 60)
        self._log('INFO', f'checking parameters | employee={employee_id} | '
                          f'serials={", ".join(serials)}')
        self.btn_start.setEnabled(False)
        self._set_inputs_enabled(False)
        self._refresh_status('Checking...')

        params = {'serials': serials, 'employee_id': employee_id}
        self._preflight = DbTask(
            lambda: check_parameters(self.cfg, serials, employee_id, self.products), self)
        self._preflight.sig_done.connect(lambda result: self._on_checked(result, params))
        self._preflight.sig_error.connect(self._on_check_failed)
        self._preflight.start()

    def _on_checked(self, result, params):
        """The start checks passed: hand the batch to the scanner."""
        model, units = result
        self.ed_product.setText(model)
        # The scanner writes the battery model into the note that travels with a refused file.
        params['product'] = model
        self._log('INFO', f'run started | product={model} | employee={params["employee_id"]} | '
                          f'serials={", ".join(params["serials"])}')

        self.worker = ScannerWorker(self.cfg, params, units)
        self.worker.sig_log.connect(self.log_signal)
        self.worker.sig_alert.connect(self._on_worker_alert)
        self.worker.sig_done.connect(self._on_run_done)
        self.worker.finished.connect(self._on_worker_finished)
        self.worker.start()

        self.btn_stop.setEnabled(True)
        self._refresh_status('Running...')

    def _on_worker_alert(self, title, message):
        """A run ended in a way only the operator can act on, so say it in their face.

        One dialog per run at most - the scanner only sends an alert for outcomes that
        need a human, never for one it is handling itself, so this cannot turn into a
        stream of popups.
        """
        self._log('WARN', f'{title}: {message}')
        QMessageBox.warning(self, title, message)

    def _on_check_failed(self, exc):
        """The start checks refused the batch; nothing has been written yet."""
        if isinstance(exc, StartBlocked):
            self._log('WARN', str(exc))
            QMessageBox.warning(self, 'Cannot start', str(exc))
        else:
            self._log('ERROR', f'parameter check failed: {exc}')
            QMessageBox.critical(self, 'Database error',
                                 f'the parameter check failed:\n{exc}')
        self._set_inputs_enabled(True)
        self.btn_start.setEnabled(True)
        self._refresh_status('Idle')

    def _busy(self):
        """A start press is already in flight, either checking or scanning."""
        return bool((self.worker and self.worker.isRunning())
                    or (self._preflight and self._preflight.isRunning()))

    def on_stop(self):
        """Stop the scanner worker and return the form to Idle."""
        if self.worker and self.worker.isRunning():
            self._log('INFO', 'stopping the scanner...')
            self.btn_stop.setEnabled(False)
            self._refresh_status('Stopping...')
            self.worker.stop()
            self.worker.wait(5000)
        self._after_stop()

    def _on_worker_finished(self):
        """QThread finished slot: reset the form whatever way the run ended."""
        self._after_stop()

    def _on_run_done(self, success):
        """Remember whether the run wrote anything, so _after_stop knows to clear the serials."""
        self._run_succeeded = success

    def _after_stop(self):
        """Re-enable the form and refocus Serial Number 1; clear the serials after a successful run."""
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
        """Enable or disable the employee and serial number inputs during a run."""
        # Timestamp is a read-only display field, it is never disabled
        self.cmb_emp.setEnabled(enabled)
        for ed in self.serial_edits:
            ed.setEnabled(enabled)

    # -------------------------------------------------------------------- closing
    def shutdown(self):
        """Stop the background work before the window goes away.

        A database round trip already in flight cannot be cancelled, so waiting is
        best effort.
        """
        if self._preflight and self._preflight.isRunning():
            self._preflight.wait(3000)
        if self._employee_task and self._employee_task.isRunning():
            self._employee_task.wait(3000)
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(3000)
