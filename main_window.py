# main_window.py
import sys
from PyQt5.QtWidgets import QMainWindow, QTabWidget, QMessageBox
from PyQt5.QtCore import pyqtSlot

from tab_run import RunTab
from tab_log import LogTab
from database import get_connection

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Seakuda Polarity Checker V1.0")
        self.setFixedSize(1200, 800)

        # Create tabs
        self.tab_widget = QTabWidget()
        self.setCentralWidget(self.tab_widget)

        # Initialize Run and Log tabs
        self.run_tab = RunTab()
        self.log_tab = LogTab()

        # Connect RunTab's log signal to LogTab's add_entry
        self.run_tab.log_signal.connect(self.log_tab.add_entry)

        # Add tabs
        self.tab_widget.addTab(self.run_tab, "Run")
        self.tab_widget.addTab(self.log_tab, "Log")

        # Log application start
        self.log_tab.add_entry("Application", "Started", "Visual Inspection System")

    def closeEvent(self, event):
        """Log event when closing the window."""
        self.log_tab.add_entry("Application", "Closing", "")
        event.accept()