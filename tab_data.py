# tab_data.py
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableWidget,
                             QTableWidgetItem, QPushButton, QHeaderView,
                             QMessageBox, QDialog, QFormLayout, QLineEdit,
                             QDialogButtonBox)
from PyQt5.QtCore import Qt, pyqtSignal
from database import (fetch_table_data, get_table_columns, get_primary_key,
                      get_identity_columns, insert_row, update_row, delete_row)


class InsertEditDialog(QDialog):
    """Dialog for inserting or editing a row"""
    def __init__(self, table_name, col_names, row_data=None, auto_cols=None, parent=None):
        super().__init__(parent)
        self.table_name = table_name
        self.col_names = col_names
        self.row_data = row_data
        self.auto_cols = auto_cols or set()
        self.setWindowTitle("Edit Row" if row_data else "Insert Row")
        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout()
        form = QFormLayout()
        self.inputs = []
        for i, col in enumerate(self.col_names):
            edit = QLineEdit()
            if self.row_data is not None and i < len(self.row_data):
                edit.setText(str(self.row_data[i]))
            if col in self.auto_cols:
                edit.setPlaceholderText("(auto)")
            form.addRow(col + ":", edit)
            self.inputs.append(edit)

        layout.addLayout(form)
        btn_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btn_box.accepted.connect(self.accept)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)
        self.setLayout(layout)

    def get_values(self):
        return [edit.text().strip() for edit in self.inputs]


