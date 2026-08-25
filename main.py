# Main entry point for the PyQt5 application

# Import libraries
import sys
from PyQt5.QtWidgets import QApplication, QMessageBox
from PyQt5.QtGui import QFont
from main_window import MainWindow
from utils import load_db_config

if __name__ == "__main__":

    # Create the application instance
    app = QApplication(sys.argv)

    # Set a consistent font for the entire application
    font = QFont("Arial", 10)
    app.setFont(font)

    # Verify the database configuration before opening the main window.
    if load_db_config() is None:
        QMessageBox.critical(
            None, "Configuration Error",
            "config.ini is missing or invalid.\n\nThe application will now exit."
        )
        sys.exit(1)

    # Create and show the main window
    window = MainWindow()
    window.show()

    # Start the application's event loop
    sys.exit(app.exec_())
