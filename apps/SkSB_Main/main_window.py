# main_window.py
from PyQt5.QtWidgets import QMainWindow, QTabWidget, QMessageBox
from database import get_user_tables
from tab_data import DataTab
from tab_log import LogTab
from tab_trace import TraceTab
from tab_work_order import WorkOrderTab
from wizards import WizardsTab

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
        # Every page shows what the database held when it was last read. A tab therefore
        # reloads as it is opened, so a record written by another station - or by the
        # operator on a different page - is on screen without hunting for Refresh.
        self.tab_widget.currentChanged.connect(self._on_tab_changed)

        # Load data table tabs (place before the Log tab, here we load first and then insert at position 0)
        self.load_tables()

        # Log application start
        self.log_tab.add_entry("Application", "Started", "Production DB Manager")

    def load_tables(self):
        try:
            tables = get_user_tables()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to get table list: {e}")
            self.log_tab.add_entry("Error", "Load tables failed", str(e))
            return

        if not tables:
            QMessageBox.information(self, "Info", "No user tables found")
            self.log_tab.add_entry("Warning", "No tables found", "")
            return

        # Create a DataTab for each table and connect its log signal to the log_tab
        for table in tables:
            tab_name = ' '.join(e.upper() if len(e) == 2 else e.capitalize() for e in table.replace('_', ' ').split())
            tab = DataTab(table, self)
            # Connect the signal: connect DataTab's log_signal to LogTab's add_entry
            tab.log_signal.connect(self.log_tab.add_entry)
            # Insert the table tab before the Log tab (at index 0)
            self.tab_widget.addTab(tab, tab_name)

    def closeEvent(self, event):
        """Log event when closing the window."""
        self.log_tab.add_entry("Application", "Closing", "")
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
        elif isinstance(widget, DataTab):
            # The window's own reload, not the operator's: it leaves no log line.
            widget.refresh(quiet=True)