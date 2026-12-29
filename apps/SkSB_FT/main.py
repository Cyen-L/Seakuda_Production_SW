"""Entry point of the operator application (the Functional Test station).

Starts the Qt application, shows MainWindow and returns the event loop's exit
code; the window owns the station and its devices, main() only drives the loop.
"""
# main.py
import atexit
import sys

from PyQt5.QtWidgets import QApplication
from PyQt5.QtGui import QFont

from main_window import MainWindow


def main():
    """Run the station's Qt event loop; returns the process exit code."""
    app = QApplication(sys.argv)
    app.setFont(QFont("Arial", 10))

    window = MainWindow()
    window.showMaximized()
    # Closing must leave every instrument port released: a USB-serial instrument whose
    # handle outlived the session only answers again after it is power cycled. The
    # window button is closeEvent; aboutToQuit and the finally below cover a quit()
    # from elsewhere and an exception that ends the process with the window open. The
    # shutdown is idempotent, so only the first of these does any work.
    app.aboutToQuit.connect(window.shutdown_station)
    atexit.register(window.shutdown_station)
    try:
        return app.exec_()
    finally:
        window.shutdown_station()


if __name__ == "__main__":
    sys.exit(main())
