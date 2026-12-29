# main.py
"""Entry point of the HiPot station: builds the Qt application and opens its main window.

The station starts online or offline depending on whether the database answers
(see main_window/store), so a database outage never keeps the GUI from opening.
"""
import sys
from PyQt5.QtWidgets import QApplication
from PyQt5.QtGui import QFont

from main_window import MainWindow


def main():
    """Create the application and main window, then hand control to the Qt event loop."""
    # Start the GUI directly; if the database is unreachable the app starts in
    # Offline Mode instead of exiting.
    app = QApplication(sys.argv)
    app.setFont(QFont("Arial", 10))

    window = MainWindow()
    window.showMaximized()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
