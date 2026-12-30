# main_window.py
"""Main window: owns the two tabs and wires them together."""
from PyQt5.QtWidgets import QMainWindow, QTabWidget

import config
from paths import CONFIG_FILE
from tab_log import LogTab
from tab_run import RunTab


class MainWindow(QMainWindow):
    """Owns the Run and Log tabs, mirrors run status in the status bar and starts the run tab."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle(config.window_title())
        self.resize(880, 620)

        self.init_ui()

        self.log_tab.log('INFO', 'application started.')
        self.log_tab.log('INFO', f'config file: {CONFIG_FILE}')
        self.run_tab.initialise()

    def init_ui(self):
        """Create both tabs, connect their signals and show the status bar."""
        self.run_tab = RunTab()
        self.log_tab = LogTab()
        self.run_tab.log_signal.connect(self.log_tab.log)
        self.run_tab.status_signal.connect(self.on_status)

        tabs = QTabWidget()
        tabs.addTab(self.run_tab, '  Run  ')
        tabs.addTab(self.log_tab, '  Log  ')
        self.setCentralWidget(tabs)

        self.statusBar().showMessage('Ready')

    def on_status(self, text):
        """Mirror the short Run status in the window's status bar."""
        self.statusBar().showMessage(text)

    def closeEvent(self, event):
        """Stop background work in the run tab before the window closes."""
        self.run_tab.shutdown()
        event.accept()
