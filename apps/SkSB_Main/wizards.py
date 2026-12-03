# wizards.py
"""Guided forms for the records an ordinary user creates most often.

The single-table ones open the same foreign-key-aware dialog the table tabs use. An
employee has no foreign key but does have six access flags, so that form is its own
dialog of ticks rather than a column of true/false text. The product wizard is the one
form that writes several tables at once (a product model and its whole BOM) in a single
transaction, so the parent rows a foreign key needs are created by the form instead of
by the user.

Every model - a part, a battery, a product - is a row in `model`, and what a
product is built from is `bom_line`. A battery is an ordinary BOM line.
"""
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                             QGroupBox, QLabel, QLineEdit, QComboBox, QPushButton,
                             QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox,
                             QDialog, QDialogButtonBox, QCheckBox, QFileDialog,
                             QInputDialog)
from PyQt5.QtCore import pyqtSignal

from database import (get_column_info, get_foreign_keys, fetch_fk_options,
                      insert_row, save_product)
from tab_data import (InsertEditDialog, default_operator, identity_columns,
                      statement_values)
import pcba_import


def _fk_combo(ref_table, ref_column, blank=True):
    """A dropdown of the parent rows (value -> readable display)."""
    combo = QComboBox()
    if blank:
        combo.addItem("(none)", None)
    for value, text in fetch_fk_options(ref_table, ref_column):
        combo.addItem(text, value)
    return combo


# A work order opened here always starts PROCESSING: it is opened because the line is about
# to run it, and a COMPLETED or CANCELLED order accepts no units. Moving it on afterwards is
# done from the work_order table tab, which still edits the column.
WORK_ORDER_FIXED = {'status': 'PROCESSING'}

# created_time is neither asked for nor sent: the column defaults to now(), so the database
# stamps the moment the order was opened. A field for it would only invite a wrong timestamp,
# and the workstation clock is not the authority on when the row was created.
WORK_ORDER_HIDDEN = ('created_time',)


def editable_columns(columns, fixed, hidden=()):
    """The columns the insert form shows: everything the operator gets to set.

    `fixed` columns are written with a value the form never sees; `hidden` columns are left
    to the database entirely (they need a default of their own).
    """
    hidden = set(fixed) | set(hidden)
    return [col for col in columns if col['name'] not in hidden]


def statement_with_fixed(columns, texts, fixed):
    """(column names, values) for the insert: what the form returned, plus the fixed ones."""
    col_names, values = statement_values(columns, texts)
    for name, value in fixed.items():
        col_names.append(name)
        values.append(value)
    return col_names, values


class BomEditor(QWidget):
    """A small table of (component model, quantity) rows, the model from a dropdown.

    The dropdown offers the whole catalogue: a line can be a part, a battery or a
    sub-product, and nothing in the schema treats them differently.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Model", "Quantity"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        layout.addWidget(self.table)

        buttons = QHBoxLayout()
        add = QPushButton("Add row")
        add.clicked.connect(self.add_row)
        remove = QPushButton("Remove selected")
        remove.clicked.connect(self.remove_row)
        buttons.addWidget(add)
        buttons.addWidget(remove)
        buttons.addStretch()
        layout.addLayout(buttons)

    def add_row(self):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setCellWidget(row, 0, _fk_combo('model', 'id', blank=False))
        self.table.setItem(row, 1, QTableWidgetItem("1"))

    def remove_row(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)

    def rows(self):
        """[(model_id, quantity)] for the rows that name a model."""
        out = []
        for row in range(self.table.rowCount()):
            combo = self.table.cellWidget(row, 0)
            item = self.table.item(row, 1)
            if combo is None or combo.currentData() is None:
                continue
            try:
                quantity = int((item.text() if item else "1") or "1")
            except ValueError:
                raise ValueError(f"row {row + 1}: quantity is not a whole number")
            out.append((str(combo.currentData()), quantity))
        return out


class ProductWizardDialog(QDialog):
    """A product model and its BOM in one form, written in one transaction."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New product")
        layout = QVBoxLayout()

        form = QFormLayout()
        self.id_edit = QLineEdit()
        self.name_edit = QLineEdit()
        form.addRow("Product id:", self.id_edit)
        form.addRow("Name:", self.name_edit)
        layout.addLayout(form)

        bom_group = QGroupBox("Bill of materials (bom_line)")
        bom_layout = QVBoxLayout()
        self.bom = BomEditor()
        bom_layout.addWidget(self.bom)
        bom_group.setLayout(bom_layout)
        layout.addWidget(bom_group)

        btn = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btn.accepted.connect(self.accept)
        btn.rejected.connect(self.reject)
        layout.addWidget(btn)
        self.setLayout(layout)

    def collect(self):
        product_id = self.id_edit.text().strip()
        if not product_id:
            raise ValueError("the product id is required")
        name = self.name_edit.text().strip()
        if not name:
            raise ValueError("the name is required: model.name is NOT NULL")
        return product_id, name, self.bom.rows()


