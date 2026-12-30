"""Engineer main window: the BTS page set in PyQt5, backed by the FT engine."""

from __future__ import annotations

from PyQt5.QtWidgets import QMainWindow, QMessageBox, QTabWidget

import config
from engineer.panels import (ConfigurationPanel, ConnectionPanel, HistoryPanel,
                             LogPanel, ManualPanel, RunPanel, StatusPanel)
from engineer.service import EngineerService


class EngineerWindow(QMainWindow):
    """The engineer window: one service and the seven BTS-style pages on tabs."""

    def __init__(self, parent=None):
        """Create the service, build every panel against it and add the tabs.

        The panels are built before they are added so each one is already wired to
        the service, and the service's popup signal is connected last.
        """
        super().__init__(parent)
        title = "Seakuda Functional Test - Eng"
        revision = config.revision()
        if revision:
            title += f" Rev{revision}"
        self.setWindowTitle(title)
        self.resize(900, 600)
        self.service = EngineerService(window_getter=self._prompt_window,
                                       parent=self)
        self.tabs = QTabWidget()
        self.connection_panel = ConnectionPanel(self.service, self)
        self.configuration_panel = ConfigurationPanel(self.service, self)
        self.run_panel = RunPanel(self.service, self)
        self.status_panel = StatusPanel(self.service, self)
        self.manual_panel = ManualPanel(self.service, self)
        self.history_panel = HistoryPanel(self.service, self)
        self.log_panel = LogPanel(self.service, self)
        self.tabs.addTab(self.connection_panel, "Connection")
        self.tabs.addTab(self.configuration_panel, "Configuration")
        self.tabs.addTab(self.run_panel, "Run")
        self.tabs.addTab(self.status_panel, "Status")
        self.tabs.addTab(self.manual_panel, "Manual")
        self.tabs.addTab(self.history_panel, "History")
        self.tabs.addTab(self.log_panel, "Log")
        self.setCentralWidget(self.tabs)
        self.service.popup_message.connect(self._show_popup)

    def _prompt_window(self):
        """Parent for the prompter's dialogs: this window, so they stay on top of it."""
        return self

    def _show_popup(self, level, message):
        """The service asked for a popup: ERROR is critical, anything else a warning."""
        if str(level).upper() == "ERROR":
            QMessageBox.critical(self, "Error", str(message))
        else:
            QMessageBox.warning(self, str(level).title(), str(message))

    def shutdown(self):
        """Stop the run, the background work and the devices (idempotent)."""
        self.service.shutdown()

    def closeEvent(self, event):
        """Closing the window shuts the service down before the window goes away."""
        self.shutdown()
        super().closeEvent(event)