class DataTab(QWidget):
    # Define log signal: category, event, details
    log_signal = pyqtSignal(str, str, str)

    def __init__(self, table_name, parent=None):
        super().__init__(parent)
        self.table_name = table_name
        self.col_names = []
        self.pk_col = None
        self.identity_cols = []
        self.rows = []
        self.init_ui()
        self.refresh()
        # Log table load operation
        self.log_signal.emit("Table", "Loaded", f"Table '{table_name}' loaded")

    def init_ui(self):
        layout = QVBoxLayout()

        btn_layout = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh)
        self.insert_btn = QPushButton("Insert Row")
        self.insert_btn.clicked.connect(self.insert_row)
        self.edit_btn = QPushButton("Edit Row")
        self.edit_btn.clicked.connect(self.edit_row)
        self.delete_btn = QPushButton("Delete Row")
        self.delete_btn.clicked.connect(self.delete_row)
        btn_layout.addWidget(self.refresh_btn)
        btn_layout.addWidget(self.insert_btn)
        btn_layout.addWidget(self.edit_btn)
        btn_layout.addWidget(self.delete_btn)
        btn_layout.addStretch()
        layout.addLayout(btn_layout)

        self.table = QTableWidget()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        layout.addWidget(self.table)

        self.setLayout(layout)

    def refresh(self):
        """Load data from the database and refresh the table, while preserving user-adjusted column widths"""
        old_col_widths = []
        if self.table.columnCount() > 0:
            old_col_widths = [self.table.columnWidth(i) for i in range(self.table.columnCount())]

        try:
            self.col_names, self.rows = fetch_table_data(self.table_name, limit=1000)
            self.pk_col = get_primary_key(self.table_name)
            self.identity_cols = get_identity_columns(self.table_name)
        except Exception as e:
            error_msg = f"Failed to load data from table '{self.table_name}': {e}"
            self.log_signal.emit("Error", "Refresh failed", error_msg)
            QMessageBox.critical(self, "Error", error_msg)
            return

        self.table.setColumnCount(len(self.col_names))
        self.table.setHorizontalHeaderLabels(self.col_names)
        self.table.setRowCount(len(self.rows))
        for row_idx, row_data in enumerate(self.rows):
            for col_idx, val in enumerate(row_data):
                item = QTableWidgetItem(str(val) if val is not None else "")
                self.table.setItem(row_idx, col_idx, item)

        if old_col_widths and len(old_col_widths) == len(self.col_names):
            for i, width in enumerate(old_col_widths):
                self.table.setColumnWidth(i, width)
        else:
            self.table.resizeColumnsToContents()

        self.log_signal.emit("Info", "Refreshed", f"Table '{self.table_name}' refreshed, {len(self.rows)} rows")

    def insert_row(self):
        if not self.col_names:
            return
        dialog = InsertEditDialog(self.table_name, self.col_names, auto_cols=self.identity_cols, parent=self)
        if dialog.exec_():
            values = dialog.get_values()
            insert_cols = []
            insert_vals = []
            for col, val in zip(self.col_names, values):
                if col in self.identity_cols and val == "":
                    continue
                insert_cols.append(col)
                insert_vals.append(val)
            if any(v == "" for v in insert_vals):
                self.log_signal.emit("Warning", "Insert rejected", "Empty fields")
                QMessageBox.warning(self, "Warning", "All fields must be filled (use NULL if not needed)")
                return
            try:
                insert_row(self.table_name, insert_cols, insert_vals)
                self.log_signal.emit("Insert", "Success", f"Table '{self.table_name}', values: {insert_vals}")
                QMessageBox.information(self, "Success", "Row inserted")
                self.refresh()
            except Exception as e:
                error_msg = f"Insert failed: {e}"
                self.log_signal.emit("Error", "Insert failed", error_msg)
                QMessageBox.critical(self, "Error", error_msg)

    def edit_row(self):
        if not self.pk_col:
            self.log_signal.emit("Warning", "Edit rejected", f"Table '{self.table_name}' has no primary key")
            QMessageBox.warning(self, "Warning", "This table has no primary key, cannot edit.")
            return
        selected = self.table.currentRow()
        if selected < 0:
            self.log_signal.emit("Warning", "Edit rejected", "No row selected")
            QMessageBox.warning(self, "Warning", "Please select a row first.")
            return
        pk_index = self.col_names.index(self.pk_col)
        pk_value = self.table.item(selected, pk_index).text()
        row_data = [self.table.item(selected, c).text() for c in range(len(self.col_names))]
        dialog = InsertEditDialog(self.table_name, self.col_names, row_data, parent=self)
        if dialog.exec_():
            new_values = dialog.get_values()
            try:
                update_row(self.table_name, self.pk_col, pk_value, self.col_names, new_values)
                self.log_signal.emit("Update", "Success", f"Table '{self.table_name}', PK={pk_value}, new values: {new_values}")
                QMessageBox.information(self, "Success", "Row updated")
                self.refresh()
            except Exception as e:
                error_msg = f"Update failed: {e}"
                self.log_signal.emit("Error", "Update failed", error_msg)
                QMessageBox.critical(self, "Error", error_msg)

    def delete_row(self):
        if not self.pk_col:
            self.log_signal.emit("Warning", "Delete rejected", f"Table '{self.table_name}' has no primary key")
            QMessageBox.warning(self, "Warning", "This table has no primary key, cannot delete.")
            return
        selected = self.table.currentRow()
        if selected < 0:
            self.log_signal.emit("Warning", "Delete rejected", "No row selected")
            QMessageBox.warning(self, "Warning", "Please select a row first.")
            return
        pk_index = self.col_names.index(self.pk_col)
        pk_value = self.table.item(selected, pk_index).text()
        reply = QMessageBox.question(self, "Confirm Deletion",
                                     f"Are you sure you want to delete the row with primary key {pk_value}?",
                                     QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            try:
                delete_row(self.table_name, self.pk_col, pk_value)
                self.log_signal.emit("Delete", "Success", f"Table '{self.table_name}', PK={pk_value}")
                QMessageBox.information(self, "Success", "Row deleted")
                self.refresh()
            except Exception as e:
                error_msg = f"Delete failed: {e}"
                self.log_signal.emit("Error", "Delete failed", error_msg)
                QMessageBox.critical(self, "Error", error_msg)