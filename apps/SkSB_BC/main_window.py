# main_window.py
"""Main window of the BC assembly station: the Run and Log tabs plus the Online/Offline mode."""
from PyQt5.QtWidgets import QApplication, QMainWindow, QTabWidget

import config
from tab_run import RunTab
from tab_run_simple import SimpleRunTab
from tab_log import LogTab
from store import DataStore

# Preferred window size. Used as the minimum, and clipped to the screen so that
# the window still fits a small industrial PC panel.
PREFERRED_SIZE = (1200, 800)

# The simple screen stacks its two panels instead of putting them side by side, so it only
# needs a share of the width the classic screen's BOM table asks for.
SIMPLE_WIDTH_FACTOR = 0.5

# The Run screens this station can show, by config.ini's [ui] mode. Both drive the same
# scanning and writing; they differ in what the operator sees.
RUN_TABS = {
    'classic': RunTab,
    'simple': SimpleRunTab,
}


class MainWindow(QMainWindow):
    """Owns the tabs, the data store and the window title that reports the link state."""

    def __init__(self):
        """Build the tabs for the configured UI mode and start the database probe."""
        super().__init__()
        mode = config.ui_mode()
        # Nothing here assumes a particular monitor: the window is opened
        # maximized, so the layout follows whatever screen the application runs
        # on. The minimum only keeps the layout usable when it is restored, and
        # never exceeds the available screen.
        screen = QApplication.primaryScreen().availableGeometry()
        width = int(PREFERRED_SIZE[0] * (SIMPLE_WIDTH_FACTOR if mode == 'simple' else 1))
        self.setMinimumSize(min(width, screen.width()),
                            min(PREFERRED_SIZE[1], screen.height()))

        # Shown until the database probe reports the mode.
        self.setWindowTitle("Seakuda BC Assembly V1.0")

        # Online/offline data access
        self.store = DataStore(self)

        # Create tabs
        self.tab_widget = QTabWidget()
        self.setCentralWidget(self.tab_widget)

        # Initialize Run and Log tabs
        self.run_tab = RUN_TABS[mode](self.store)
        self.log_tab = LogTab()

        # Connect RunTab's log signal to LogTab's add_entry
        self.run_tab.log_signal.connect(self.log_tab.add_entry)

        # React to mode changes (there is no offline sync on this station)
        self.store.mode_changed.connect(self.on_mode_changed)

        # Add tabs
        self.tab_widget.addTab(self.run_tab, "Run")
        self.tab_widget.addTab(self.log_tab, "Log")

        # Log application start
        self.log_tab.add_entry("Application", "Started", "BC Assembly Station")

        # Probe the database and set the initial mode
        self.store.start()

    def on_mode_changed(self, online):
        """Show the current mode and hand it to the Run tab, which owns what it means."""
        state = "Online" if online else "Offline"
        self.setWindowTitle(f"Seakuda BC Assembly V1.0 - {state}")
        self.log_tab.add_entry("Connection", f"{state} mode",
                               "Database reachable" if online else "Database unreachable")
        self.run_tab.set_online(online)

    def closeEvent(self, event):
        """Stop pending work, then log the close."""
        self.run_tab.shutdown()
        self.store.shutdown()
        self.log_tab.add_entry("Application", "Closing", "")
        event.accept()
