"""Entry point of the engineer application (the engineer package, no database).

Starts EngineerWindow, which edits the step tables and instruments directly; unlike
the operator station it never touches the database.
"""
# main_eng.py - the engineer package entry point (no database)
import atexit
import sys

from PyQt5.QtWidgets import QApplication
from PyQt5.QtGui import QFont

from engineer.window import EngineerWindow


def main():
    """Run the engineer Qt event loop; returns the process exit code."""
    app = QApplication(sys.argv)
    app.setFont(QFont("Arial", 10))

    window = EngineerWindow()
    window.show()
    app.aboutToQuit.connect(window.shutdown)
    atexit.register(window.shutdown)
    try:
        return app.exec_()
    finally:
        window.shutdown()


if __name__ == "__main__":
    sys.exit(main())
