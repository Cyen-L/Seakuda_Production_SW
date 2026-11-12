# main_window.py
from PyQt5.QtWidgets import (QMainWindow, QTabWidget, QMessageBox, QFileDialog,
                             QInputDialog)
from database import get_user_tables
from tab_data import DataTab, default_operator
from tab_log import LogTab
from tab_trace import TraceTab
from wizards import WizardsTab
import pcba_import

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Production DB Manager")
        self.setGeometry(100, 100, 1000, 700)

        # Importing the supplier's PCBA logs is a file action, not a table edit, so it
        # lives on the menu bar rather than on one table's page.
        file_menu = self.menuBar().addMenu("&File")
        import_action = file_menu.addAction("Import PCBA results...")
        import_action.triggered.connect(self.import_pcba_results)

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
        # The tree is a snapshot of the moment it was built. Reload it whenever its tab
        # is opened, so a row inserted or deleted in another tab shows up without the
        # operator having to remember the Refresh button.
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
            self.log_tab.add_entry("Error", "PCBA import failed", str(exc))
            QMessageBox.critical(self, "Import failed", str(exc))
            return

        for name, why in summary['failed']:
            self.log_tab.add_entry("PCBA import", "Refused", f"{name}: {why}")
        counts = f"{len(summary['imported'])} run(s), {summary['details']} step row(s)"
        self.log_tab.add_entry(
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

    def _on_tab_changed(self, index):
        """Rebuild the Trace tree when its tab becomes the visible one."""
        if self.tab_widget.widget(index) is self.trace_tab:
            self.trace_tab.refresh()