# main_window.py
from PyQt5.QtWidgets import QApplication, QMainWindow, QTabWidget

import config
from station import Station
from ui.log_tab import LogTab
from ui.run_tab import RunTab

APP_TITLE = "Seakuda Functional Test V1.0"

# Preferred window size. Used as the minimum, and clipped to the screen so that
# the window still fits a small industrial PC panel.
PREFERRED_SIZE = (1200, 800)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        screen = QApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(min(PREFERRED_SIZE[0], screen.width()),
                            min(PREFERRED_SIZE[1], screen.height()))

        self.station = Station(self)

        self.tab_widget = QTabWidget()
        self.setCentralWidget(self.tab_widget)

        self.run_tab = RunTab(self.station)
        self.log_tab = LogTab()

        # The station's log lines are the Log page's rows, and the page is the
        # only writer of the CSV.
        self.station.log_entry.connect(self.log_tab.add_entry)

        self.tab_widget.addTab(self.run_tab, "Run")
        self.tab_widget.addTab(self.log_tab, "Log")

        if self.station.engineer:
            # Engineer pages are built only on an FT-Eng package, not hidden behind a
            # switch: an operator release does not carry the code that picks a program
            # or moves an instrument by hand.
            from ui.manual_tab import ManualTab
            from ui.program_tab import ProgramTab

            self.tab_widget.insertTab(1, ProgramTab(self.station), "Program")
            self.tab_widget.insertTab(2, ManualTab(self.station), "Manual")

        self.log_tab.add_entry("Application", "Started", APP_TITLE)

        # Everything is wired, so the program may load and the health check start.
        self.station.start()
        self._refresh_title()

        # An engineer build loads its program from the Program page, so the title has to
        # follow it; on an operator build the program never moves.
        self.station.program_ready.connect(lambda _payload: self._refresh_title())

    def _refresh_title(self):
        # A station that never uploads keeps its results on this PC, and the program it
        # runs is part of the build this window is - the title has to say both, because
        # from the Run page alone two releases look the same.
        title = APP_TITLE
        if self.station.offline:
            title += " [PCBA - OFFLINE]"
        elif self.station.engineer:
            title += " [ENGINEER]"
        if self.station.program:
            title += f" - {self.station.program}"
        revision = config.revision()
        if revision:
            title += f" r{revision}"
        self.setWindowTitle(title)

    def closeEvent(self, event):
        """Stop the health check and close the devices before exiting."""
        self.shutdown_station()
        self.log_tab.add_entry("Application", "Closing", "")
        event.accept()

    def shutdown_station(self):
        """Release every instrument port, whichever way the application is leaving.

        closeEvent covers the window button; main() calls this again when the event
        loop ends or an exception escapes, because a USB-serial instrument whose
        handle survived the session only answers again after it is power cycled.
        Station.shutdown() is idempotent, so the extra calls cost nothing.
        """
        try:
            self.station.shutdown()
        except Exception:
            # Nothing left to report to and nothing to recover: raising here would
            # leave the remaining instruments held, which is the one outcome that
            # needs a power cycle to clear.
            pass
