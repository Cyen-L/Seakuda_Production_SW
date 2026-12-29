# main_window.py
"""Main window of the polarity checker: owns the Run and Log tabs and the DataStore."""
from PyQt5.QtWidgets import QApplication, QMainWindow, QTabWidget

from tab_run import RunTab
from tab_log import LogTab
from store import DataStore

# Preferred window size. Used as the minimum, and clipped to the screen so that
# the window still fits a small industrial PC panel.
PREFERRED_SIZE = (1200, 800)

class MainWindow(QMainWindow):
    """Hosts the Run and Log tabs and wires them to the online/offline data store."""

    def __init__(self):
        super().__init__()
        # Nothing here assumes a particular monitor: the window is opened
        # maximized, so the layout follows whatever screen the application runs
        # on. The minimum only keeps the layout usable when it is restored, and
        # never exceeds the available screen.
        screen = QApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(min(PREFERRED_SIZE[0], screen.width()),
                            min(PREFERRED_SIZE[1], screen.height()))

        # Shown until the database probe reports the mode.
        self.setWindowTitle("Seakuda Polarity Checker V1.1")

        # Online/offline data access
        self.store = DataStore(self)

        # Create tabs
        self.tab_widget = QTabWidget()
        self.setCentralWidget(self.tab_widget)

        # Initialize Run and Log tabs
        self.run_tab = RunTab(self.store)
        self.log_tab = LogTab()

        # Connect RunTab's log signal to LogTab's add_entry
        self.run_tab.log_signal.connect(self.log_tab.add_entry)

        # React to mode changes and offline upload results
        self.store.mode_changed.connect(self.on_mode_changed)
        self.store.sync_finished.connect(self.on_sync_finished)

        # Add tabs
        self.tab_widget.addTab(self.run_tab, "Run")
        self.tab_widget.addTab(self.log_tab, "Log")

        # Log application start
        self.log_tab.add_entry("Application", "Started", "Visual Inspection System")

        # Probe the database and set the initial mode
        self.store.start()

    def on_mode_changed(self, online):
        """Show the current mode and refresh the employee list."""
        state = "Online" if online else "Offline"
        self.setWindowTitle(f"Seakuda Polarity Checker V1.1 - {state}")
        self.log_tab.add_entry("Connection", f"{state} mode",
                               "Database reachable" if online else "Database unreachable")
        self.run_tab.load_employees()

    def on_sync_finished(self, uploaded, error):
        """Log the result of an offline-to-online upload."""
        if uploaded:
            self.log_tab.add_entry("Connection", "Offline records uploaded", f"{uploaded} record(s)")
        if error:
            self.log_tab.add_entry("Error", "Sync interrupted", error)

    def closeEvent(self, event):
        """Stop the camera thread and retry timer, then log the close."""
        self.run_tab.shutdown()
        self.store.shutdown()
        self.log_tab.add_entry("Application", "Closing", "")
        event.accept()
