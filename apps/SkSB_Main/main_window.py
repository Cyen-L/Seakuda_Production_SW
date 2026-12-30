# main_window.py
"""Main window of the Production DB Manager: the tab bar and the shared status bar.

Owns the tabs (Create, Trace, Work Order, Tables, Tools, Log), wires their log signals
into the Log tab and the status bar, and remembers the window geometry and last tab
between runs.
"""
from datetime import datetime

from PyQt5.QtCore import QSettings
from PyQt5.QtWidgets import QLabel, QMainWindow, QTabWidget
import paths
from shared import app_version
from config import load_config
from database import close_connection
from prefs import SETTINGS_APP, SETTINGS_ORG
from tab_data import DataTab
from tab_log import LogTab
from tab_tables import TablesTab
from tab_tools import ToolsTab
from tab_trace import TraceTab
from tab_work_order import WorkOrderTab
from wizards import WizardsTab

GEOMETRY_KEY = 'window/geometry'
LAST_TAB_KEY = 'window/last_tab'

class MainWindow(QMainWindow):
    """The application window; one tab per page, all sharing the Log tab."""

    def __init__(self):
        """Build the tab bar in its fixed order, wire the signals and restore the window."""
        super().__init__()
        self.setWindowTitle(app_version.window_title("Production DB Manager", paths.APP_DIR))
        self.setGeometry(100, 100, 1000, 700)

        self.tab_widget = QTabWidget()
        self.setCentralWidget(self.tab_widget)
        self._setup_status_bar()

        # Create Log tab (add first, place at the end)
        self.log_tab = LogTab()
        self.tab_widget.addTab(self.log_tab, "Log")

        # Guided forms for ordinary users come first; the raw tables follow.
        self.wizards_tab = WizardsTab()
        self._connect_page(self.wizards_tab)
        self.tab_widget.insertTab(0, self.wizards_tab, "Create")

        # The whole database as one expandable tree, next to the Create tab.
        self.trace_tab = TraceTab()
        self._connect_page(self.trace_tab)
        self.tab_widget.insertTab(1, self.trace_tab, "Trace")

        # One work order's serials side by side, one column per station.
        self.work_order_tab = WorkOrderTab()
        self._connect_page(self.work_order_tab)
        self.tab_widget.insertTab(2, self.work_order_tab, "Work Order")

        # The raw tables live behind one page and a dropdown: one table per tab made the
        # tab bar three rows wide and read every table at startup.
        self.tables_tab = TablesTab()
        self._connect_page(self.tables_tab)
        self.tables_tab.trace_requested.connect(self._open_trace)
        self.tab_widget.insertTab(3, self.tables_tab, "Tables")

        # Importing and exporting work on files rather than on one row, so they sit on
        # a page of their own instead of under the guided forms.
        self.tools_tab = ToolsTab()
        self._connect_page(self.tools_tab)
        self.tab_widget.insertTab(4, self.tools_tab, "Tools")

        # Every page shows what the database held when it was last read. A tab therefore
        # reloads as it is opened, so a record written by another station - or by the
        # operator on a different page - is on screen without hunting for Refresh.
        self.tab_widget.currentChanged.connect(self._on_tab_changed)
        self.settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
        self._restore_window()

        # Log application start
        self.log_tab.add_entry("Application", "Started", "Production DB Manager")

    def _setup_status_bar(self):
        """Say which database this window is on, and the last thing that happened."""
        try:
            cfg = load_config()
            target = (f"{cfg.get('dbname', '')} @ {cfg.get('host', '')}"
                      f" as {cfg.get('user', '')}")
        except Exception as e:
            target = f"settings unreadable ({e})"
        self.status_label = QLabel(f"Database: {target}")
        self.message_label = QLabel('Ready')
        self.statusBar().addWidget(self.status_label)
        self.statusBar().addWidget(self.message_label, 1)

    def _connect_page(self, page):
        """Every page writes to the Log tab and updates the status bar message."""
        page.log_signal.connect(self.log_tab.add_entry)
        page.log_signal.connect(self._on_log)

    def _on_log(self, category, event, details=''):
        """Show the latest log entry in the status bar, in red when it is an Error."""
        stamp = datetime.now().strftime('%H:%M:%S')
        if category == 'Error':
            self.message_label.setStyleSheet('color: #b00020;')
            self.message_label.setText(f'{stamp} Error: {event}')
        else:
            self.message_label.setStyleSheet('')
            self.message_label.setText(f'{stamp} {category}: {event}')

    def _open_trace(self, serial):
        """Jump to the Trace page and search for a serial picked in a table row."""
        for index in range(self.tab_widget.count()):
            if self.tab_widget.widget(index) is self.trace_tab:
                self.tab_widget.setCurrentIndex(index)
                break
        self.trace_tab.search_edit.setText(serial)
        self.trace_tab.search()

    def _restore_window(self):
        """Put the window back where it was left, on the page that was open.

        Restoring the page goes through currentChanged, so a page that loads when it is
        opened (Trace, Work Order, Tables) is read straight away in that case.
        """
        geometry = self.settings.value(GEOMETRY_KEY)
        if geometry is not None:
            self.restoreGeometry(geometry)
        last_tab = self.settings.value(LAST_TAB_KEY, '')
        for index in range(self.tab_widget.count()):
            if self.tab_widget.tabText(index) == last_tab:
                self.tab_widget.setCurrentIndex(index)
                break

    def closeEvent(self, event):
        """Log event when closing the window."""
        self.settings.setValue(GEOMETRY_KEY, self.saveGeometry())
        self.settings.setValue(
            LAST_TAB_KEY, self.tab_widget.tabText(self.tab_widget.currentIndex()))
        self.log_tab.add_entry("Application", "Closing", "")
        close_connection()
        event.accept()

    def _on_tab_changed(self, index):
        """Reload the page that has just become visible.

        Each page keeps the rows it read last time, which is right for editing but stale
        for reading: another station writes to this database all day. Reloading on the way
        in is what makes "switch to the tab" also mean "show me the current data", so the
        page never has to be refreshed by hand.
        """
        widget = self.tab_widget.widget(index)
        if widget is self.trace_tab:
            self.trace_tab.refresh()
        elif widget is self.work_order_tab:
            self.work_order_tab.refresh()
        elif widget is self.tables_tab:
            self.tables_tab.refresh()
        elif isinstance(widget, DataTab):
            # The window's own reload, not the operator's: it leaves no log line.
            widget.refresh(quiet=True)