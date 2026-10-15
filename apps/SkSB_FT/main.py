# main.py
import sys
from PyQt5.QtWidgets import QApplication
from PyQt5.QtGui import QFont

from main_window import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setFont(QFont("Arial", 10))

    window = MainWindow()
    window.showMaximized()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