# The stations an employee may be granted, in the order the form lists them. The label is
# what the operator calls the station; the column is the employee.*_access flag the
# station itself checks before it lets someone in.
EMPLOYEE_STATIONS = (
    ('bs_access', 'Battery Sorting'),
    ('pc_access', 'Polarity Check'),
    ('wd_access', 'Welding'),
    ('bc_access', 'Barcode Linking'),
    ('ft_access', 'Functional Test'),
    ('hp_access', 'Hi-Pot Test'),
)


def employee_row(employee_id, name, active, access):
    """(column names, values) for one employee insert.

    `access` maps each station's column to whether its tick is on; a station missing from
    the map is not granted. All six flags are always written, so leaving every tick empty
    stores FALSE instead of depending on a column default that only `active` has.
    """
    employee_id = (employee_id or '').strip()
    if not employee_id:
        raise ValueError("the employee ID is required")
    col_names = ['id', 'name', 'active'] + [column for column, _ in EMPLOYEE_STATIONS]
    values = [employee_id, (name or '').strip() or None, bool(active)]
    values += [bool(access.get(column)) for column, _ in EMPLOYEE_STATIONS]
    return col_names, values


class EmployeeWizardDialog(QDialog):
    """An employee in two parts: who they are, then which stations they may run.

    The access flags are ticks rather than a column of true/false text, because granting
    a station is a yes/no decision and typing `true` next to the wrong column is easy.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Create New Employee")
        self.setMinimumWidth(380)
        layout = QVBoxLayout()

        details = QFormLayout()
        self.id_edit = QLineEdit()
        self.id_edit.setPlaceholderText("Employee ID")
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Full name")
        self.active_tick = QCheckBox()
        self.active_tick.setChecked(True)
        self.active_tick.setToolTip(
            "An inactive employee keeps their records but cannot log in at a station")
        details.addRow("ID", self.id_edit)
        details.addRow("Name", self.name_edit)
        details.addRow("Active", self.active_tick)
        layout.addLayout(details)
        layout.addSpacing(8)

        access = QGroupBox("Station Access")
        access_form = QFormLayout()
        self.access_ticks = {}
        for column, label in EMPLOYEE_STATIONS:
            tick = QCheckBox()
            tick.setToolTip(f"Allow this employee to run the {label} station")
            access_form.addRow(label, tick)
            self.access_ticks[column] = tick
        access.setLayout(access_form)
        layout.addWidget(access)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setLayout(layout)

    def _access(self):
        """{station column: tick state}, the input employee_row expects."""
        return {column: tick.isChecked() for column, tick in self.access_ticks.items()}

    def collect(self):
        return employee_row(self.id_edit.text(), self.name_edit.text(),
                            self.active_tick.isChecked(), self._access())

    def accept(self):
        """Keep the form open while the ID is missing: it is the row's key."""
        try:
            self.collect()
        except ValueError as e:
            QMessageBox.warning(self, "Employee", str(e))
            return
        super().accept()


