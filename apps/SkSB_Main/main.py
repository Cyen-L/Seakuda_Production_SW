"""Entry point of the Production DB Manager: the head-office tool for this database.

Checks the database is reachable before opening the window, then shows MainWindow
(the Create, Trace, Work Order, Tables, Tools and Log pages).
"""
import sys
from PyQt5.QtWidgets import QApplication, QMessageBox
from PyQt5.QtGui import QFont
from database import get_connection
from main_window import MainWindow

def main():
    """Open a test connection, then run the Qt event loop on MainWindow."""
    # Fail fast with a readable message instead of letting every page error out when
    # config.ini points at a database that is not there.
    try:
        conn = get_connection()
        conn.close()
    except Exception as e:
        app = QApplication(sys.argv)
        QMessageBox.critical(None, "Error", f"Cannot connect to the database:\n{e}\n\nThe program will exit.")
        sys.exit(1)

    app = QApplication(sys.argv)
    app.setFont(QFont("Arial", 10))
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())

if __name__ == "__main__":
    main()