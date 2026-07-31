# Main entry point for the PyQt5 application

# Import libraries
import sys
from PyQt5.QtWidgets import QApplication
from PyQt5.QtGui import QFont
from main_window import MainWindow

if __name__ == "__main__":

    # Create the application instance
    app = QApplication(sys.argv)

    # Set a consistent font for the entire application
    font = QFont("Arial", 10)
    app.setFont(font)

    # Create and show the main window
    window = MainWindow()
    window.show()

    # Start the application's event loop
    sys.exit(app.exec_())