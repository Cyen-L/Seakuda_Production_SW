# ./app/application.py
'''Application class that initializes and manages the main components of the application'''

# Import libraries
import threading
import tkinter as tk
import queue
import os
import sys
from datetime import datetime

# The shared package lives at the monorepo root. Add it to sys.path so `shared.*` imports
# work when running from source; build.bat passes the same folder via --paths so
# PyInstaller bundles it as well.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))

from shared import app_version

# Import Modules
from app.state import AppState
from app.events import EventBus
from app.services.device_manager import DeviceManager
from app.services.config_service import ConfigService
from app.services.mcp_service import MCPService
from app.services.test_runner import TestRunnerService
from app.services.history_service import HistoryService
from ui.main_window import MainWindow
from ui.widgets.waiting_dialog import WaitingDialog

class Application:
    """Top-level composition root: builds services, wires events and drives the Tk UI loop."""

    # Rotate log.txt to log.txt.1 once it exceeds this size.
    MAX_LOG_BYTES = 5 * 1024 * 1024

    def __init__(self, root_dir):
        '''Initialize the application with necessary components'''

        self.root_dir = root_dir

        # Initialize the main Tkinter root window for the GUI
        self.root = tk.Tk()

        # Initialize a queue for thread-safe communication between the main thread and the UI thread, allowing background tasks to update the GUI without causing threading issues
        self.ui_q = queue.Queue()

        # Start a periodic UI update loop to process events in the UI queue, ensuring that the GUI remains responsive and updates are handled in the main thread
        self.root.after(50, self._pump_ui)

        # Initialize application status for tracking application status
        self.app_state = AppState()

        # Initialize event bus for handling events across the application
        self.event_bus = EventBus()
        
        # Initialize configuration service for managing application configurations and settings
        self.config_service = ConfigService(self.app_state, self.event_bus, root_dir)
        
        # Initialize history service for managing test execution history and results
        self.history_service = HistoryService(self.app_state, self.event_bus, results_dir=os.path.join(root_dir, "results"))
        
        # Initialize device manager and MCP service, and link them together for device communication
        self.device_manager = DeviceManager(self.app_state, self.event_bus, device_config_path=os.path.join(root_dir, "config", "devices.json"))
        self.mcp_service = MCPService(self.app_state, self.event_bus)
        self.device_manager.set_mcp_adapter(self.mcp_service.get_adapter())

        # Initialize services for managing devices and configurations
        self.test_runner = TestRunnerService(self.app_state, self.event_bus, self.device_manager, self.history_service, scripts_dir=os.path.join(root_dir, "scripts"), ui_invoke=self.ui_thread_invoke)

        # Initialize the main window of the application
        self.main_window = MainWindow(self.root, self)

        # Initialize log file path and lock for thread-safe logging
        self.log_file_path = os.path.join(root_dir, "log.txt")
        self.log_lock = threading.Lock()
        self.wait_dialog = None

        # Register event handlers for the application
        self._register_events()

        # Populate serial/VISA port list immediately at startup.
        self._refresh_ports_on_startup()

        # log the application startup message to indicate that the application is starting
        self.event_bus.emit(EventBus.LOG_MESSAGE, "[Application] Startup complete", "INFO")

        # Set up a protocol handler to ensure that the clean-up function is called when the application window is closed
        self.root.protocol("WM_DELETE_WINDOW", self.clean_up)
    
    def run(self):
        '''Initiate the main loop of the application'''

        # Log a message indicating that the UI is starting
        self.event_bus.emit(EventBus.LOG_MESSAGE, "[Application] UI loop started", "INFO")

        # Set the title and size of the main window
        self.root.title(app_version.window_title("Traceability Test System", self.root_dir))

        # Set a minimum size for the window and start the main event loop
        self.root.geometry("900x600")

        # Start the main event loop of the application
        self.root.mainloop()
    
    def _register_events(self):
        """Register event handlers for various application events to enable decoupled communication between components"""

        # Register event handlers for test completion, system errors, log messages, and wait status updates
        self.event_bus.subscribe(EventBus.TEST_COMPLETED, self._on_test_completed)
        self.event_bus.subscribe(EventBus.SYSTEM_ERROR, self._on_system_error)
        self.event_bus.subscribe(EventBus.LOG_MESSAGE, self._on_log_message)
        self.event_bus.subscribe(EventBus.WAIT_STATUS, self._on_wait_status)

    def _refresh_ports_on_startup(self):
        """Trigger initial port discovery so the Connection panel is populated on launch."""

        try:

            # Log a message indicating that the application is requesting a port refresh at startup
            self.event_bus.emit(EventBus.LOG_MESSAGE, "[Application] Startup port refresh requested", "INFO")

            # Call the device manager to refresh the list of available ports, which is important for establishing connections with external devices
            self.device_manager.refresh_ports()
        except Exception as exc:
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[Application] Startup port refresh failed: error={exc}", "WARNING")

    def _on_test_completed(self, test_run):
        """Refresh history panel automatically after a test run finishes."""
        run_status = test_run.metadata.get("RunStatus", "UNKNOWN")
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[Application] Test run completed: run_id={test_run.run_id}, status={run_status}, steps={len(test_run.results)}", "INFO")
        self.ui_thread_invoke(
            lambda: self.main_window.history_panel.refresh()
        )

    def _on_system_error(self, error_msg):
        """Global exception handler (log and popup)."""
        self.log(error_msg, level="ERROR", popup=True)

    def _on_wait_status(self, status, action_name, criteria, current_value):
        """Forward WAIT-step status updates to the UI thread (the dialog is Tk-bound)."""
        self.ui_thread_invoke(
            lambda: self._update_wait_dialog(status, action_name, criteria, current_value)
        )

    def _update_wait_dialog(self, status, action_name, criteria, current_value):
        """Create, refresh or close the non-modal wait-status dialog for a WAIT step.

        A "CLOSE" status tears down the dialog; any other status updates its message.
        Runs on the UI thread.
        """
        if status == "CLOSE":
            if self.wait_dialog:
                self.wait_dialog.close()
                self.wait_dialog = None
            return

        message = f"Waiting for: {criteria}\nCurrent value: {current_value or '(no response yet)'}"
        if self.wait_dialog is None:
            self.wait_dialog = WaitingDialog(
                self.root,
                message,
                title=f"{action_name} in progress",
                modal=False,
            )
        else:
            self.wait_dialog.update_message(message)

    # -----------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------
    def ui_thread_invoke(self, fn):
        '''Put a function into the UI queue to be executed in the main thread for thread-safe GUI updates'''
        self.ui_q.put(fn)

    def _on_log_message(self, message: str, level: str = "INFO", popup: bool = False):
        '''Unified logging interface for the application, sending logs to both the GUI and console, and optionally showing a popup for important messages'''
        
        # Generate a timestamp for the log message
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        # Format the log message with the timestamp and log level
        line = f"{timestamp} [{level}] {message}"

        # Print the log message to the console (with size-based rotation).
        self._write_log_line(line)

        # Push log line to the UI log panel.
        self.event_bus.emit(EventBus.LOGGED_MESSAGE, line, level)

        # Show popup for user-actionable events.
        if popup:
            self.ui_thread_invoke(lambda: self._show_popup(level, message))

    def _write_log_line(self, line: str):
        '''Append a log line to disk, rotating log.txt to log.txt.1 past the size cap.'''
        with self.log_lock:
            try:
                if os.path.exists(self.log_file_path) and os.path.getsize(self.log_file_path) >= self.MAX_LOG_BYTES:
                    backup = self.log_file_path + ".1"
                    if os.path.exists(backup):
                        os.remove(backup)
                    os.rename(self.log_file_path, backup)
            except OSError:
                pass
            with open(self.log_file_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def _show_popup(self, level, message):
        """Show a modal message box for the given log level (runs on the UI thread)."""
        from tkinter import messagebox
        if level == "ERROR":
            messagebox.showerror("Error", message)
        elif level == "WARNING":
            messagebox.showwarning("Warning", message)
        else:
            messagebox.showinfo("Info", message)

    def _pump_ui(self):
        '''Process UI queue events to keep the interface responsive'''

        # Continuously process functions in the UI queue to update the interface without blocking
        while True:
            try:
                fn = self.ui_q.get_nowait()
            except queue.Empty:
                break

            # One failing callback must never stop the pump for the rest of the session.
            try:
                fn()
            except Exception as exc:
                try:
                    self.log(f"[Application] UI callback failed: error={exc}", "ERROR")
                except Exception:
                    print(f"[Application] UI callback failed: {exc}")

        # Schedule the next UI update after a short delay to keep the interface responsive
        self.root.after(50, self._pump_ui)

    def clean_up(self):
        '''Perform necessary cleanup when the application is closing'''
        self.event_bus.emit(EventBus.LOG_MESSAGE, "[Application] Shutdown started", "INFO")
        
        # Request test worker to stop and wait briefly before closing adapters.
        self.test_runner.stop(wait=True, timeout=5)

        # Stop all services and perform any necessary cleanup before exiting
        self.device_manager.shutdown()
        self.mcp_service.shutdown()
        self.event_bus.emit(EventBus.LOG_MESSAGE, "[Application] Shutdown completed", "INFO")
        self.root.destroy()

    def log(self, message, level, popup = False):
        '''Unified logging interface for the application, sending logs to both the GUI and console'''
        self.event_bus.emit(EventBus.LOG_MESSAGE, message, level, popup)
    
    def stop(self):
        '''Stop the application and perform necessary cleanup'''
        self.clean_up()