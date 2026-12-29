# tab_run_simple.py
"""The simplified BC operator screen: one box per component instead of one scan box.

The flow is the same as tab_run.RunTab - pick a work order, scan the unit's own printed
serial, then the codes that go on it - but the layout makes the component unambiguous
instead of leaving it to the code: every instance the product's BOM asks for gets its own
box, labelled with the model it is for, and a code scanned into a box is only accepted when
it is that exact model and kind. So the operator does not have to know what a serial names,
and a part from the wrong line cannot slip in.

This is built only when config.ini says ``[ui] mode = simple`` (the default; see
config.ui_mode); it reuses RunTab's loading, checking and writing, and overrides only what
is on screen.

Enter in a box is the whole gesture: the code is checked against that box's component, and
if it belongs the cursor moves on to the next box that still needs one - the last box saves
the unit. A code that does not belong is reported in the status line and cleared, with the
cursor left in the box it was typed into, so the operator rescans without looking away.
"""
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QGroupBox,
                             QLabel, QLineEdit, QComboBox, QPushButton)

from tab_run import (RunTab, STATE_IDLE, STATE_ASSEMBLY, STATE_COMPONENT)

# A box that already holds its code, so the whole panel shows at a glance what is still
# waiting. The same light green the classic screen paints a filled row.
_FILLED_STYLE = "background-color: #d2f0d2;"

# The status line is what the operator reads at a glance from across the station, and the two
# buttons are the only controls on the right, so both are set larger than the rest of the
# screen (the application font is Arial 10). The buttons keep the width their own label asks
# for and only get a minimum height, so they are a bigger thing to hit without being wide.
_BIG_FONT_POINTS = 14
_BUTTON_MIN_HEIGHT = 48


class ScanBox:
    """One textbox and the component instance it stands for."""

    def __init__(self, kind, model, position, edit):
        """Bind the box's text field to the component instance it stands for."""
        self.kind = kind
        self.model = model
        self.position = position
        self.edit = edit


