import sys
from PyQt5.QtWidgets import QApplication, QMessageBox
from PyQt5.QtGui import QFont
from database import get_connection
from main_window import MainWindow

def main():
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