# tab_run.py
"""The BC operator screen: scan the unit serial, then every component.

One input box walks the whole flow. Its state decides what the next Enter means:
first the assembled unit's serial (a pre-printed label), then one component after
another. Every component is matched - from cached data, with no database round
trip - against the work order product's BOM; the unit is written to the database
in one transaction as soon as the BOM is complete.
"""
import datetime

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                             QLabel, QLineEdit, QComboBox, QPushButton, QGroupBox,
                             QTableWidget, QTableWidgetItem, QHeaderView,
                             QMessageBox, QAbstractItemView)

import serials
import tasks
from assembly import AssemblySession, ScanProblem
from serials import SerialProblem

# What the next Enter in the scan box means.
STATE_IDLE = 'idle'            # no work order chosen yet
STATE_ASSEMBLY = 'assembly'    # waiting for the assembled unit's serial
STATE_COMPONENT = 'component'  # waiting for the next component
STATE_SUBMITTING = 'submitting'

_SCAN_PROMPTS = {
    STATE_ASSEMBLY: "Scan the unit serial, then press Enter",
    STATE_COMPONENT: "Scan a component, then press Enter",
    STATE_SUBMITTING: "Saving...",
    STATE_IDLE: "Select a work order first",
}


class RunTab(QWidget):
    log_signal = pyqtSignal(str, str, str)   # category, event, details

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.session = None        # AssemblySession for the unit being scanned
        self.product_id = None
        self.wo_id = None
        self.bom_parts = {}
        self.bom_units = {}
        self.battery_model = None  # the battery model the product uses, if any
        self.tree = set()          # products reachable from the product's BOM
        self.serials = serials.rules()   # the serial format rules from config.ini
        self.known = {}            # {kind: {model id}} read from the catalogues
        self.serial = None         # the scanned assembled-unit serial
        self.state = STATE_IDLE
        self.init_ui()

    # ------------------------------ UI ------------------------------
    def init_ui(self):
        root = QVBoxLayout()

        head = QFormLayout()
        self.employee_combo = QComboBox()
        self.wo_combo = QComboBox()
        self.wo_combo.currentIndexChanged.connect(self.on_work_order_changed)
        self.refresh_btn = QPushButton("Refresh work orders")
        self.refresh_btn.clicked.connect(self.load_work_orders)
        wo_row = QHBoxLayout()
        wo_row.addWidget(self.wo_combo, 1)
        wo_row.addWidget(self.refresh_btn)
        head.addRow("Employee:", self.employee_combo)
        head.addRow("Work order:", wo_row)
        root.addLayout(head)

        self.product_label = QLabel("No work order selected")
        self.product_label.setStyleSheet("font-weight: bold;")
        root.addWidget(self.product_label)

        self.bom_group = QGroupBox("Bill of materials")
        bom_layout = QVBoxLayout()
        self.bom_table = QTableWidget()
        self.bom_table.setColumnCount(4)
        self.bom_table.setHorizontalHeaderLabels(["Kind", "Model", "Scanned", "Needed"])
        self.bom_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.bom_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.bom_table.verticalHeader().setVisible(False)
        for col in range(3):
            self.bom_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.bom_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        bom_layout.addWidget(self.bom_table)
        self.bom_group.setLayout(bom_layout)
        root.addWidget(self.bom_group, 1)

        self.scan_edit = QLineEdit()
        self.scan_edit.returnPressed.connect(self.on_scan)
        self.scan_edit.setPlaceholderText(_SCAN_PROMPTS[STATE_IDLE])
        self.scan_edit.setEnabled(False)
        root.addWidget(self.scan_edit)

        self.status_label = QLabel(_SCAN_PROMPTS[STATE_IDLE])
        self.status_label.setStyleSheet("font-size: 13pt;")
        root.addWidget(self.status_label)

        self.setLayout(root)
        self._set_state(STATE_IDLE)

    # ------------------------------ loading ------------------------------
    def load_employees(self):
        """Called when the mode changes; reloads the employee dropdown."""
        tasks.run_in_background(self.store.fetch_employees,
                                self._employees_loaded, self._load_failed, parent=self)

    def _employees_loaded(self, rows):
        self.employee_combo.clear()
        for emp_id, name in rows:
            self.employee_combo.addItem(name or emp_id, emp_id)

    def load_catalogs(self):
        """Read the model ids a scanned code is checked against."""
        tasks.run_in_background(self.store.load_catalogs,
                                self._catalogs_loaded, self._load_failed, parent=self)

    def _catalogs_loaded(self, known):
        self.known = known

    def load_work_orders(self):
        self.wo_combo.clear()
        self.session = None
        self.product_id = None
        self.wo_id = None
        self._set_state(STATE_IDLE)
        self.load_catalogs()
        tasks.run_in_background(self.store.fetch_work_orders,
                                self._work_orders_loaded, self._load_failed, parent=self)

    def _work_orders_loaded(self, rows):
        self.wo_combo.blockSignals(True)
        self.wo_combo.clear()
        self.wo_combo.addItem("-- select a work order --", None)
        for wo_id, product_id, name in rows:
            label = f"{wo_id}  ({product_id} {name or ''})".strip()
            self.wo_combo.addItem(label, (wo_id, product_id))
        self.wo_combo.setCurrentIndex(0)
        self.wo_combo.blockSignals(False)
        self.on_work_order_changed()

    def on_work_order_changed(self):
        data = self.wo_combo.currentData()
        self.session = None
        self.serial = None
        if not data:
            self.product_id = None
            self.wo_id = None
            self.product_label.setText("No work order selected")
            self.bom_table.setRowCount(0)
            self._set_state(STATE_IDLE)
            return
        self.wo_id, self.product_id = data
        self.product_label.setText(f"Product: {self.product_id}  -  loading BOM...")
        self._set_state(STATE_IDLE)
        tasks.run_in_background(lambda: self.store.load_product_context(self.product_id),
                                self._context_loaded, self._load_failed, parent=self)

    def _context_loaded(self, ctx):
        self.tree = ctx['tree']
        self.bom_parts = ctx['parts']
        self.bom_units = ctx['units']
        self.battery_model = ctx['battery']
        self.session = AssemblySession(self.product_id, self.bom_parts, self.bom_units,
                                       self.battery_model)
        battery = (f", battery {self.battery_model} to scan" if self.battery_model else "")
        self.product_label.setText(
            f"Product: {self.product_id}   -   "
            f"{len(ctx['parts'])} part line(s), {len(ctx['units'])} sub-assembly line(s)"
            f"{battery}")
        self._refresh_bom_table()
        self._set_state(STATE_ASSEMBLY)

    def _load_failed(self, error):
        self._set_state(STATE_IDLE)
        QMessageBox.critical(self, "Error", str(error))
        self.log_signal.emit("Error", "Load failed", str(error))

    # ------------------------------ scanning ------------------------------
    def on_scan(self):
        text = self.scan_edit.text().strip()
        self.scan_edit.clear()
        if self.state == STATE_ASSEMBLY:
            if text:
                self._check_assembly_serial(text)
        elif self.state == STATE_COMPONENT:
            if text:
                self._accept_component(text)
            elif self.session and self.session.complete():
                self._submit()      # retry a save that failed

    def _classify(self, code, kinds=None):
        """(kind, model) for a scanned code, or None after showing the problem."""
        if not self.known:
            self._warn("the model list has not loaded yet - press 'Refresh work orders'")
            return None
        try:
            return self.serials.classify(code, self.known, kinds)
        except SerialProblem as problem:
            self._warn(str(problem))
            return None

    def _check_assembly_serial(self, serial):
        """The unit serial: its model must be the product or one of its sub-products."""
        resolved = self._classify(serial, kinds=(serials.KIND_PRODUCT,))
        if resolved is None:
            return
        model = resolved[1]
        if model != self.product_id and model not in self.tree:
            self._warn(f"{serial}: product {model} is not this work order's "
                       f"{self.product_id} nor one of its sub-products")
            return
        # A duplicate serial is the one thing the cache cannot see; ask the database.
        tasks.run_in_background(lambda: self.store.serial_in_use(serial),
                                lambda used: self._assembly_serial_checked(serial, used),
                                self._load_failed, parent=self)

    def _assembly_serial_checked(self, serial, used):
        if used:
            self._warn(f"{serial} is already in the database")
            return
        self.serial = serial
        self.log_signal.emit("Scan", "Unit serial", serial)
        self._set_state(STATE_COMPONENT)

    def _accept_component(self, code):
        resolved = self._classify(code)
        if resolved is None:
            return
        kind, model = resolved
        if (kind, model) not in self.session.expected:
            self._warn(f"{code}: model {model} is not in the bill of materials")
            return
        if kind == serials.KIND_BATTERY:
            # A battery is the unit row itself, and BS is what creates that row, so
            # the scan is only good once the database confirms the row exists.
            tasks.run_in_background(lambda: self.store.battery_registered(code),
                                    lambda ok: self._battery_checked(kind, model, code, ok),
                                    self._load_failed, parent=self)
            return
        self._accept(kind, model, code)

    def _battery_checked(self, kind, model, code, registered):
        if not registered:
            self._warn(f"{code}: this battery has no unit in the database - run BS first")
            return
        self._accept(kind, model, code)

    def _accept(self, kind, model, code):
        try:
            self.session.accept(kind, model, code)
        except ScanProblem as problem:
            self._warn(str(problem))
            return
        self._refresh_bom_table()
        self.log_signal.emit("Scan", "Component", f"{kind} {code}")
        if self.session.complete():
            self._submit()

    # ------------------------------ submit ------------------------------
    def _submit(self):
        self._set_state(STATE_SUBMITTING)
        components = self.session.components()
        unit_codes = [ref for kind, _, ref in components if kind == serials.KIND_PRODUCT]
        employee_id = self.employee_combo.currentData()
        produced_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        def prepare():
            unit_ids = self.store.resolve_units(unit_codes)
            missing = [code for code in unit_codes if code not in unit_ids]
            if missing:
                raise ValueError('not assembled yet: ' + ', '.join(missing))
            final = [(kind, model,
                      unit_ids[ref] if kind == serials.KIND_PRODUCT else ref)
                     for kind, model, ref in components]
            return self.store.save(employee_id, self.wo_id, self.serial,
                                   produced_time, final)

        tasks.run_in_background(prepare, self._submitted, self._submit_failed, parent=self)

    def _submitted(self, unit_id):
        self.log_signal.emit("Write", "Assembly saved",
                             f"serial={self.serial} unit={unit_id}")
        self.status_label.setText(f"Saved unit {self.serial} (id {unit_id})")
        self._reset_unit()
        self._set_state(STATE_COMPONENT if self.session else STATE_IDLE)

    def _submit_failed(self, error):
        # Keep the scans so the operator can retry; Enter on the empty box re-saves.
        self._set_state(STATE_COMPONENT)
        self._warn(f"could not save: {error} - press Enter to retry")

    def _reset_unit(self):
        """Start a fresh unit: same BOM, nothing scanned."""
        self.serial = None
        self.session = AssemblySession(self.product_id, self.bom_parts, self.bom_units,
                                       self.battery_model)
        self._refresh_bom_table()

    # ------------------------------ helpers ------------------------------
    def _set_state(self, state):
        self.state = state
        ready = state in (STATE_ASSEMBLY, STATE_COMPONENT)
        self.scan_edit.setEnabled(ready)
        self.scan_edit.setPlaceholderText(_SCAN_PROMPTS[state])
        if ready:
            self.status_label.setText(_SCAN_PROMPTS[state])
            self.scan_edit.setFocus()
        else:
            self.status_label.setText(_SCAN_PROMPTS[state])

    def _refresh_bom_table(self):
        rows = self.session.summary() if self.session else []
        self.bom_table.setRowCount(len(rows))
        for r, (kind, model, scanned, expected) in enumerate(rows):
            for c, value in enumerate((kind, model, str(scanned), str(expected))):
                self.bom_table.setItem(r, c, QTableWidgetItem(value))

    def _warn(self, message):
        self.status_label.setText(message)
        self.log_signal.emit("Warning", "Scan rejected", message)
        self.scan_edit.setFocus()

    def shutdown(self):
        tasks.wait_for_tasks(self)
