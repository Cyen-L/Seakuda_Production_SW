# ./ui/panels/history.py
'''Show history of connected devices and their data'''

# Import libraries
from __future__ import annotations
import tkinter as tk
from tkinter import ttk

# Import modules
from app.events import EventBus

class HistoryPanel:
    '''Panel to display history of connected devices and their data'''
    
    def __init__(self, parent, app):
        """Build the history table, subscribe to test completion and load existing history."""
        # Initialize the HistoryPanel with a reference to the parent widget and the Application for accessing state and services
        self.app = app
        self.tab = ttk.Frame(parent)

        # Build the UI components for the history panel and register event handlers to update the UI in response to relevant events from the application
        self._build_ui()
        self._register_events()

        # Initial history load.
        self.refresh()

    def _build_ui(self):
        '''Build the UI components for the history panel, including a table to display historical test run data and a refresh button'''

        # Create a labeled frame to contain the history table
        hist_frame = ttk.LabelFrame(self.tab, text="Previous Test History")
        hist_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # Define the columns for the history table and create a Treeview widget to display the historical test run data in a tabular format
        columns = ("ProductID", "ProductSerial", "WorkOrder", "EmployeeID",
               "StartingTimestamp", "Result", "CSVPath")
        self.tree = ttk.Treeview(hist_frame, columns=columns, show="headings", height=15)

        # Configure the column headings and widths for the history table
        for col in columns:
            self.tree.heading(col, text=col)
            self.tree.column(col, width=120)

        # Create a vertical scrollbar for the history table
        vsb = ttk.Scrollbar(hist_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        # Refresh button (optional)
        refresh_btn = ttk.Button(self.tab, text="Refresh History", command=self.refresh)
        refresh_btn.pack(pady=5)

    def _register_events(self):
        '''Subscribe to relevant events from the Application's event bus to update the history table when new test runs are completed'''
        self.app.event_bus.subscribe(EventBus.TEST_COMPLETED, self._on_test_completed)

    def refresh(self):
        '''Refresh the history table by reloading data from the application's history service and repopulating the table'''
        self.app.ui_thread_invoke(self._populate_table)

    def _on_test_completed(self, _):
        '''Automatically refresh the history table when a test is completed'''
        self.app.ui_thread_invoke(self._populate_table)

    def _populate_table(self):
        '''Clear the existing rows in the history table and populate it with the latest historical test run data'''
        
        # Clear existing rows
        for row in self.tree.get_children():
            self.tree.delete(row)

        # Load history from the service
        try:
            history = self.app.history_service.load_history()
        except Exception as e:
            self.app.log(f"[HistoryPanel] Refresh failed: error={e}", level="ERROR", popup=True)
            return

        # Insert data into the table, ensuring that missing fields are handled gracefully by using .get() with default empty strings
        for record in history:
            self.tree.insert("", tk.END, values=(
                record.get("ProductID", ""),
                record.get("ProductSerial", ""),
                record.get("WorkOrder", ""),
                record.get("EmployeeID", ""),
                record.get("StartingTimestamp", ""),
                record.get("Result", ""),
                record.get("File", "")
            ))