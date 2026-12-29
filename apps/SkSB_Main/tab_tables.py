# tab_tables.py
"""Tables page: a dropdown of every user table that hosts one DataTab for the chosen one.

The tables are listed in two groups (definition tables first, then station records) and
only the chosen table is read; the last table is remembered between runs.
"""
from PyQt5.QtCore import QSettings, Qt, pyqtSignal
from PyQt5.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QMessageBox,
                             QVBoxLayout, QWidget)

from database import get_user_tables
from prefs import SETTINGS_APP, SETTINGS_ORG
from tab_data import DataTab

LAST_TABLE_KEY = 'tables/last_table'

PLACEHOLDER = 'Select a table...'


def table_title(table):
    """The label a table is shown under, e.g. ft_result -> FT Result."""
    return ' '.join(part.upper() if len(part) == 2 else part.capitalize()
                    for part in table.replace('_', ' ').split())


def is_record_table(table):
    """A station's readings: one row per unit per run or per measurement."""
    return table.endswith('_result') or table.endswith('_detail')


def table_groups(tables):
    """Split the tables into definition tables and station record tables.

    The record tables are the bulk of the list and are mostly read; putting the small
    tables that describe what is being built first keeps the list navigable.
    """
    definitions = [table for table in tables if not is_record_table(table)]
    records = [table for table in tables if is_record_table(table)]
    groups = []
    if definitions:
        groups.append(('Definition tables', definitions))
    if records:
        groups.append(('Station records', records))
    return groups


class TablesTab(QWidget):
    """Raw table browser: pick a table, then view or edit its rows.

    One table is on screen at a time. The DataTab is built when the table is chosen, so
    the window no longer reads every table at startup.
    """

    log_signal = pyqtSignal(str, str, str)
    trace_requested = pyqtSignal(str)   # a serial whose Trace page should open

    def __init__(self, parent=None, settings=None):
        """Build the dropdown and open the remembered table, if any.

        settings can be passed in so a test can use its own QSettings store.
        """
        super().__init__(parent)
        self.settings = settings if settings is not None else QSettings(SETTINGS_ORG, SETTINGS_APP)
        self.data_tab = None
        self.selected_table = None
        self.init_ui()
        self.load_tables()

    def init_ui(self):
        """Lay out the table dropdown, the placeholder label and the content area."""
        layout = QVBoxLayout()

        row = QHBoxLayout()
        row.addWidget(QLabel('Table:'))
        self.combo = QComboBox()
        self.combo.currentIndexChanged.connect(self._on_table_chosen)
        row.addWidget(self.combo, 1)
        layout.addLayout(row)

        self.placeholder = QLabel('Select a table to view or edit.')
        self.placeholder.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.placeholder, 1)

        self.content = QVBoxLayout()
        layout.addLayout(self.content)

        self.setLayout(layout)

    def load_tables(self):
        """Fill the dropdown with the database's user tables and restore the last choice.

        Group headers are disabled combo entries, so they cannot be picked. When the
        remembered table is no longer there, or none was remembered, the placeholder
        stays selected and nothing is read.
        """
        try:
            tables = get_user_tables()
        except Exception as e:
            QMessageBox.critical(self, 'Error', f'Failed to get table list: {e}')
            self.log_signal.emit('Error', 'Load tables failed', str(e))
            return

        if not tables:
            self.placeholder.setText('No user tables found')
            self.log_signal.emit('Warning', 'No tables found', '')
            return

        last_table = self.settings.value(LAST_TABLE_KEY, '')
        self.combo.blockSignals(True)
        self.combo.addItem(PLACEHOLDER, None)
        chosen = 0
        for header, members in table_groups(tables):
            self._add_header(header)
            for table in members:
                self.combo.addItem(table_title(table), table)
                if table == last_table:
                    chosen = self.combo.count() - 1
        self.combo.blockSignals(False)
        # Selecting the remembered table opens it; with nothing remembered the
        # placeholder stands and no table is read.
        self.combo.setCurrentIndex(chosen)

    def _add_header(self, text):
        """A group title in the list: shown, but not something to choose."""
        self.combo.addItem(text, None)
        item = self.combo.model().item(self.combo.count() - 1)
        item.setEnabled(False)

    def _on_table_chosen(self, index):
        """Open the chosen table; header entries (no data) are ignored."""
        table = self.combo.itemData(index)
        if not table or table == self.selected_table:
            return
        self.show_table(table)

    def show_table(self, table):
        """Replace the content area with a fresh DataTab for `table` and remember it."""
        self.selected_table = table
        self.settings.setValue(LAST_TABLE_KEY, table)

        if self.data_tab is not None:
            self.content.removeWidget(self.data_tab)
            self.data_tab.deleteLater()

        self.data_tab = DataTab(table, self)
        self.data_tab.log_signal.connect(self.log_signal.emit)
        self.data_tab.trace_requested.connect(self.trace_requested.emit)
        self.content.addWidget(self.data_tab)
        self.placeholder.setVisible(False)
        self.log_signal.emit('Table', 'Loaded', f"Table '{table}' loaded")

    def refresh(self):
        """Reload the table on screen; called when this page is opened."""
        if self.data_tab is not None:
            self.data_tab.refresh(quiet=True)
