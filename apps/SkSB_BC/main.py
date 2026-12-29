# main.py
"""Entry point of the BC assembly station: builds the Qt application and opens the window."""
import sys
from PyQt5.QtWidgets import QApplication
from PyQt5.QtGui import QFont

from main_window import MainWindow


def main():
    """Create the application, show the main window maximized and start the event loop."""
    # Start the GUI directly; if the database is unreachable the app starts in
    # Offline Mode instead of exiting.
    app = QApplication(sys.argv)
    app.setFont(QFont("Arial", 10))

    window = MainWindow()
    window.showMaximized()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
