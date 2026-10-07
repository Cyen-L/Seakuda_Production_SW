# wizards.py
"""Guided forms for the records an ordinary user creates most often.

The single-table ones open the same foreign-key-aware dialog the table tabs use;
the product wizard is the one form that writes several tables at once (a product
model and its whole BOM) in a single transaction, so the parent rows a foreign key
needs are created by the form instead of by the user.

Every model - a part, a battery, a product - is a row in `model`, and what a
product is built from is `bom_line`. A battery is an ordinary BOM line.
"""
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
                             QGroupBox, QLabel, QLineEdit, QComboBox, QPushButton,
                             QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox,
                             QDialog, QDialogButtonBox)
from PyQt5.QtCore import pyqtSignal

from database import (get_column_info, get_foreign_keys, fetch_fk_options,
                      insert_row, save_product)
from tab_data import InsertEditDialog, identity_columns, statement_values


def _fk_combo(ref_table, ref_column, blank=True):
    """A dropdown of the parent rows (value -> readable display)."""
    combo = QComboBox()
    if blank:
        combo.addItem("(none)", None)
    for value, text in fetch_fk_options(ref_table, ref_column):
        combo.addItem(text, value)
    return combo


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


class WizardsTab(QWidget):
    """One button per common record, plus the product wizard."""

    log_signal = pyqtSignal(str, str, str)

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout()
        layout.addWidget(QLabel("Create a record with a guided form. Foreign keys are "
                                "chosen from a list, so no id has to be typed by hand."))
        for label, table in (("New employee", "employee"),
                             ("New work order", "work_order")):
            button = QPushButton(label)
            button.clicked.connect(lambda _, t=table: self._insert(t))
            layout.addWidget(button)
        # A part model is a plain row in the catalogue; the kind is what makes it a part.
        part_btn = QPushButton("New part model")
        part_btn.clicked.connect(lambda: self._insert("model", {"kind": "part"}))
        layout.addWidget(part_btn)
        product_btn = QPushButton("New product (with BOM)")
        product_btn.clicked.connect(self._product)
        layout.addWidget(product_btn)
        layout.addStretch()
        self.setLayout(layout)

    def _insert(self, table, defaults=None):
        try:
            columns = get_column_info(table)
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
            col_names, values = statement_values(columns, dialog.get_values())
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
