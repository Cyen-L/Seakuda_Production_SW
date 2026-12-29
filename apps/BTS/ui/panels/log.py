# ./ui/panels/log.py
'''Show log of events and errors, no processing logic'''

# Import libraries
from __future__ import annotations
import tkinter as tk
from tkinter import ttk

# Import modules
from app.events import EventBus

class LogPanel:
    '''Panel to display log of events and errors, no processing logic'''

    def __init__(self, parent, app):
        """Build the read-only log view and subscribe to logged messages."""
        # Initialize the LogPanel with a reference to the parent widget and the Application for accessing state and services
        self.app = app
        self.tab = ttk.Frame(parent)

        # Build the UI components for the log panel and register event handlers to update the log display in response to relevant events from the application
        self._build_ui()
        self._register_events()

    def _build_ui(self):
        '''Construct the UI components for the log panel, including a read-only text widget with a scrollbar to display log messages'''

        # Log display area with scrollbar
        log_frame = ttk.Frame(self.tab)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # Create a read-only Text widget for displaying logs, with a vertical scrollbar
        self.log_text = tk.Text(log_frame, wrap=tk.WORD, state=tk.DISABLED, height=20, font=("Consolas", 10))
        vsb = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=vsb.set)

        # Pack the Text widget and scrollbar into the log frame
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        # Configure color tags for different log levels
        self.log_text.tag_configure("INFO", foreground="black")
        self.log_text.tag_configure("WARNING", foreground="#b05a00")
        self.log_text.tag_configure("ERROR", foreground="red")

    def _register_events(self):
        ''''Subscribe to log message events from the application event bus to receive log updates and display them in the log panel'''
        self.app.event_bus.subscribe(EventBus.LOGGED_MESSAGE, self._on_logged_message)

    def _on_logged_message(self, line: str, level: str = "INFO"):
        '''Handle log message events from the application event bus and append them to the log panel in a thread-safe manner'''
        self.app.ui_thread_invoke(lambda: self._append_log(line, level))
    
    def _append_log(self, line: str, level: str):
        '''Append a log message to the log panel in the main thread and scroll to the bottom'''
        
        # Enable the Text widget, insert the log message with the appropriate color tag based on the log level, scroll to the end, and then disable the Text widget again to maintain read-only state
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, line + "\n", level)
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)