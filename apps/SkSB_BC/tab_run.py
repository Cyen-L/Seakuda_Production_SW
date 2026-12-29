# tab_run.py
"""The BC operator screen: scan the unit serial, then every component.

One input box walks the whole flow. Its state decides what the next Enter means:
first the assembled unit's serial (a pre-printed label), then one component after
another. Every component is matched - from cached data, with no database round
trip - against the work order product's BOM; the unit is written to the database
in one transaction as soon as the BOM is complete.

This is the classic screen. tab_run_simple.SimpleRunTab, chosen by config.ini's
[ui] mode, reuses everything here except the widgets, and puts one box on every
component instead of one box on the whole flow.
"""
import datetime

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                             QLabel, QLineEdit, QComboBox, QPushButton, QGroupBox,
                             QTableWidget, QTableWidgetItem, QHeaderView, QPlainTextEdit,
                             QSplitter, QMessageBox, QAbstractItemView)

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
STATE_OFFLINE = 'offline'      # the database is unreachable; nothing can be checked or saved

_SCAN_PROMPTS = {
    STATE_ASSEMBLY: "Scan the unit serial, then press Enter",
    STATE_COMPONENT: "Scan a component, then press Enter",
    STATE_SUBMITTING: "Saving...",
    STATE_IDLE: "Select a work order first",
    STATE_OFFLINE: "Offline - waiting for the database",
}

# One row per thing that goes on the unit, and the whole row says whether its serial is in:
# light green when it is, light red while it is still waiting.
_DONE_COLOUR = QColor(210, 240, 210)          # light green: this row has its serial
_PENDING_COLOUR = QColor(255, 214, 214)       # light red: this row is still waiting


def _on_screen_names(names):
    """The catalogue names, with this station's config.ini [labels] laid over them.

    One place, so both screens read the same thing: the single-box screen's BOM table and the
    box-per-component screen's labels. The override is display only - the scanned code is still
    matched against the model id the catalogue holds (see config.label_overrides).
    """
    overrides = config.label_overrides()
    return {model: overrides.get(model, name) for model, name in names.items()}