class WizardsTab(QWidget):
    """One button per common record, plus the product wizard and the PCBA import."""

    log_signal = pyqtSignal(str, str, str)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout()
        layout.addWidget(QLabel("Create a record with a guided form. Foreign keys are "
                                "chosen from a list, so no id has to be typed by hand."))
        employee_btn = QPushButton("New employee")
        employee_btn.clicked.connect(self._employee)
        layout.addWidget(employee_btn)
        work_order_btn = QPushButton("New work order")
        work_order_btn.clicked.connect(
            lambda: self._insert("work_order", fixed=WORK_ORDER_FIXED,
                                 hidden=WORK_ORDER_HIDDEN))
        layout.addWidget(work_order_btn)
        # A part model is a plain row in the catalogue; the kind is what makes it a part.
        part_btn = QPushButton("New part model")
        part_btn.clicked.connect(lambda: self._insert("model", {"kind": "part"}))
        layout.addWidget(part_btn)
        product_btn = QPushButton("New product (with BOM)")
        product_btn.clicked.connect(self._product)
        layout.addWidget(product_btn)
        layout.addStretch()
        # The supplier's step logs are also how records come in, so the file action sits
        # here with the forms rather than on a menu of its own.
        import_btn = QPushButton("Import PCBA results...")
        import_btn.clicked.connect(self.import_pcba_results)
        layout.addWidget(import_btn)
        self.setLayout(layout)

    def _employee(self):
        """The employee form: who they are, then which stations they may run."""
        dialog = EmployeeWizardDialog(self)
        if not dialog.exec_():
            return
        try:
            col_names, values = dialog.collect()
            insert_row('employee', col_names, values)
        except Exception as e:
            self.log_signal.emit("Error", "employee insert failed", str(e))
            QMessageBox.critical(self, "Error", str(e))
            return
        self.log_signal.emit("Insert", "Success", f"New employee {values[0]}")
        QMessageBox.information(self, "Created", f"Employee {values[0]} created")

    def import_pcba_results(self):
        """Import the step logs the supplier sends back with the boards."""
        folder = QFileDialog.getExistingDirectory(
            self, "Choose the folder holding the supplier's PCBA CSVs")
        if not folder:
            return
        operator, accepted = QInputDialog.getText(
            self, "Import PCBA results",
            "Operator (written to item.registered_by and ft_result.employee_id):",
            text=default_operator())
        if not accepted:
            return

        try:
            summary = pcba_import.import_runs(folder, operator)
        except Exception as exc:
            self.log_signal.emit("Error", "PCBA import failed", str(exc))
            QMessageBox.critical(self, "Import failed", str(exc))
            return

        for name, why in summary['failed']:
            self.log_signal.emit("PCBA import", "Refused", f"{name}: {why}")
        counts = f"{len(summary['imported'])} run(s), {summary['details']} step row(s)"
        self.log_signal.emit(
            "PCBA import", "Finished",
            f"{counts}; skipped {len(summary['skipped'])}, refused "
            f"{len(summary['failed'])}, operator {operator}, folder {folder}")

        message = f"Imported {counts} from {folder}."
        if summary['skipped']:
            message += f"\n\nAlready in the database, skipped: {len(summary['skipped'])}"
        if summary['failed']:
            message += f"\n\nRefused: {len(summary['failed'])}"
            for name, why in summary['failed'][:10]:
                message += f"\n{name}: {why}"
            if len(summary['failed']) > 10:
                message += f"\n... and {len(summary['failed']) - 10} more (see the Log page)"
        QMessageBox.information(self, "PCBA import", message)

    def _insert(self, table, defaults=None, fixed=None, hidden=()):
        """Open the insert form for one table and write back what it returned.

        `defaults` fills a field in for the operator to change. `fixed` columns are not
        shown at all: the form cannot offer them, and the value given here is what is
        written. `hidden` columns are not shown either, and nothing is sent for them - the
        database fills them from their default.
        """
        fixed = fixed or {}
        try:
            columns = editable_columns(get_column_info(table), fixed, hidden)
            fk_map = get_foreign_keys(table)
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))
            return
        dialog = InsertEditDialog(table, columns,
                                  identity_cols=identity_columns(columns),
                                  parent=self, fk_map=fk_map, defaults=defaults)
        if not dialog.exec_():
            return
        try:
            col_names, values = statement_with_fixed(columns, dialog.get_values(), fixed)
            insert_row(table, col_names, values)
        except Exception as e:
            self.log_signal.emit("Error", f"{table} insert failed", str(e))
            QMessageBox.critical(self, "Error", str(e))
            return
        self.log_signal.emit("Insert", "Success", f"New {table} row")
        QMessageBox.information(self, "Created", f"New {table} row created")

    def _product(self):
        dialog = ProductWizardDialog(self)
        if not dialog.exec_():
            return
        try:
            product_id, name, bom_lines = dialog.collect()
            save_product(product_id, name, bom_lines)
        except Exception as e:
            self.log_signal.emit("Error", "Product insert failed", str(e))
            QMessageBox.critical(self, "Error", str(e))
            return
        self.log_signal.emit("Insert", "Success", f"Product {product_id} with BOM")
        QMessageBox.information(self, "Created", f"Product {product_id} created")
