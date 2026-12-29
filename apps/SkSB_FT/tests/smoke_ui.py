"""Build the window for real, without a screen, a database or any hardware.

Catches the failures unit tests cannot: a bad signal signature, a widget built in
the wrong order, a tab that throws while it paints. Run it on a station after a
build (it will report the database as unreachable, which is expected off-line):

    set QT_QPA_PLATFORM=offscreen
    env\\Scripts\\python.exe apps\\SkSB_FT\\tests\\smoke_ui.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication  # noqa: E402

from main_window import MainWindow  # noqa: E402


def main():
    """Build the main window offscreen, print what it ended up showing, shut it down."""
    app = QApplication(sys.argv)
    window = MainWindow()
    app.processEvents()

    run_tab = window.run_tab
    print(f"title           : {window.windowTitle()}")
    print(f"tabs            : {window.tab_widget.count()}")
    print(f"steps group     : {run_tab._steps_group.title()}")
    print(f"connection rows : {run_tab.connection_table.rowCount()}")
    for row in range(run_tab.connection_table.rowCount()):
        print(f"  {run_tab.connection_table.item(row, 0).text():<12}"
              f"{run_tab.connection_table.item(row, 1).text()}")
    print(f"start enabled   : {run_tab.start_button.isEnabled()}")
    print(f"start tooltip   : {run_tab.start_button.toolTip()}")

    window.station.shutdown()
    window.close()
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
