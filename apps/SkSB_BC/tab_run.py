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
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                             QLabel, QLineEdit, QComboBox, QPushButton, QGroupBox,
                             QTableWidget, QTableWidgetItem, QHeaderView,
                             QMessageBox, QAbstractItemView)

import config
import serials
import tasks
from assembly import AssemblySession, ScanProblem
from serials import SerialProblem, SerialRules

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

# One row per BOM line. The first column is the serial of the unit being built (yellow), so
# the operator sees which one they are working on; then one column per component the line
# needs (green once its serial is in, red while it is still waiting); then what the line is.
_UNIT_COLOUR = QColor(255, 250, 205)          # light yellow: the unit being built
_DONE_COLOUR = QColor(210, 240, 210)          # light green: this slot has its serial
_PENDING_COLOUR = QColor(255, 214, 214)       # light red: this slot is still waiting


class RunTab(QWidget):
    log_signal = pyqtSignal(str, str, str)   # category, event, details

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.session = None        # AssemblySession for the unit being scanned
        self.product_id = None     # the product model the work order builds
        self.wo_id = None
        self.bom_lines = {}        # {(kind, model id): quantity}
        self.model_names = {}      # {model id: catalogue name} for the BOM display
        self.tree = set()          # product models reachable from the product's BOM
        self.serials = None        # built from serial_rule once the rules are loaded
        self.known = {}            # {kind: {model id}} read from the model catalogue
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
        self.bom_table.setRowCount(1)
        self.bom_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.bom_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.bom_table.verticalHeader().setVisible(False)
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

    def _catalogs_loaded(self, catalogs):
        self.known = catalogs['models']
        prefix_length, lengths = catalogs['serial_rules']
        # The shared rule, with whatever this station pins itself laid over it: a station
        # only overrides the lengths it sets to something other than 0.
        prefix_length, lengths = serials.from_settings(
            config.serial_settings(), prefix_length, lengths)
        self.serials = SerialRules(prefix_length, lengths) if lengths else None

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
            self.model_names = {}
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
        self.bom_lines = ctx['lines']
        self.model_names = ctx['names']
        self.session = AssemblySession(self.product_id, self.bom_lines)
        self.product_label.setText(
            f"Product: {self.product_id}   -   {len(self.bom_lines)} BOM line(s) to scan")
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
        if self.serials is None or not self.known:
            self._warn("the model list and serial rules have not loaded - "
                       "press 'Refresh work orders'")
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
        self._refresh_bom_table()       # the unit's serial is shown from the moment it is scanned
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
        # One question for every kind of component: is this thing already sitting in a unit,
        # and - for the kinds an earlier station registers - does it exist at all? The answer
        # decides; a part is not expected to exist yet, but nothing may be in two units.
        tasks.run_in_background(lambda: self.store.component_status(code),
                                lambda status: self._component_checked(kind, model, code, status),
                                self._load_failed, parent=self)

    def _component_checked(self, kind, model, code, status):
        registered, fitted = status
        if fitted:
            self._warn(f"{code}: already fitted in another unit - "
                       f"take it out of that one first")
            return
        if kind != serials.KIND_PART and not registered:
            self._warn(f"{code}: no such item in the database - it has to be built first")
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
        registered = [ref for kind, _, ref in components if kind != serials.KIND_PART]
        employee_id = self.employee_combo.currentData()
        produced_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        def prepare():
            item_ids = self.store.resolve_items(registered)
            missing = [code for code in registered if code not in item_ids]
            if missing:
                raise ValueError('not built yet: ' + ', '.join(missing))
            final = [(kind, model, item_ids[ref] if kind != serials.KIND_PART else ref)
                     for kind, model, ref in components]
            return self.store.save(employee_id, self.wo_id, self.product_id, self.serial,
                                   produced_time, final)

        tasks.run_in_background(prepare, self._submitted, self._submit_failed, parent=self)

    def _submitted(self, item_id):
        self.log_signal.emit("Write", "Assembly saved",
                             f"serial={self.serial} item={item_id}")
        self.status_label.setText(f"Saved unit {self.serial} (item {item_id})")
        self._reset_unit()
        # A fresh unit starts where the first one did: with its own printed serial. Staying in
        # the component state skipped that, and the save then failed on a null serial.
        self._set_state(STATE_ASSEMBLY if self.session else STATE_IDLE)

    def _submit_failed(self, error):
        # Keep the scans so the operator can retry; Enter on the empty box re-saves.
        self._set_state(STATE_COMPONENT)
        self._warn(f"could not save: {error} - press Enter to retry")

    def _reset_unit(self):
        """Start a fresh unit: same BOM, nothing scanned."""
        self.serial = None
        self.session = AssemblySession(self.product_id, self.bom_lines)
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
        """One row per BOM line, one serial column per component that line needs.

        The first column carries the serial of the unit being built - the same value down the
        whole column, because the table is that one unit - so the operator can see which one
        they are on. Then come as many serial columns as the longest line needs: a line asking
        for three of something gets three of them, each holding its own code, and a cell a line
        does not need is left empty. That is what took the place of the "needed" count.
        """
        rows = self.session.summary() if self.session else []
        slots = max([expected for _, _, _, expected in rows] or [0])
        labels = ['Serial Number'] if slots == 1 else [f'Serial {n}' for n in range(1, slots + 1)]

        self.bom_table.clear()
        self.bom_table.setColumnCount(1 + slots + 3)
        self.bom_table.setHorizontalHeaderLabels(['Unit Serial'] + labels
                                                 + ['Kind', 'Model', 'Name'])
        self.bom_table.setRowCount(len(rows))
        header = self.bom_table.horizontalHeader()
        for col in range(self.bom_table.columnCount() - 1):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        if self.bom_table.columnCount():
            header.setSectionResizeMode(self.bom_table.columnCount() - 1, QHeaderView.Stretch)

        for r, (kind, model, codes, expected) in enumerate(rows):
            unit = QTableWidgetItem(self.serial or '')
            unit.setBackground(_UNIT_COLOUR)
            self.bom_table.setItem(r, 0, unit)
            for i in range(expected):
                code = codes[i] if i < len(codes) else ''
                item = QTableWidgetItem(code)
                item.setBackground(_DONE_COLOUR if code else _PENDING_COLOUR)
                self.bom_table.setItem(r, 1 + i, item)
            for c, value in enumerate((kind, model, self.model_names.get(model, '')),
                                      start=1 + slots):
                self.bom_table.setItem(r, c, QTableWidgetItem(value))

    def _warn(self, message):
        self.status_label.setText(message)
        self.log_signal.emit("Warning", "Scan rejected", message)
        self.scan_edit.setFocus()

    def shutdown(self):
        tasks.wait_for_tasks(self)