class RunTab(QWidget):
    """The classic Run screen: one scan box that walks the unit serial, then its components."""

    log_signal = pyqtSignal(str, str, str)   # category, event, details

    def __init__(self, store):
        """Wire the tab to the shared data store and start in the idle state."""
        super().__init__()
        self.store = store
        self.session = None        # AssemblySession for the unit being scanned
        self.product_id = None     # the product model the work order builds
        self.wo_id = None
        self.bom_lines = {}        # {(kind, model id): quantity}
        self.model_names = {}      # {model id: catalogue name} for the BOM display
        self.serials = None        # built from serial_rule once the rules are loaded
        self.known = {}            # {kind: {model id}} read from the model catalogue
        self.serial = None         # the scanned assembled-unit serial
        self.state = STATE_IDLE
        self._resume_state = None  # the state to put back when the database returns
        self.init_ui()

    # ------------------------------ UI ------------------------------
    def init_ui(self):
        """Two panels: the BOM on the left, and on the right the input above the scan.

        The right-hand panel splits in two - who is working and on what, then the scan field,
        the buttons that drive it and the box that says what happened.
        """
        # --- left: what has to go on the unit -----------------------------------------
        self.bom_group = QGroupBox("Bill of materials")
        bom_layout = QVBoxLayout()
        self.bom_table = QTableWidget()
        self.bom_table.setColumnCount(4)
        self.bom_table.setHorizontalHeaderLabels(['Kind', 'Model', 'Name', 'Serial Number'])
        self.bom_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.bom_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.bom_table.verticalHeader().setVisible(False)
        for col in range(3):
            self.bom_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.bom_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        bom_layout.addWidget(self.bom_table)
        self.bom_group.setLayout(bom_layout)

        # --- right, above: the operator and the work order they are running ------------
        input_group = QGroupBox("Input")
        input_layout = QFormLayout()
        self.employee_combo = QComboBox()
        self.wo_combo = QComboBox()
        self.wo_combo.currentIndexChanged.connect(self.on_work_order_changed)
        self.refresh_btn = QPushButton("Refresh work orders")
        self.refresh_btn.clicked.connect(self.load_work_orders)
        wo_row = QHBoxLayout()
        wo_row.addWidget(self.wo_combo, 1)
        wo_row.addWidget(self.refresh_btn)
        input_layout.addRow("Employee:", self.employee_combo)
        input_layout.addRow("Work order:", wo_row)
        self.product_label = QLabel("No work order selected")
        self.product_label.setStyleSheet("font-weight: bold;")
        input_layout.addRow(self.product_label)
        input_group.setLayout(input_layout)

        # --- right, below: the scan, the buttons, and what the station has to say ------
        scan_group = QGroupBox("Scan")
        scan_layout = QVBoxLayout()
        self.scan_edit = QLineEdit()
        self.scan_edit.returnPressed.connect(self.on_scan)     # Enter and OK do the same thing
        self.scan_edit.setPlaceholderText(_SCAN_PROMPTS[STATE_IDLE])
        self.scan_edit.setEnabled(False)
        scan_layout.addWidget(self.scan_edit)
        self.ok_btn = QPushButton("OK")
        self.ok_btn.clicked.connect(self.on_scan)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.on_cancel)
        buttons = QHBoxLayout()
        buttons.addWidget(self.ok_btn)
        buttons.addWidget(self.cancel_btn)
        scan_layout.addLayout(buttons)
        self.message_box = QPlainTextEdit()
        self.message_box.setReadOnly(True)
        scan_layout.addWidget(self.message_box, 1)
        scan_group.setLayout(scan_layout)

        right = QSplitter(Qt.Vertical)
        right.addWidget(input_group)
        right.addWidget(scan_group)
        right.setStretchFactor(1, 1)          # the messages get the room, not the form

        panels = QSplitter(Qt.Horizontal)
        panels.addWidget(self.bom_group)
        panels.addWidget(right)
        panels.setStretchFactor(0, 3)         # the BOM is the wider half
        panels.setStretchFactor(1, 2)

        root = QVBoxLayout()
        root.addWidget(panels)
        self.setLayout(root)
        self._set_state(STATE_IDLE)

    # ------------------------------ loading ------------------------------
    def load_employees(self):
        """Called when the mode changes; reloads the employee dropdown."""
        tasks.run_in_background(self.store.fetch_employees,
                                self._employees_loaded, self._load_failed, parent=self)

    def _employees_loaded(self, rows):
        """Fill the employee dropdown with (id, name) rows from the store."""
        self.employee_combo.clear()
        for emp_id, name in rows:
            self.employee_combo.addItem(name or emp_id, emp_id)

    def load_catalogs(self):
        """Read the model ids a scanned code is checked against."""
        tasks.run_in_background(self.store.load_catalogs,
                                self._catalogs_loaded, self._load_failed, parent=self)

    def _catalogs_loaded(self, catalogs):
        """Keep the model catalogue and build the serial rules the scans are checked by."""
        self.known = catalogs['models']
        # The rule is a constant in shared/serials.py; this station may pin a length in its
        # own [serial] section, and from_settings lays that over the shared one.
        prefix_length, lengths = serials.line_rules(config.serial_settings())
        self.serials = SerialRules(prefix_length, lengths) if lengths else None

    def load_work_orders(self):
        """Reload the model catalogue and the open work orders, dropping any unit in progress."""
        self.wo_combo.clear()
        self.session = None
        self.product_id = None
        self.wo_id = None
        self._set_state(STATE_IDLE)
        self.load_catalogs()
        tasks.run_in_background(self.store.fetch_work_orders,
                                self._work_orders_loaded, self._load_failed, parent=self)

    def _work_orders_loaded(self, rows):
        """Fill the work order dropdown, with a blank first entry, and reset the screen."""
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
        """A work order was picked or cleared: load its product BOM, or empty the screen."""
        data = self.wo_combo.currentData()
        self.session = None
        self.serial = None
        if not data:
            self.product_id = None
            self.wo_id = None
            self.model_names = {}
            self.product_label.setText("No work order selected")
            self._clear_scan()
            self._set_state(STATE_IDLE)
            return
        self.wo_id, self.product_id = data
        self.product_label.setText(f"Product: {self.product_id}  -  loading BOM...")
        self._set_state(STATE_IDLE)
        tasks.run_in_background(lambda: self.store.load_product_context(self.product_id),
                                self._context_loaded, self._load_failed, parent=self)

    def _context_loaded(self, ctx):
        """The product BOM arrived: build the session, the table, and ask for the unit serial."""
        self.bom_lines = ctx['lines']
        self.model_names = _on_screen_names(ctx['names'])
        self.session = AssemblySession(self.product_id, self.bom_lines)
        self.product_label.setText(
            f"Product: {self.product_id}   -   {len(self.bom_lines)} BOM line(s) to scan")
        self._refresh_bom_table()
        self._set_state(STATE_ASSEMBLY)

    # ------------------------------ offline / online ------------------------------
    def set_online(self, online):
        """Follow the database: park the screen while it is away, put it back when it returns.

        Offline, nothing can be checked or written, so the screen sits in STATE_OFFLINE and
        stops taking scans - but the unit in progress is left exactly as it is, codes and all.
        A flaky cable must not cost the operator a half-built unit, and keeping it costs only a
        wait. The reference data is reloaded on the way back; the work-order list deliberately
        is not, because reloading it would drop the work order and rebuild the session, which
        is the very thing being protected.
        """
        if online:
            self.load_employees()
            self.load_catalogs()
            resume = self._resume_state or STATE_IDLE
            self._resume_state = None
            self._say("Database reachable - carrying on")
            self._set_state(resume)
            if resume == STATE_IDLE and self.wo_id and self.session is None:
                # A work order was picked just as the link went; its BOM never arrived, so
                # the screen would sit on "loading BOM..." for ever. Ask for it again.
                self.on_work_order_changed()
            return
        if self.state in (STATE_ASSEMBLY, STATE_COMPONENT):
            self._resume_state = self.state
        elif self.state == STATE_SUBMITTING:
            # The save is what the link interrupted, so coming back means offering it again -
            # which is the component state with the BOM already full.
            self._resume_state = STATE_COMPONENT
        self._say("Database unreachable - scanning is paused, nothing is lost")
        self._set_state(STATE_OFFLINE)

    def _load_failed(self, error):
        """Report a load or a scan check that failed, judging the link and the request apart.

        When the link is the problem the store has already gone Offline, so this parks the
        screen with the unit kept, and the connection coming back is what starts it again. No
        dialog for that: the operator can do nothing with it, and the Log carries the detail. A
        real fault - bad SQL, no permission - still stops the screen and says what it was.
        """
        if not self.store.online:
            self.log_signal.emit("Connection", "Request failed", str(error))
            self.set_online(False)
            return
        self._set_state(STATE_IDLE)
        QMessageBox.critical(self, "Error", str(error))
        self.log_signal.emit("Error", "Load failed", str(error))

    # ------------------------------ scanning ------------------------------
    def on_scan(self):
        """Enter or OK: hand the code to the step the current state asks for, then clear the box."""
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
        """The unit serial: it has to be what this work order builds, and nothing else.

        A sub-product's serial is deliberately NOT accepted. It used to be, on the idea that
        some products are assembled more than once - but the BOM the station then asks the
        operator for is the *work order product's* one, so a BUB scanned under a UPS work
        order collected the UPS's parts onto the BUB and left the UPS unrecorded, with nothing
        said at the time. The first scan is the cheapest place to catch a wrong work order, so
        it is refused here instead.
        """
        resolved = self._classify(serial, kinds=(serials.KIND_PRODUCT,))
        if resolved is None:
            return
        model = resolved[1]
        if model != self.product_id:
            self._warn(f"{serial}: that is a {model}, but work order {self.wo_id} builds "
                       f"{self.product_id} - check the work order")
            return
        # A serial that is already a unit is one this station started earlier; anything else
        # leaves the serial free for a new one. Either way the table shows where the unit stands.
        tasks.run_in_background(lambda: self.store.find_unit(serial),
                                lambda found: self._unit_loaded(serial, found),
                                self._load_failed, parent=self)

    def _unit_loaded(self, serial, found):
        """A new serial starts an empty unit; one already built shows what it holds.

        found is None for a serial that is not yet an item - the ordinary case, and the unit is
        scanned from scratch. Otherwise the unit exists: its components are put on the table in
        green, and if nothing is missing the operator is told it is already assembled.
        """
        self.serial = serial
        # A fresh session for every unit serial: the one before this still holds the unit that
        # was scanned last, and if that one was already assembled every line on it is full -
        # which is what made a new unit's components come back as "one too many".
        self.session = AssemblySession(self.product_id, self.bom_lines)
        for kind, model, code in found or ():
            try:
                self.session.accept(kind, model, code)
            except ScanProblem:
                # A component this product's BOM no longer lists. It is in the unit, but there
                # is no row here to show it on.
                continue
        self._refresh_bom_table()
        self.log_signal.emit("Scan", "Unit serial", serial)
        if found is not None and self.session.complete():
            # State first, then the message: _set_state writes its prompt into the status line,
            # and "already assembled" is the thing the operator needs to read.
            self._set_state(STATE_ASSEMBLY)      # ask for the next unit rather than scans
            self._warn(f"{serial} is already assembled - nothing is missing on it")
            return
        self._set_state(STATE_COMPONENT)

    def _accept_component(self, code, expected=None):
        """Take one component code against the BOM, or refuse it.

        ``expected`` is the (kind, model) this code has to be. The single-box screen leaves it
        out and lets the code's own serial say which component it is; the screen with one box
        per component passes the box's own (kind, model), so a code that resolves to anything
        else is refused right there.
        """
        resolved = self._classify(code, kinds=(expected[0],) if expected else None)
        if resolved is None:
            return
        kind, model = resolved
        if expected and model != expected[1]:
            self._warn(f"{code}: model {model} is not the {expected[1]} this box is for")
            return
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
        """Apply the database's answer: refuse a fitted part, and an unregistered non-part."""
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
        """Record a checked component and submit as soon as the BOM is complete."""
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
        """Resolve the registered items off the GUI thread, then write the unit."""
        self._set_state(STATE_SUBMITTING)
        components = self.session.components()
        registered = [ref for kind, _, ref in components if kind != serials.KIND_PART]
        employee_id = self.employee_combo.currentData()
        produced_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        def prepare():
            """Runs off the GUI thread: resolve the item ids, then save the unit."""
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
        """The transaction committed: log it and arm the screen for the next unit."""
        self.log_signal.emit("Write", "Assembly saved",
                             f"serial={self.serial} item={item_id}")
        self._say(f"Saved unit {self.serial} (item {item_id})")
        self._reset_unit()
        # A fresh unit starts where the first one did: with its own printed serial. Staying in
        # the component state skipped that, and the save then failed on a null serial.
        self._set_state(STATE_ASSEMBLY if self.session else STATE_IDLE)

    def _submit_failed(self, error):
        """Report a failed save, keeping the scanned unit so it can be retried."""
        # Keep the scans so the operator can retry; Enter on the empty box re-saves.
        if not self.store.online:
            # The cable went mid-save. Park, and say so after the parking message so the
            # reason is the line left on screen.
            self.set_online(False)
            self.log_signal.emit("Error", "Save failed", str(error))
            self._say(f"could not save: {error} - the unit is kept, "
                      f"save it again when the database is back")
            return
        self._set_state(STATE_COMPONENT)
        self._warn(f"could not save: {error} - press Enter to retry")

    def _reset_unit(self):
        """Start a fresh unit: same BOM, nothing scanned."""
        self.serial = None
        self.session = AssemblySession(self.product_id, self.bom_lines)
        self._refresh_bom_table()

    # ------------------------------ helpers ------------------------------
    def _say(self, message):
        """Add a line to the message box, which keeps the last one in view."""
        self.message_box.appendPlainText(message)

    def _set_state(self, state):
        """Switch the scan-box state: enable the inputs only while scanning, and show its prompt."""
        self.state = state
        ready = state in (STATE_ASSEMBLY, STATE_COMPONENT)
        self.scan_edit.setEnabled(ready)
        self.scan_edit.setPlaceholderText(_SCAN_PROMPTS[state])
        self.ok_btn.setEnabled(ready)
        self.cancel_btn.setEnabled(ready)
        self._say(_SCAN_PROMPTS[state])
        if ready:
            self.scan_edit.setFocus()

    def on_cancel(self):
        """Drop what has been scanned for this unit and start again from a unit serial."""
        self.scan_edit.clear()
        self._reset_unit()
        self._set_state(STATE_ASSEMBLY if self.session else STATE_IDLE)
        self._say("Unit cancelled - scan the unit serial to start again")

    def _clear_scan(self):
        """Drop whatever the screen is showing for the unit: no work order is selected.

        The classic screen only has its table, which just empties; the one-box-per-component
        screen overrides this to take its boxes away.
        """
        self.bom_table.setRowCount(0)

    def _refresh_bom_table(self):
        """The unit on the first row, then one row per component the BOM asks for.

        Four columns - what the thing is, and the serial that went on it. A row is painted
        light green once it has its serial and light red while it is still waiting, so the
        state of the whole unit reads at a glance rather than one cell at a time. A component
        needed three times is three rows, because the unit needs three of it.
        """
        data = [(kind, model, code)
                for kind, model, _, code in (self.session.slots() if self.session else [])]
        rows = [('product', self.product_id or '', self.serial or '')]
        rows += data

        self.bom_table.clearContents()
        self.bom_table.setRowCount(len(rows))
        for r, (kind, model, code) in enumerate(rows):
            colour = _DONE_COLOUR if code else _PENDING_COLOUR
            for c, value in enumerate((kind, model, self.model_names.get(model, ''), code)):
                item = QTableWidgetItem(value)
                item.setBackground(colour)
                self.bom_table.setItem(r, c, item)

    def _warn(self, message):
        """Show a refused scan in the message box, log it, and put the cursor back in the box."""
        self._say(message)
        self.log_signal.emit("Warning", "Scan rejected", message)
        self.scan_edit.setFocus()

    def shutdown(self):
        """Wait for any background call the tab started, before the window closes."""
        tasks.wait_for_tasks(self)
