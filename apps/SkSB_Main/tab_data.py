# tab_data.py
import os

from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableWidget,
                             QTableWidgetItem, QPushButton, QHeaderView,
                             QMessageBox, QDialog, QFormLayout, QLineEdit,
                             QComboBox, QDialogButtonBox, QLabel)
from PyQt5.QtCore import Qt, pyqtSignal
from database import (fetch_table_data, count_table_rows, get_column_info,
                      get_primary_keys, get_foreign_keys, fetch_fk_options,
                      insert_row, update_row, delete_row, replace_component,
                      composition_details)

# One page of rows per table tab. Loading a whole table into a QTableWidget stalls
# the window once it is a few thousand rows wide, and nobody reads that far down
# anyway - paging is enough.
PAGE_SIZE = 1000

# The one table that gets the swap action: a composition row is one fitted component,
# and replacing it is a pair of writes the generic editor would leave half done.
COMPOSITION_TABLE = 'composition'


def default_operator():
    """A starting value for the operator box: the Windows account, correctable."""
    return os.environ.get('USERNAME') or 'DB MANAGER'


def page_label(offset, shown, total):
    """`Showing 1-1000 of 9130`, so a truncated view says so instead of lying."""
    if total == 0:
        return 'No rows'
    if shown == 0:
        return f'No rows at {offset + 1}-{total}'
    return f'Showing {offset + 1}-{offset + shown} of {total}'


def format_cell(value, kind):
    """Render one database value as the text shown in the grid.

    A binary payload is rendered as its size: the bytes mean nothing in a text
    cell, and showing them invites an edit that would destroy the stored value.
    """
    if value is None:
        return ""
    if kind == 'binary':
        return f"<binary {len(value)} bytes>"
    if kind == 'array':
        return ', '.join(str(element) for element in value)
    return str(value)


def parse_array(text):
    """Turn '1.2, 3.4' into [1.2, 3.4]; empty text is a NULL array.

    Every array in this database holds numbers, so an element that is not a
    number is reported instead of being stored as text.
    """
    elements = [part.strip() for part in text.split(',') if part.strip()]
    if not elements:
        return None
    try:
        return [float(element) for element in elements]
    except ValueError:
        raise ValueError(f"'{text}' is not a list of numbers")


def statement_values(columns, texts):
    """Map the dialog text to the (column names, values) of a statement.

    An empty field means: nothing to send for a column the database generates,
    NULL for a column that accepts NULL, and the column default where NULL is not
    allowed. A column that is NOT NULL without a default has to be filled in.
    Binary columns are always left out, so saving never rewrites the stored
    payload - the bytes cannot survive a round trip through a text field.
    """
    col_names, values = [], []
    for col, text in zip(columns, texts):
        name = col['name']
        if col['kind'] == 'binary':
            continue
        text = text.strip()
        if text == "":
            if col['identity']:
                continue
            if col['nullable']:
                col_names.append(name)
                values.append(None)
                continue
            if col['has_default']:
                continue
            raise ValueError(f"column '{name}' is NOT NULL and has no default, a value is required")
        if col['kind'] == 'array':
            values.append(parse_array(text))
        else:
            values.append(text)
        col_names.append(name)
    return col_names, values


def identity_columns(columns):
    return [col['name'] for col in columns if col['identity']]


