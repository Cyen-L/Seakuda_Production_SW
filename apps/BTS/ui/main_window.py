# BTS/ui/main_window.py
'''MainWindow class that defines the main GUI window of the application'''

# Import libraries
from __future__ import annotations
import tkinter as tk
from tkinter import ttk
from typing import TYPE_CHECKING

# Prevent circular import by using TYPE_CHECKING to only import Application for type hints, not at runtime
if TYPE_CHECKING:
    from app.application import Application

# Import modules
from ui.panels.connection import ConnectionPanel
from ui.panels.configuration import ConfigurationPanel
from ui.panels.run import RunPanel
from ui.panels.history import HistoryPanel
from ui.panels.log import LogPanel
from ui.panels.manual import ManualPanel
from ui.panels.status import StatusPanel

class MainWindow:
    """Root Tk notebook window that hosts every application panel as a tab."""

    # Initialize the main GUI window
    def __init__(self, root: tk.Tk, app: Application):
        """Create the notebook and build all panels in tab order."""
        # Initialize the main window with the root Tk instance and a reference to the Application for accessing state and services
        self.root = root
        self.app = app

        # Construct the main notebook interface
        #self._build_menu()

        # Notebook tabs.
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        # Create all application panels.
        self.connection_panel = ConnectionPanel(self.notebook, app)
        self.configuration_panel = ConfigurationPanel(self.notebook, app)
        self.run_panel = RunPanel(self.notebook, app)
        self.status_panel = StatusPanel(self.notebook, app)
        self.manual_panel = ManualPanel(self.notebook, app)
        self.history_panel = HistoryPanel(self.notebook, app)
        self.log_panel = LogPanel(self.notebook, app)

        # Add panels to notebook.
        self.notebook.add(self.connection_panel.tab, text="Connection")
        self.notebook.add(self.configuration_panel.tab, text="Configuration")
        self.notebook.add(self.run_panel.tab, text="Run")
        self.notebook.add(self.status_panel.tab, text="Status")
        self.notebook.add(self.manual_panel.tab, text="Manual")
        self.notebook.add(self.history_panel.tab, text="History")
        self.notebook.add(self.log_panel.tab, text="Log")
    
    def _build_menu(self):
        """Attach an (empty) menu bar to the root window."""
        menubar = tk.Menu(self.root)
        self.root.config(menu=menubar)

    @staticmethod
    def show_error(title: str, message: str):
        """Show a modal error message box."""
        from tkinter import messagebox
        messagebox.showerror(title, message)