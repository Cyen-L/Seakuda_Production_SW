# tab_data.py
"""Generic table editor: the one page that shows any table of the database.

DataTab pages through a table (PAGE_SIZE rows at a time), filters the page, exports it
to CSV and offers Insert / Edit / Delete rows through InsertEditDialog, which picks a
control per column type and a dropdown for each foreign key. The right-click menu adds
the item-specific actions (Change Work Order, Delete Linked Unit, Trace this serial)
and the composition table gets Replace Component. TablesTab hosts these pages.
"""
import csv
import os
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableWidget,
                             QTableWidgetItem, QPushButton, QHeaderView,
                             QMessageBox, QDialog, QFormLayout, QLineEdit,
                             QComboBox, QDialogButtonBox, QLabel, QDateEdit,
                             QDateTimeEdit, QFileDialog, QPlainTextEdit, QMenu,
                             QApplication, QShortcut)
from PyQt5.QtCore import QDate, QDateTime, QTime, Qt, pyqtSignal
from PyQt5.QtGui import QKeySequence
from database import (fetch_table_data, count_table_rows, get_column_info,
                      get_primary_keys, get_foreign_keys, fetch_fk_options,
                      insert_row, update_row, delete_row, replace_component,
                      composition_details, search_table_page, fetch_item)
from change_work_order import open_change_work_order_dialog
from delete_linked_unit import open_delete_linked_unit_dialog
from paths import APP_DIR
from prefs import last_dir, remember_dir

# One page of rows per table tab. Loading a whole table into a QTableWidget stalls
# the window once it is a few thousand rows wide, and nobody reads that far down
# anyway - paging is enough.
PAGE_SIZE = 1000

# The one table that gets the swap action: a composition row is one fitted component,
# and replacing it is a pair of writes the generic editor would leave half done.
COMPOSITION_TABLE = 'composition'

# information_schema data_type names that get a control of their own in the row form.
BOOLEAN_TYPES = {'boolean'}
DATE_TYPES = {'date'}
TIMESTAMP_TYPES = {'timestamp without time zone', 'timestamp with time zone'}
NUMERIC_TYPES = {'smallint', 'integer', 'bigint', 'numeric', 'real', 'double precision'}

# How much of a row is written into the log line that records an update or delete.
LOG_VALUES_LIMIT = 1500


def default_operator():
    """A starting value for the operator box: the Windows account, correctable."""
    return os.environ.get('USERNAME') or 'DB MANAGER'


def row_matches(texts, needle):
    """Whether a row is kept by the filter: any cell contains the text, ignoring case."""
    if not needle:
        return True
    low = needle.lower()
    return any(low in str(text).lower() for text in texts)


def filter_label(matched, shown, offset, total):
    """Say how many rows on this page matched the filter, and where the page stands."""
    if not shown:
        return 'No rows'
    return f'Matched {matched} of {shown} on this page, {page_label(offset, shown, total)}'


def values_text(col_names, values, limit=LOG_VALUES_LIMIT):
    """`col=value, col=value` for one row, on one line and cut to what fits a log row."""
    text = ', '.join(f'{name}={value}' for name, value in zip(col_names, values))
    text = ' '.join(text.split())
    return text if len(text) <= limit else text[:limit] + '...'


def write_csv(path, headers, rows):
    """Write a CSV Excel opens cleanly (UTF-8 with BOM, like the FT export)."""
    with Path(path).open('w', newline='', encoding='utf-8-sig') as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)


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
            if col.get('data_type') in NUMERIC_TYPES:
                try:
                    Decimal(text)
                except InvalidOperation:
                    raise ValueError(f"column '{name}' needs a number, got '{text}'")
            values.append(text)
        col_names.append(name)
    return col_names, values


def identity_columns(columns):
    """Names of the columns the database fills itself (GENERATED ... AS IDENTITY)."""
    return [col['name'] for col in columns if col['identity']]