class InsertEditDialog(QDialog):
    """Dialog for inserting or editing a row.

    A foreign-key column is a dropdown of the parent rows instead of a free text
    box, so an ordinary user cannot type an id that does not exist. The "+ New"
    button beside it creates a missing parent row without leaving the form.
    """

    def __init__(self, table_name, columns, row_data=None, identity_cols=(),
                 parent=None, fk_map=None, defaults=None):
        super().__init__(parent)
        self.table_name = table_name
        self.columns = columns
        self.row_data = row_data
        self.identity_cols = identity_cols or set()
        self.fk_map = fk_map or {}          # column -> (ref_table, ref_column)
        self.defaults = defaults or {}      # column -> value a new row starts with
        self.combos = {}                    # column -> QComboBox for the foreign keys
        self.setWindowTitle("Edit Row" if row_data else "Insert Row")
        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout()
        form = QFormLayout()
        self.inputs = []
        for i, col in enumerate(self.columns):
            name = col['name']
            current = None
            if self.row_data is not None and i < len(self.row_data):
                current = self.row_data[i]

            if name in self.fk_map:
                ref_table, ref_column = self.fk_map[name]
                widget, combo = self._foreign_key_row(ref_table, ref_column, current)
                self.combos[name] = combo
                form.addRow(name + ":", widget)
                self.inputs.append(combo)
                continue

            edit = QLineEdit()
            if current is not None:
                edit.setText(str(current))
            elif name in self.defaults:
                edit.setText(str(self.defaults[name]))
            if col['kind'] == 'binary':
                edit.setReadOnly(True)
                edit.setPlaceholderText("(binary, read-only)")
            elif col['kind'] == 'array':
                edit.setPlaceholderText("(comma-separated values)")
            elif name in self.identity_cols:
                edit.setPlaceholderText("(auto)")
            form.addRow(name + ":", edit)
            self.inputs.append(edit)

        layout.addLayout(form)
        btn_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btn_box.accepted.connect(self.accept)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)
        self.setLayout(layout)

    def _foreign_key_row(self, ref_table, ref_column, current):
        """(widget, combo) for one foreign-key column: a dropdown plus "+ New"."""
        combo = QComboBox()
        self._fill_combo(combo, ref_table, ref_column, current)

        new_btn = QPushButton("+ New")
        new_btn.setToolTip(f"Create a new {ref_table} row")
        new_btn.clicked.connect(
            lambda: self._create_parent(ref_table, ref_column, combo))

        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(combo, 1)
        h.addWidget(new_btn)
        return row, combo

    @staticmethod
    def _fill_combo(combo, ref_table, ref_column, current):
        combo.clear()
        combo.addItem("(none)", None)
        for value, text in fetch_fk_options(ref_table, ref_column):
            combo.addItem(text, value)
        if current is not None and str(current) != "":
            index = combo.findData(current)
            if index < 0:
                index = combo.findData(str(current))
            if index < 0:
                combo.addItem(f"{current}  (not found)", current)
                index = combo.count() - 1
            combo.setCurrentIndex(index)

    def _create_parent(self, ref_table, ref_column, combo):
        """Open an insert form for the parent table and select the new row."""
        try:
            parent_columns = get_column_info(ref_table)
            parent_fks = get_foreign_keys(ref_table)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Could not read {ref_table}: {e}")
            return
        dialog = InsertEditDialog(ref_table, parent_columns,
                                  identity_cols=identity_columns(parent_columns),
                                  parent=self, fk_map=parent_fks)
        if not dialog.exec_():
            return
        try:
            col_names, values = statement_values(parent_columns, dialog.get_values())
            insert_row(ref_table, col_names, values)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Could not create the {ref_table} row: {e}")
            return

        new_value = values[col_names.index(ref_column)] if ref_column in col_names else None
        self._fill_combo(combo, ref_table, ref_column, new_value)
        QMessageBox.information(self, "Created", f"New {ref_table} row created")

    def get_values(self):
        """One text per column, in the order the dialog laid them out."""
        values = []
        for widget in self.inputs:
            if isinstance(widget, QComboBox):
                data = widget.currentData()
                values.append("" if data is None else str(data))
            else:
                values.append(widget.text().strip())
        return values


class ReplaceComponentDialog(QDialog):
    """Ask for the part that goes into the slot; the slot itself is shown, not edited."""

    def __init__(self, details, parent=None):
        super().__init__(parent)
        self.details = details
        self.setWindowTitle("Replace Component")
        self.serial_edit = QLineEdit()
        self.serial_edit.setPlaceholderText("serial of the replacement")
        self.operator_edit = QLineEdit(default_operator())

        layout = QVBoxLayout()
        form = QFormLayout()
        form.addRow("Unit:", QLabel(str(details['unit'])))
        form.addRow("Current component:", QLabel(str(details['component'])))
        form.addRow("Model:", QLabel(f"{details['model']} ({details['kind']})"))
        form.addRow("New serial:", self.serial_edit)
        form.addRow("Operator:", self.operator_edit)
        layout.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setLayout(layout)

    def values(self):
        """The two things the operator writes: the new serial and who did it."""
        return self.serial_edit.text().strip(), self.operator_edit.text().strip()


