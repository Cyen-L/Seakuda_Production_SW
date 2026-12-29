# main.py
"""
Entry point of the welding data tool.

A run handles one batch: a background thread waits for an Excel file to appear in
the configured folder (files already there when Start was pressed are ignored),
parses it and uploads the result to PostgreSQL. The run then ends by itself; on a
successful write the serial numbers are cleared and the cursor goes back to
Serial Number 1.
"""
import sys

from PyQt5.QtWidgets import QApplication

from main_window import MainWindow


def main():
    """Create the Qt application and show the welding data tool window."""
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    win = MainWindow()
    win.show()
    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