class SimpleRunTab(RunTab):
    """Two panels stacked: who is working and on what, then a box per component.

    The top panel is the classic screen's Input panel, unchanged. The bottom one is rebuilt
    from the work order's product BOM, so choosing another work order adds or removes boxes,
    and each box only accepts the component it is labelled with.
    """

    # ------------------------------ UI ------------------------------
    def init_ui(self):
        """Build the input panel on top and the unit serial, component boxes and buttons below."""
        # Set before anything can touch them: the base __init__ calls init_ui, and the
        # last line here already goes through _set_state, which reads self._boxes.
        self._boxes = []          # [ScanBox], one per expected instance
        self._slot_keys = []      # [(kind, model, position)] the boxes were built for
        self._pending_box = None  # the box whose code a check is in flight for

        # --- top: the operator and the work order (the classic Input panel) ------------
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

        # --- bottom: the unit serial and a box per component on the left, the buttons to
        # their right, stacked - the two things the operator works with, side by side.
        scan_group = QGroupBox("Scan")
        scan_layout = QVBoxLayout()

        self.unit_edit = QLineEdit()
        self.unit_edit.returnPressed.connect(self.on_unit_scan)
        unit_row = QHBoxLayout()
        unit_label = QLabel("Unit serial")
        unit_label.setMinimumWidth(240)
        unit_row.addWidget(unit_label)
        unit_row.addWidget(self.unit_edit, 1)

        self._boxes_host = QWidget()
        self._boxes_layout = QVBoxLayout(self._boxes_host)
        self._boxes_layout.setContentsMargins(0, 0, 0, 0)

        boxes_column = QVBoxLayout()
        boxes_column.addLayout(unit_row)
        boxes_column.addWidget(self._boxes_host)
        boxes_column.addStretch(1)

        self.save_btn = QPushButton("Save")
        self.save_btn.clicked.connect(self._submit)      # a retry after a failed save
        self.cancel_btn = QPushButton("Cancel unit")
        self.cancel_btn.clicked.connect(self.on_cancel)
        button_font = self.save_btn.font()
        button_font.setPointSize(_BIG_FONT_POINTS)
        for button in (self.save_btn, self.cancel_btn):
            button.setFont(button_font)
            button.setMinimumHeight(_BUTTON_MIN_HEIGHT)

        buttons_column = QVBoxLayout()
        buttons_column.addWidget(self.save_btn)
        buttons_column.addWidget(self.cancel_btn)
        buttons_column.addStretch(1)

        columns = QHBoxLayout()
        columns.addLayout(boxes_column, 1)               # the boxes take the width
        columns.addLayout(buttons_column)
        scan_layout.addLayout(columns)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        status_font = self.status_label.font()
        status_font.setPointSize(_BIG_FONT_POINTS)
        self.status_label.setFont(status_font)
        scan_layout.addWidget(self.status_label)
        scan_group.setLayout(scan_layout)

        root = QVBoxLayout()
        root.addWidget(input_group)
        root.addWidget(scan_group, 1)
        self.setLayout(root)
        self._set_state(STATE_IDLE)

    # ------------------------------ the boxes ------------------------------
    def _refresh_bom_table(self):
        """Put the unit serial on screen and bring the boxes in line with the unit.

        Called wherever the classic screen repaints its table - a product loaded, a unit
        carried over, a code accepted, a unit reset - so this is the one place the boxes
        follow the session. The boxes are rebuilt only when the set of instances changes
        (a different product); otherwise their codes and colour are refreshed in place, so a
        box the operator is working in is not thrown away.
        """
        self.unit_edit.setText(self.serial or '')
        slots = self.session.slots() if self.session else []
        keys = [(kind, model, position) for kind, model, position, _ in slots]
        if keys != self._slot_keys:
            self._build_boxes(slots)
            self._slot_keys = keys
        self._fill_boxes(slots)

    def _clear_scan(self):
        """No work order: take the boxes away and forget the unit."""
        self._slot_keys = []
        self._build_boxes([])
        self.unit_edit.clear()
        self.status_label.clear()

    def _build_boxes(self, slots):
        """One labelled row per instance, in the order the BOM lists them."""
        self._clear_box_rows()
        self._boxes = []
        totals = {}
        for kind, model, _, _ in slots:
            totals[(kind, model)] = totals.get((kind, model), 0) + 1
        for kind, model, position, _ in slots:
            edit = QLineEdit()
            box = ScanBox(kind, model, position, edit)
            edit.returnPressed.connect(lambda box=box: self._on_box_return(box))
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            label = QLabel(self._box_label(model, position, totals[(kind, model)]))
            label.setMinimumWidth(240)
            row_layout.addWidget(label)
            row_layout.addWidget(edit, 1)
            self._boxes_layout.addWidget(row)
            self._boxes.append(box)

    def _clear_box_rows(self):
        """Remove and free every box row widget from the layout."""
        while self._boxes_layout.count():
            item = self._boxes_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _box_label(self, model, position, total):
        """What the box is for: the component's name, and which of how many it is.

        The model id is deliberately not shown: the label is for the operator, who reads the
        part by its name, and the id is already on the box itself (ScanBox.model) and in the
        Log lines. A model whose name is missing falls back to its id, so a box is never
        labelled with nothing.
        """
        text = self.model_names.get(model) or model
        if total > 1:
            text += f"   ({position + 1}/{total})"
        return text

    def _fill_boxes(self, slots):
        """Show the code each instance holds, green once it has one."""
        for box, (_, _, _, code) in zip(self._boxes, slots):
            if box.edit.text() != code:
                box.edit.setText(code)
            box.edit.setStyleSheet(_FILLED_STYLE if code else '')

    # ------------------------------ scanning ------------------------------
    def on_unit_scan(self):
        """Enter in the unit-serial box: check the serial as the unit being built."""
        # Cleared like the classic screen's box, so a second scan cannot append to the code
        # already there while the unit is being looked up.
        text = self.unit_edit.text().strip()
        self.unit_edit.clear()
        if text:
            self._check_assembly_serial(text)

    def _on_box_return(self, box):
        """Enter in one box: its code has to be the component that box is for."""
        code = box.edit.text().strip()
        if not code:
            return
        self._pending_box = box
        self._accept_component(code, expected=(box.kind, box.model))

    def _accept(self, kind, model, code):
        """A code went in, or was refused and already cleared: settle the cursor either way.

        The box that was scanned into is the one the operator must not lose. If the code
        went in, the cursor moves on to the next box that still needs one - which is how the
        last box ends up saving the unit, because the base class saves on the scan that
        completes the BOM. If the code was refused, _warn has cleared the box and the cursor
        stays there for the rescan.
        """
        box = self._pending_box
        super()._accept(kind, model, code)
        # _warn clears the pending box when it refuses a code, so one still set means the
        # code went in.
        accepted = self._pending_box is not None
        self._pending_box = None
        self._set_state(self.state)
        if box is None:
            return
        if accepted:
            self._focus_after(box)
        else:
            box.edit.setFocus()

    # ------------------------------ state and messages ------------------------------
    def _set_state(self, state):
        """Enable the unit serial first, then the component boxes, and nothing else."""
        self.state = state
        unit_ready = state == STATE_ASSEMBLY
        component_ready = state == STATE_COMPONENT
        self.unit_edit.setEnabled(unit_ready)
        self.unit_edit.setPlaceholderText(
            "Scan the unit serial, then press Enter" if unit_ready else "")
        for box in self._boxes:
            box.edit.setEnabled(component_ready and not box.edit.text())
        self.cancel_btn.setEnabled(state in (STATE_ASSEMBLY, STATE_COMPONENT))
        # Only ever a retry: a complete unit is saved on the scan that completes it.
        self.save_btn.setEnabled(component_ready and self.session is not None
                                 and self.session.complete())
        if unit_ready:
            self.unit_edit.setFocus()
        elif component_ready and not self._focus_first_empty() and self.save_btn.isEnabled():
            # Every box is full, so the only thing left is a save that is still owed - the one
            # the link interrupted. Put the cursor on the button so Enter means "try again".
            self.save_btn.setFocus()

    def _focus_first_empty(self):
        """Focus the first box still waiting for a code; True when there was one to focus."""
        for box in self._boxes:
            if box.edit.isEnabled():
                box.edit.setFocus()
                return True
        return False

    def _focus_after(self, box):
        """The next box still waiting for a code, starting after the one just filled.

        Wraps, so a box filled out of order still leaves the cursor on the earliest gap
        rather than nowhere. When nothing is left to scan the unit is complete and every box
        is shut, so no focus is taken - the save is already on its way.
        """
        start = self._boxes.index(box) if box in self._boxes else -1
        for step in range(1, len(self._boxes) + 1):
            candidate = self._boxes[(start + step) % len(self._boxes)]
            if candidate.edit.isEnabled():
                candidate.edit.setFocus()
                return

    def on_cancel(self):
        """Drop what has been scanned for this unit and start again from a unit serial."""
        self.unit_edit.clear()
        self._reset_unit()
        self._set_state(STATE_ASSEMBLY if self.session else STATE_IDLE)
        self._say("Unit cancelled - scan the unit serial to start again")

    def _say(self, message):
        """Show a message in the status line instead of the classic screen's message box."""
        self.status_label.setText(message)

    def _warn(self, message):
        """Report a refused code in the status line, and free the box that carried it.

        No dialog: a mis-scan is ordinary here and the operator is mid-flow, so the reason
        goes to the status line, the way the classic screen puts it in its message box. The
        box is emptied and keeps the cursor, ready for the rescan.
        """
        box, self._pending_box = self._pending_box, None
        self._say(message)
        self.log_signal.emit("Warning", "Scan rejected", message)
        if box is not None:
            box.edit.clear()
            box.edit.setFocus()