class DataTab(QWidget):
    # Define log signal: category, event, details
    log_signal = pyqtSignal(str, str, str)

    def __init__(self, table_name, parent=None):
        super().__init__(parent)
        self.table_name = table_name
        self.col_names = []
        self.columns = []
        self.kinds = {}
        self.pk_cols = []
        self.identity_cols = []
        self.fk_map = {}
        self._meta_loaded = False    # columns/keys read once; Refresh re-reads them
        self.rows = []
        self.row_offset = 0          # first row of the page on screen
        self.total_rows = 0          # rows in the table, not just on this page
        self.init_ui()
        self.refresh()
        self.log_signal.emit("Table", "Loaded", f"Table '{table_name}' loaded")

    def init_ui(self):
        layout = QVBoxLayout()

        btn_layout = QHBoxLayout()
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.on_refresh_clicked)
        self.insert_btn = QPushButton("Insert Row")
        self.insert_btn.clicked.connect(self.insert_row)
        self.edit_btn = QPushButton("Edit Row")
        self.edit_btn.clicked.connect(self.edit_row)
        self.delete_btn = QPushButton("Delete Row")
        self.delete_btn.clicked.connect(self.delete_row)
        self.replace_btn = QPushButton("Replace Component")
        self.replace_btn.clicked.connect(self.replace_component)
        self.replace_btn.setVisible(self.table_name == COMPOSITION_TABLE)
        self.prev_btn = QPushButton("Previous")
        self.prev_btn.clicked.connect(self.previous_page)
        self.next_btn = QPushButton("Next")
        self.next_btn.clicked.connect(self.next_page)
        self.page_label = QLabel('')
        btn_layout.addWidget(self.refresh_btn)
        btn_layout.addWidget(self.insert_btn)
        btn_layout.addWidget(self.edit_btn)
        btn_layout.addWidget(self.delete_btn)
        btn_layout.addWidget(self.replace_btn)
        btn_layout.addWidget(self.prev_btn)
        btn_layout.addWidget(self.next_btn)
        btn_layout.addStretch()
        btn_layout.addWidget(self.page_label)
        layout.addLayout(btn_layout)

        self.table = QTableWidget()
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        layout.addWidget(self.table)

        self.setLayout(layout)

    def refresh(self, quiet=False):
        """Reload the rows of the current page.

        quiet is how the window reloads the page as it is opened: that reload is the
        window's doing rather than the operator's, so it is not written to the Log page
        and it leaves the page on screen where it was (as long as it still exists). An
        operator's own refresh starts again from the first page.
        """
        if not quiet:
            self.row_offset = 0
        self._load_page(quiet)

    def on_refresh_clicked(self):
        """The Refresh button: re-read the table's shape as well as its rows.

        The shape is what a schema change made from outside (a new column, a new
        foreign key) would alter, so pressing Refresh is the way to pick that up.
        """
        self._meta_loaded = False
        self.refresh()

    def next_page(self):
        if self.row_offset + PAGE_SIZE < self.total_rows:
            self.row_offset += PAGE_SIZE
            self._load_page()

    def previous_page(self):
        if self.row_offset >= PAGE_SIZE:
            self.row_offset -= PAGE_SIZE
            self._load_page()

    def _load_page(self, quiet=False):
        """Load the page at row_offset, preserving user-adjusted column widths."""
        old_col_widths = []
        if self.table.columnCount() > 0:
            old_col_widths = [self.table.columnWidth(i) for i in range(self.table.columnCount())]

        try:
            # The table's shape does not change between page turns, so it is read once
            # and kept until the operator presses Refresh.
            if not self._meta_loaded:
                self.columns = get_column_info(self.table_name)
                self.kinds = {col['name']: col['kind'] for col in self.columns}
                self.identity_cols = [col['name'] for col in self.columns if col['identity']]
                self.pk_cols = get_primary_keys(self.table_name)
                self.fk_map = get_foreign_keys(self.table_name)
                self._meta_loaded = True
            self.total_rows = count_table_rows(self.table_name)
            # Rows may have been deleted since the last page: land on the last page
            # rather than on an empty grid.
            if not self.total_rows:
                self.row_offset = 0
            elif self.row_offset >= self.total_rows:
                self.row_offset = ((self.total_rows - 1) // PAGE_SIZE) * PAGE_SIZE
            self.col_names, self.rows = fetch_table_data(
                self.table_name, limit=PAGE_SIZE, offset=self.row_offset,
                order_by=self.pk_cols)
        except Exception as e:
            error_msg = f"Failed to load data from table '{self.table_name}': {e}"
            self.log_signal.emit("Error", "Refresh failed", error_msg)
            QMessageBox.critical(self, "Error", error_msg)
            return

        self.table.setUpdatesEnabled(False)
        try:
            self.table.setColumnCount(len(self.col_names))
            self.table.setHorizontalHeaderLabels(self.col_names)
            self.table.setRowCount(len(self.rows))
            for row_idx, row_data in enumerate(self.rows):
                for col_idx, val in enumerate(row_data):
                    item = QTableWidgetItem(format_cell(val, self.kinds.get(self.col_names[col_idx], 'scalar')))
                    self.table.setItem(row_idx, col_idx, item)
        finally:
            self.table.setUpdatesEnabled(True)

        if old_col_widths and len(old_col_widths) == len(self.col_names):
            for i, width in enumerate(old_col_widths):
                self.table.setColumnWidth(i, width)
        else:
            self.table.resizeColumnsToContents()

        self._update_page_controls(len(self.rows))
        if not quiet:
            self.log_signal.emit(
                "Info", "Refreshed",
                f"Table '{self.table_name}' refreshed, "
                f"{page_label(self.row_offset, len(self.rows), self.total_rows)}")

    def _update_page_controls(self, shown):
        """Say which rows are on screen and which way there is more to see."""
        self.page_label.setText(page_label(self.row_offset, shown, self.total_rows))
        self.prev_btn.setEnabled(self.row_offset > 0)
        self.next_btn.setEnabled(shown > 0 and self.row_offset + shown < self.total_rows)

    def row_key(self, row_index):
        """The (column, value) pairs that identify one loaded row.

        Every primary key column takes part, because a table can be keyed by more
        than one column. The values come from the fetched row rather than from the
        grid text, so the original types reach the database unchanged.
        """
        row = self.rows[row_index]
        return [(col, row[self.col_names.index(col)]) for col in self.pk_cols]

    def insert_row(self):
        if not self.col_names:
            return
        dialog = InsertEditDialog(self.table_name, self.columns,
                                  identity_cols=self.identity_cols, parent=self,
                                  fk_map=self.fk_map)
        if not dialog.exec_():
            return
        try:
            insert_cols, insert_vals = statement_values(self.columns, dialog.get_values())
            affected = insert_row(self.table_name, insert_cols, insert_vals)
        except Exception as e:
            error_msg = f"Insert failed: {e}"
            self.log_signal.emit("Error", "Insert failed", error_msg)
            QMessageBox.critical(self, "Error", error_msg)
            return
        self.log_signal.emit("Insert", "Success", f"Table '{self.table_name}', values: {insert_vals}")
        QMessageBox.information(self, "Success", f"{affected} row inserted")
        self.refresh()

    def edit_row(self):
        if not self.pk_cols:
            self.log_signal.emit("Warning", "Edit rejected", f"Table '{self.table_name}' has no primary key")
            QMessageBox.warning(self, "Warning", "This table has no primary key, cannot edit.")
            return
        selected = self.table.currentRow()
        if selected < 0:
            self.log_signal.emit("Warning", "Edit rejected", "No row selected")
            QMessageBox.warning(self, "Warning", "Please select a row first.")
            return

        key = self.row_key(selected)
        row_data = [self.table.item(selected, c).text() for c in range(len(self.col_names))]
        dialog = InsertEditDialog(self.table_name, self.columns, row_data, parent=self,
                                  fk_map=self.fk_map)
        if not dialog.exec_():
            return
        try:
            col_names, new_values = statement_values(self.columns, dialog.get_values())
            if not col_names:
                raise ValueError("no column was filled in")
            affected = update_row(self.table_name, key, col_names, new_values)
        except Exception as e:
            error_msg = f"Update failed: {e}"
            self.log_signal.emit("Error", "Update failed", error_msg)
            QMessageBox.critical(self, "Error", error_msg)
            return

        key_text = self.describe_key(key)
        if affected != 1:
            error_msg = f"Key {key_text} matched {affected} rows, expected 1, nothing was changed"
            self.log_signal.emit("Error", "Update rejected", error_msg)
            QMessageBox.critical(self, "Error", error_msg)
        else:
            self.log_signal.emit("Update", "Success", f"Table '{self.table_name}', key {key_text}, new values: {new_values}")
            QMessageBox.information(self, "Success", "Row updated")
        self.refresh()

    def delete_row(self):
        if not self.pk_cols:
            self.log_signal.emit("Warning", "Delete rejected", f"Table '{self.table_name}' has no primary key")
            QMessageBox.warning(self, "Warning", "This table has no primary key, cannot delete.")
            return
        selected = self.table.currentRow()
        if selected < 0:
            self.log_signal.emit("Warning", "Delete rejected", "No row selected")
            QMessageBox.warning(self, "Warning", "Please select a row first.")
            return

        key = self.row_key(selected)
        key_text = self.describe_key(key)
        reply = QMessageBox.question(self, "Confirm Deletion",
                                     f"Are you sure you want to delete the row with {key_text}?",
                                     QMessageBox.Yes | QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        try:
            affected = delete_row(self.table_name, key)
        except Exception as e:
            error_msg = f"Delete failed: {e}"
            self.log_signal.emit("Error", "Delete failed", error_msg)
            QMessageBox.critical(self, "Error", error_msg)
            return

        if affected != 1:
            error_msg = f"Key {key_text} matched {affected} rows, expected 1, nothing was deleted"
            self.log_signal.emit("Error", "Delete rejected", error_msg)
            QMessageBox.critical(self, "Error", error_msg)
        else:
            self.log_signal.emit("Delete", "Success", f"Table '{self.table_name}', key {key_text}")
            QMessageBox.information(self, "Success", "Row deleted")
        self.refresh()

    def replace_component(self):
        """Swap one fitted component for another of the same model, history kept.

        Both writes are one transaction in database.replace_component: the old row is
        stamped removed_at/removed_by and the new one inserted. Doing it here rather
        than in the generic editor is what keeps a half-done swap out of the database.
        """
        if self.table_name != COMPOSITION_TABLE:
            return
        selected = self.table.currentRow()
        if selected < 0:
            self.log_signal.emit("Warning", "Replace rejected", "No row selected")
            QMessageBox.warning(self, "Warning", "Please select a fitted component first.")
            return

        composition_id = self.rows[selected][self.col_names.index('id')]
        try:
            details = composition_details(composition_id)
        except Exception as e:
            error_msg = f"Replace failed: {e}"
            self.log_signal.emit("Error", "Replace failed", error_msg)
            QMessageBox.critical(self, "Error", error_msg)
            return
        if details is None:
            self.log_signal.emit("Warning", "Replace rejected",
                                 f"composition id={composition_id} is gone")
            QMessageBox.warning(self, "Warning", "That row is gone - refresh the table.")
            return
        if details['removed_at'] is not None:
            self.log_signal.emit("Warning", "Replace rejected",
                                 f"composition id={composition_id} already removed")
            QMessageBox.warning(
                self, "Warning",
                f"{details['component']} was already removed from {details['unit']}.")
            return

        dialog = ReplaceComponentDialog(details, parent=self)
        if not dialog.exec_():
            return
        new_serial, operator = dialog.values()
        try:
            outcome = replace_component(composition_id, new_serial, operator)
        except Exception as e:
            error_msg = f"Replace failed: {e}"
            self.log_signal.emit("Error", "Replace failed", error_msg)
            QMessageBox.critical(self, "Error", error_msg)
            return

        self.log_signal.emit(
            "Replace", "Success",
            f"composition id={composition_id}, unit {outcome['unit']}: "
            f"{outcome['removed']} -> {outcome['installed']}, operator {operator}")
        QMessageBox.information(
            self, "Success",
            f"{outcome['removed']} was taken out of {outcome['unit']};\n"
            f"{outcome['installed']} is fitted in its place.")
        self.refresh()

    @staticmethod
    def describe_key(key):
        """Readable form of a row key, used in messages and the log."""
        return ', '.join(f'{col}={value}' for col, value in key)
