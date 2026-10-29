# main_window.py
from PyQt5.QtWidgets import QApplication, QMainWindow, QTabWidget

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
        # A station that never uploads keeps its results on this PC; the title has to say
        # so, because from the Run page alone the two look the same.
        if self.station.offline:
            self.setWindowTitle(f"{APP_TITLE} [PCBA - OFFLINE]")
        elif self.station.debug:
            self.setWindowTitle(f"{APP_TITLE} [DEBUG]")
        else:
            self.setWindowTitle(APP_TITLE)

        self.tab_widget = QTabWidget()
        self.setCentralWidget(self.tab_widget)

        self.run_tab = RunTab(self.station)
        self.log_tab = LogTab()

        # The station's log lines are the Log page's rows, and the page is the
        # only writer of the CSV.
        self.station.log_entry.connect(self.log_tab.add_entry)

        self.tab_widget.addTab(self.run_tab, "Run")
        self.tab_widget.addTab(self.log_tab, "Log")

        self.log_tab.add_entry("Application", "Started", APP_TITLE)

        # Everything is wired, so the program may load and the health check start.
        self.station.start()

    def closeEvent(self, event):
        """Stop the health check and close the devices before exiting."""
        self.station.shutdown()
        self.log_tab.add_entry("Application", "Closing", "")
        event.accept()