class InsertEditDialog(QDialog):
    """Dialog for inserting or editing a row.

    A foreign-key column is a dropdown of the parent rows instead of a free text
    box, so an ordinary user cannot type an id that does not exist. The "+ New"
    button beside it creates a missing parent row without leaving the form.
    """

    def __init__(self, table_name, columns, row_data=None, identity_cols=(),
                 parent=None, fk_map=None, defaults=None):
        """Set up the form for one table row.

        columns: get_column_info() entries, in table order. row_data: the current
        values to prefill ("Edit Row"), or None for a new row ("Insert Row").
        identity_cols: columns left to the database; fk_map: {column: (ref table,
        ref column)} shown as dropdowns; defaults: values a new row starts with.
        """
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
        """Lay out one labelled control per column, in table order.

        self.inputs keeps the widgets in the same order as self.columns so
        get_values() can line the texts up with the columns again.
        """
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

            typed = self._typed_widget(col, name, current)
            if typed is not None:
                form.addRow(name + ":", typed)
                self.inputs.append(typed)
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

    def _typed_widget(self, col, name, current):
        """A control that fits the column's type, or None to fall back to a text box.

        A boolean is a three-way choice so a NULL stays expressible; a date and a
        timestamp get a calendar (the empty value is the control's minimum, shown as a
        blank). A stored value the control cannot hold falls back to a text box rather
        than risk rewriting it on save. A timestamp left as it was is sent back as the
        original text, so its fractional seconds and zone offset survive the round trip.
        """
        if col['kind'] != 'scalar' or name in self.identity_cols:
            return None
        data_type = col.get('data_type', '')
        text = '' if current is None else str(current)

        if data_type in BOOLEAN_TYPES:
            combo = QComboBox()
            combo.addItem('(leave empty)', '')
            combo.addItem('True', 'true')
            combo.addItem('False', 'false')
            wanted = text.strip().lower()
            if wanted in ('true', 't', '1', 'yes'):
                combo.setCurrentIndex(1)
            elif wanted in ('false', 'f', '0', 'no'):
                combo.setCurrentIndex(2)
            return combo

        if data_type in DATE_TYPES:
            if text.strip():
                try:
                    value = date.fromisoformat(text.strip())
                except ValueError:
                    return None
            else:
                value = None
            edit = QDateEdit()
            edit.setCalendarPopup(True)
            edit.setDisplayFormat('yyyy-MM-dd')
            edit.setMinimumDate(QDate(1900, 1, 1))
            edit.setSpecialValueText(' ')
            edit.setDate(edit.minimumDate() if value is None
                         else QDate(value.year, value.month, value.day))
            return edit

        if data_type in TIMESTAMP_TYPES:
            if text.strip():
                try:
                    parsed = datetime.fromisoformat(text.strip())
                except ValueError:
                    return None
            else:
                parsed = None
            edit = QDateTimeEdit()
            edit.setCalendarPopup(True)
            edit.setDisplayFormat('yyyy-MM-dd HH:mm:ss')
            edit.setMinimumDateTime(QDateTime(QDate(1900, 1, 1), QTime(0, 0)))
            edit.setSpecialValueText(' ')
            edit._original_text = '' if parsed is None else text.strip()
            edit._original_stamp = (parsed.strftime('%Y-%m-%d %H:%M:%S')
                                    if parsed is not None else '')
            if parsed is None:
                edit.setDateTime(edit.minimumDateTime())
            else:
                edit.setDateTime(QDateTime.fromString(
                    edit._original_stamp, 'yyyy-MM-dd HH:mm:ss'))
            return edit

        return None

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
        """Fill a foreign-key dropdown and select `current`, keeping an unknown id.

        A value that is no longer in the parent table (or is beyond the 1000-row cap)
        is added as '<id>  (not found)' so an edit does not silently drop it.
        """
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
            elif isinstance(widget, QDateEdit):
                if widget.date() == widget.minimumDate():
                    values.append("")
                else:
                    values.append(widget.date().toString('yyyy-MM-dd'))
            elif isinstance(widget, QDateTimeEdit):
                if widget.dateTime() == widget.minimumDateTime():
                    values.append("")
                else:
                    stamp = widget.dateTime().toString('yyyy-MM-dd HH:mm:ss')
                    if stamp == getattr(widget, '_original_stamp', None):
                        values.append(getattr(widget, '_original_text', stamp))
                    else:
                        values.append(stamp)
            else:
                values.append(widget.text().strip())
        return values


