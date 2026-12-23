# main_window.py
from PyQt5.QtCore import QSettings
from PyQt5.QtWidgets import QMainWindow, QTabWidget
from database import close_connection
from tab_data import DataTab
from tab_log import LogTab
from tab_tables import SETTINGS_APP, SETTINGS_ORG, TablesTab
from tab_tools import ToolsTab
from tab_trace import TraceTab
from tab_work_order import WorkOrderTab
from wizards import WizardsTab

GEOMETRY_KEY = 'window/geometry'
LAST_TAB_KEY = 'window/last_tab'

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Production DB Manager")
        self.setGeometry(100, 100, 1000, 700)

        self.tab_widget = QTabWidget()
        self.setCentralWidget(self.tab_widget)

        # Create Log tab (add first, place at the end)
        self.log_tab = LogTab()
        self.tab_widget.addTab(self.log_tab, "Log")

        # Guided forms for ordinary users come first; the raw tables follow.
        self.wizards_tab = WizardsTab()
        self.wizards_tab.log_signal.connect(self.log_tab.add_entry)
        self.tab_widget.insertTab(0, self.wizards_tab, "Create")

        # The whole database as one expandable tree, next to the Create tab.
        self.trace_tab = TraceTab()
        self.trace_tab.log_signal.connect(self.log_tab.add_entry)
        self.tab_widget.insertTab(1, self.trace_tab, "Trace")

        # One work order's serials side by side, one column per station.
        self.work_order_tab = WorkOrderTab()
        self.work_order_tab.log_signal.connect(self.log_tab.add_entry)
        self.tab_widget.insertTab(2, self.work_order_tab, "Work Order")

        # The raw tables live behind one page and a dropdown: one table per tab made the
        # tab bar three rows wide and read every table at startup.
        self.tables_tab = TablesTab()
        self.tables_tab.log_signal.connect(self.log_tab.add_entry)
        self.tab_widget.insertTab(3, self.tables_tab, "Tables")

        # Importing and exporting work on files rather than on one row, so they sit on
        # a page of their own instead of under the guided forms.
        self.tools_tab = ToolsTab()
        self.tools_tab.log_signal.connect(self.log_tab.add_entry)
        self.tab_widget.insertTab(4, self.tools_tab, "Tools")

        # Every page shows what the database held when it was last read. A tab therefore
        # reloads as it is opened, so a record written by another station - or by the
        # operator on a different page - is on screen without hunting for Refresh.
        self.tab_widget.currentChanged.connect(self._on_tab_changed)
        self.settings = QSettings(SETTINGS_ORG, SETTINGS_APP)
        self._restore_window()

        # Log application start
        self.log_tab.add_entry("Application", "Started", "Production DB Manager")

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