class ReplaceComponentDialog(QDialog):
    """Ask for the part that goes into the slot; the slot itself is shown, not edited."""

    def __init__(self, details, parent=None):
        """details: the row from database.composition_details (unit, component, model)."""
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
    """One table as a paged grid with edit controls and a filter box."""

    # Define log signal: category, event, details
    log_signal = pyqtSignal(str, str, str)
    trace_requested = pyqtSignal(str)   # a serial the Trace page should be opened for

    def __init__(self, table_name, parent=None):
        """Build the page for `table_name` and load its first page.

        The table's columns, primary key and foreign keys are read on the first
        page load and cached (self._meta_loaded) until Refresh is pressed.
        """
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
        """Lay out the button bar, the grid, the row-details pane and the shortcuts."""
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
        self.export_btn = QPushButton("Export CSV...")
        self.export_btn.clicked.connect(self.export_csv)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter this page")
        self.filter_edit.setMaximumWidth(140)
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.search_all_btn = QPushButton("Search all")
        self.search_all_btn.setToolTip("Find the filter text anywhere in the table and open its page")
        self.search_all_btn.clicked.connect(self.search_all)
        self.page_label = QLabel('')
        btn_layout.addWidget(self.refresh_btn)
        btn_layout.addWidget(self.insert_btn)
        btn_layout.addWidget(self.edit_btn)
        btn_layout.addWidget(self.delete_btn)
        btn_layout.addWidget(self.replace_btn)
        btn_layout.addWidget(self.export_btn)
        btn_layout.addWidget(QLabel("Filter:"))
        btn_layout.addWidget(self.filter_edit)
        btn_layout.addWidget(self.search_all_btn)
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
        self.table.cellDoubleClicked.connect(self._edit_from_double_click)
        self.table.currentCellChanged.connect(self._show_row_details)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_table_menu)
        layout.addWidget(self.table)

        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(110)
        self.details.setPlaceholderText("Select a row to see its full values.")
        layout.addWidget(self.details)

        QShortcut(QKeySequence('F5'), self, activated=self.on_refresh_clicked)
        QShortcut(QKeySequence('Ctrl+F'), self, activated=self._focus_filter)
        QShortcut(QKeySequence('Ctrl+E'), self, activated=self.export_csv)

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
        """Step to the next PAGE_SIZE slice of rows, when there is one."""
        if self.row_offset + PAGE_SIZE < self.total_rows:
            self.row_offset += PAGE_SIZE
            self._load_page()

    def previous_page(self):
        """Step back to the previous PAGE_SIZE slice of rows, when not on the first."""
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

        self._apply_filter()
        self._show_row_details()
        if not quiet:
            self.log_signal.emit(
                "Info", "Refreshed",
                f"Table '{self.table_name}' refreshed, "
                f"{page_label(self.row_offset, len(self.rows), self.total_rows)}")

    def _apply_filter(self, *_args):
        """Hide the rows on this page whose cells do not contain the filter text."""
        needle = self.filter_edit.text().strip()
        for row_index in range(self.table.rowCount()):
            texts = [self.table.item(row_index, c).text() if self.table.item(row_index, c) else ''
                     for c in range(self.table.columnCount())]
            self.table.setRowHidden(row_index, not row_matches(texts, needle))
        self._update_page_controls(len(self.rows))

    def _update_page_controls(self, shown):
        """Say which rows are on screen and which way there is more to see."""
        needle = self.filter_edit.text().strip()
        if needle and shown:
            matched = sum(1 for row_index in range(self.table.rowCount())
                          if not self.table.isRowHidden(row_index))
            self.page_label.setText(
                filter_label(matched, shown, self.row_offset, self.total_rows))
        else:
            self.page_label.setText(page_label(self.row_offset, shown, self.total_rows))
        self.prev_btn.setEnabled(self.row_offset > 0)
        self.next_btn.setEnabled(shown > 0 and self.row_offset + shown < self.total_rows)

    def export_csv(self):
        """Write the rows on screen - after any filter - to a CSV file."""
        if not self.col_names:
            return
        rows = []
        for row_index in range(self.table.rowCount()):
            if self.table.isRowHidden(row_index):
                continue
            rows.append([self.table.item(row_index, c).text()
                         if self.table.item(row_index, c) else ''
                         for c in range(self.table.columnCount())])
        base = last_dir('export_csv') or str(APP_DIR)
        default = str(Path(base) / f"{self.table_name}_{datetime.now():%Y%m%d_%H%M%S}.csv")
        path, _selected = QFileDialog.getSaveFileName(
            self, "Export table page", default, "CSV files (*.csv)")
        if not path:
            return
        try:
            write_csv(path, list(self.col_names), rows)
        except OSError as e:
            self.log_signal.emit("Error", "Export failed", str(e))
            QMessageBox.critical(self, "Error", f"Export failed: {e}")
            return
        remember_dir('export_csv', str(Path(path).parent))
        self.log_signal.emit(
            "Export", "Success",
            f"Table '{self.table_name}', {len(rows)} row(s) -> {path}")
        QMessageBox.information(
            self, "Export", f"Exported {len(rows)} row(s) to:\n{path}")

    def search_all(self):
        """Find the filter text anywhere in the table and open the page holding it."""
        needle = self.filter_edit.text().strip()
        if not needle:
            self._focus_filter()
            return
        if not self.pk_cols:
            QMessageBox.information(
                self, "Search", "This table has no primary key to locate a row by.")
            return
        try:
            found = search_table_page(self.table_name, self.columns, self.pk_cols, needle)
        except Exception as e:
            self.log_signal.emit("Error", "Search failed", str(e))
            QMessageBox.critical(self, "Error", f"Search failed: {e}")
            return
        if found is None:
            self.log_signal.emit("Info", "Search all",
                                 f"Table '{self.table_name}', nothing matches '{needle}'")
            QMessageBox.information(self, "Search",
                                    f'Nothing in this table matches "{needle}".')
            return

        page = ((found['row_number'] - 1) // PAGE_SIZE) * PAGE_SIZE
        if page != self.row_offset:
            self.row_offset = page
            self._load_page(quiet=True)
        index = None
        for row_index in range(len(self.rows)):
            row = self.rows[row_index]
            values = {col: row[self.col_names.index(col)] for col in self.pk_cols
                      if col in self.col_names}
            if values == found['key']:
                index = row_index
                break
        if index is None:
            return
        self.table.setRowHidden(index, False)
        self.table.setCurrentCell(index, 0)
        item = self.table.item(index, 0)
        if item is not None:
            self.table.scrollToItem(item, QTableWidget.PositionAtCenter)
        self.log_signal.emit(
            "Info", "Search all",
            f"Table '{self.table_name}', row {found['row_number']} matches '{needle}'")

    def _focus_filter(self):
        """Ctrl+F: put the cursor in the filter box with its text selected."""
        self.filter_edit.setFocus()
        self.filter_edit.selectAll()

    def _edit_from_double_click(self, row, _column):
        """A double-click on a row is the Edit Row button for that row."""
        self.table.setCurrentCell(row, 0)
        self.edit_row()

    def _show_row_details(self, *_args):
        """Show every value of the selected row in full, below the grid."""
        row_index = self.table.currentRow()
        if row_index < 0 or row_index >= self.table.rowCount():
            self.details.setPlainText('')
            return
        lines = []
        for column in range(self.table.columnCount()):
            header = self.table.horizontalHeaderItem(column)
            name = header.text() if header is not None else str(column)
            item = self.table.item(row_index, column)
            lines.append(f"{name}: {item.text() if item is not None else ''}")
        self.details.setPlainText('\n'.join(lines))

    def _show_table_menu(self, pos):
        """Right-click menu on a row: copy, open Trace, and the actions of item/composition."""
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        row_index = index.row()
        menu = QMenu(self)
        copy_cell = menu.addAction("Copy cell")
        copy_row = menu.addAction("Copy row")
        trace_action = menu.addAction("Trace this serial")
        change_wo_action = (menu.addAction("Change Work Order...")
                            if self.table_name == 'item' else None)
        delete_unit_action = (menu.addAction("Delete Linked Unit...")
                              if self.table_name == 'item' else None)
        chosen = menu.exec_(self.table.viewport().mapToGlobal(pos))
        if chosen is copy_cell:
            item = self.table.item(row_index, index.column())
            QApplication.clipboard().setText(item.text() if item is not None else '')
        elif chosen is copy_row:
            cells = [self.table.item(row_index, column).text()
                     if self.table.item(row_index, column) is not None else ''
                     for column in range(self.table.columnCount())]
            QApplication.clipboard().setText('\t'.join(cells))
        elif chosen is trace_action:
            self._trace_serial_in_row(row_index)
        elif change_wo_action is not None and chosen is change_wo_action:
            self._change_work_order_for_row(row_index)
        elif delete_unit_action is not None and chosen is delete_unit_action:
            self._delete_linked_unit_for_row(row_index)

    def _change_work_order_for_row(self, row_index):
        """Open Change Work Order for this item row (right-click in the item table)."""
        if 'id' not in self.col_names:
            QMessageBox.warning(self, "Change Work Order", "This table has no id column.")
            return
        item_id = self.rows[row_index][self.col_names.index('id')]
        summary = open_change_work_order_dialog(self, item_id, self.log_signal)
        if summary:
            self.refresh()

    def _delete_linked_unit_for_row(self, row_index):
        """Open Delete Linked Unit for this item row (right-click in the item table)."""
        if 'id' not in self.col_names:
            QMessageBox.warning(self, "Delete Linked Unit", "This table has no id column.")
            return
        item_id = self.rows[row_index][self.col_names.index('id')]
        summary = open_delete_linked_unit_dialog(self, item_id, self.log_signal)
        if summary:
            self.refresh()

    def _trace_serial_in_row(self, row_index):
        """Open Trace for the first serial-like value in this row that is an item."""
        row = self.rows[row_index] if row_index < len(self.rows) else None
        if row is None:
            return
        candidates = []
        for col_index, name in enumerate(self.col_names):
            if 'serial' not in name.lower() or col_index >= len(row):
                continue
            value = row[col_index]
            if value not in (None, '') and str(value) not in candidates:
                candidates.append(str(value))
        for serial in candidates:
            try:
                if fetch_item(serial) is not None:
                    self.trace_requested.emit(serial)
                    return
            except Exception as e:
                self.log_signal.emit("Error", "Trace lookup failed", str(e))
                return
        QMessageBox.information(self, "Trace",
                                "No item serial in this row was found in the database.")

    def row_key(self, row_index):
        """The (column, value) pairs that identify one loaded row.

        Every primary key column takes part, because a table can be keyed by more
        than one column. The values come from the fetched row rather than from the
        grid text, so the original types reach the database unchanged.
        """
        row = self.rows[row_index]
        return [(col, row[self.col_names.index(col)]) for col in self.pk_cols]

    def insert_row(self):
        """Open the insert form and write the new row, then reload the page."""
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
        """Edit the selected row: identify it by its full primary key, update, log and reload.

        The key comes from the fetched row (self.rows), not the grid text, and the
        update is refused unless it matches exactly one row.
        """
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
        old_text = values_text(self.col_names, row_data)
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
            self.log_signal.emit(
                "Update", "Success",
                f"Table '{self.table_name}', key {key_text}, "
                f"old values: {old_text}, "
                f"new values: {values_text(col_names, new_values)}")
            QMessageBox.information(self, "Success", "Row updated")
        self.refresh()

    def delete_row(self):
        """Delete the selected row after a yes/no confirm; refused unless the key is unique."""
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
        deleted_text = values_text(
            self.col_names,
            [self.table.item(selected, c).text() if self.table.item(selected, c) else ''
             for c in range(len(self.col_names))])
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
            self.log_signal.emit(
                "Delete", "Success",
                f"Table '{self.table_name}', key {key_text}, "
                f"deleted values: {deleted_text}")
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
