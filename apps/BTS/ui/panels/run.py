# ./ui/panels/run.py
'''Show current running status of connected devices'''

# Import libraries
from __future__ import annotations
import tkinter as tk
from tkinter import ttk
from datetime import datetime
from tkinter import messagebox
from ui.widgets.step_table import StepTable

# Import modules
from app.events import EventBus
from domain.step_result import StepResult
from domain.step_selection import select_steps
from domain.test_run import TestRun

class RunPanel:
    '''Panel for showing current running status of connected devices and allowing user to start/stop test runs'''

    def __init__(self, parent, app):
        """Create the metadata vars, build the UI and subscribe to test/config events."""
        # Initialize the RunPanel with a reference to the parent notebook and the Application for accessing state and services
        self.app = app
        self.tab = ttk.Frame(parent)

        # Metadata fields for current test run
        self.product_id_var = tk.StringVar()
        self.work_order_var = tk.StringVar()
        self.employee_id_var = tk.StringVar()
        self.product_serial_var = tk.StringVar()
        self.starting_timestamp_var = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

        # Timestamp data with automatic updating every second
        self._update_timestamp()

        # Step numbers that should be shown in the run table.
        self._display_step_numbers: set[int] = set()
        self._display_filter_enabled = False

        self._build_ui()
        self._register_events()
    
    def _build_ui(self):
        '''Construct the UI elements of the RunPanel, including metadata input fields, control buttons, progress bar, and test steps table'''
        
        # Common padding configuration
        pad = {"padx": 6, "pady": 6}

        # Top row: product/operator info on the left, test controls on the right.
        top_frame = ttk.Frame(self.tab)
        top_frame.pack(fill=tk.X, **pad)

        # Metadata input fields
        info_frame = ttk.LabelFrame(top_frame, text="Current Product & Operator Info")
        info_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 6))

        # Product ID input field
        ttk.Label(info_frame, text="Product ID").grid(row=0, column=0, sticky=tk.W, padx=2, pady=2)
        ttk.Entry(info_frame, textvariable=self.product_id_var, width=30).grid(row=0, column=1, sticky=tk.W)

        # Work Order input field
        ttk.Label(info_frame, text="Work Order").grid(row=1, column=0, sticky=tk.W, padx=2, pady=2)
        ttk.Entry(info_frame, textvariable=self.work_order_var, width=30).grid(row=1, column=1, sticky=tk.W)

        # Employee ID input field
        ttk.Label(info_frame, text="Employee ID").grid(row=2, column=0, sticky=tk.W, padx=2, pady=2)
        ttk.Entry(info_frame, textvariable=self.employee_id_var, width=30).grid(row=2, column=1, sticky=tk.W)

        # Product Serial input field
        ttk.Label(info_frame, text="Product Serial").grid(row=3, column=0, sticky=tk.W, padx=2, pady=2)
        ttk.Entry(info_frame, textvariable=self.product_serial_var, width=30).grid(row=3, column=1, sticky=tk.W)

        # Starting Timestamp (readonly, auto-updating)
        ttk.Label(info_frame, text="Starting Timestamp").grid(row=4, column=0, sticky=tk.W, padx=2, pady=2)
        ttk.Entry(info_frame, textvariable=self.starting_timestamp_var, state="readonly", width=30).grid(row=4, column=1, sticky=tk.W)

        # Test control panel on the right of the metadata panel
        control_frame = ttk.LabelFrame(top_frame, text="Test Control Panel")
        control_frame.pack(side=tk.LEFT, fill=tk.Y)

        controls = ttk.Frame(control_frame)
        controls.pack(padx=4, pady=4)

        # Row 1: Start Test / Stop Test
        row_start = ttk.Frame(controls)
        row_start.pack(fill=tk.X)

        self.start_btn = ttk.Button(row_start, text="Start Test", command=self._on_start_test)
        self.start_btn.pack(side=tk.LEFT)

        self.stop_btn = ttk.Button(row_start, text="Stop Test", command=self._on_stop_test, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=(5, 0))

        # Row 2: Selective Run and the printer-style step selection it runs
        row_selective = ttk.Frame(controls)
        row_selective.pack(fill=tk.X, pady=(5, 0))

        self.selective_btn = ttk.Button(row_selective, text="Selective Run", command=self._on_selective_run)
        self.selective_btn.pack(side=tk.LEFT)

        self.selective_var = tk.StringVar()
        self.selective_entry = ttk.Entry(row_selective, textvariable=self.selective_var, width=18)
        self.selective_entry.pack(side=tk.LEFT, padx=(5, 0))

        # Row 3: Debug mode checkbox and the first step it starts pausing at
        row_debug = ttk.Frame(controls)
        row_debug.pack(fill=tk.X, pady=(5, 0))

        self.debug_var = tk.BooleanVar(value=False)
        self.debug_check = ttk.Checkbutton(row_debug, text="Debug Mode", variable=self.debug_var)
        self.debug_check.pack(side=tk.LEFT)

        ttk.Label(row_debug, text="From Step").pack(side=tk.LEFT, padx=(10, 2))
        self.debug_start_var = tk.StringVar(value="1")
        self.debug_start_entry = ttk.Entry(row_debug, textvariable=self.debug_start_var, width=6)
        self.debug_start_entry.pack(side=tk.LEFT)

        # Progress bar: one full-width row splitting the panels above from the step table below.
        self.progress = ttk.Progressbar(self.tab, mode="determinate", maximum=100)
        self.progress.pack(fill=tk.X, padx=6)

        # Test steps table
        steps_frame = ttk.LabelFrame(self.tab, text="Test Steps")
        steps_frame.pack(fill=tk.BOTH, expand=True, **pad)
        self.step_table = StepTable(steps_frame, height=12)

    def _register_events(self):
        '''Subscribe to events that update test execution and configuration UI state.'''
        self.app.event_bus.subscribe(EventBus.TEST_STEP_COMPLETED, self._on_step_completed)
        self.app.event_bus.subscribe(EventBus.TEST_COMPLETED, self._on_test_completed)
        self.app.event_bus.subscribe(EventBus.CONFIG_LOADED, self._on_config_loaded)

    # ---------- User Actions ----------
    def _debug_start_step(self) -> int:
        """Return the first step number Debug Mode pauses at (1 when unset or invalid)."""
        text = (self.debug_start_var.get() or "").strip()
        if text.isdigit() and int(text) >= 1:
            return int(text)
        if text:
            self.app.log(f"[RunPanel] Debug start step '{text}' is not a positive number; using 1", level="WARNING")
        return 1

    def _on_start_test(self):
        """Start a run over every configured step."""
        self._start_run()

    def _on_selective_run(self):
        """Start a run over only the steps named by the selection expression."""
        expression = (self.selective_var.get() or "").strip()
        if not expression:
            self.app.log("[RunPanel] Selective run blocked: reason=no_selection", level="WARNING", popup=True)
            return
        self._start_run(expression)

    def _start_run(self, selection=None):
        """Collect metadata, create TestRun, and start the test.

        ``selection`` is a printer-style step expression (for example "4-8,11-12");
        when it is given only the matching steps are run.
        """
        # Validation to ensure a configuration is loaded before starting the test
        config_name, steps, _ = self.app.app_state.get_config_snapshot()
        if not config_name:
            self.app.log("[RunPanel] Start blocked: reason=no_config", level="WARNING", popup=True)
            return

        if selection is not None:
            try:
                steps = select_steps(steps, selection)
            except ValueError as exc:
                self.app.log(f"[RunPanel] Selective run blocked: reason=bad_selection, error={exc}", level="WARNING", popup=True)
                return
            if not steps:
                self.app.log(f"[RunPanel] Selective run blocked: reason=no_matching_steps, selection={selection}", level="WARNING", popup=True)
                return

        # Assemble metadata
        metadata = {
            "ProductID": self.product_id_var.get(),
            "WorkOrder": self.work_order_var.get(),
            "EmployeeID": self.employee_id_var.get(),
            "ProductSerial": self.product_serial_var.get(),
            "StartingTimestamp": self.starting_timestamp_var.get()
        }

        if not steps:
            self.app.log("[RunPanel] Start blocked: reason=no_steps", level="WARNING", popup=True)
            return

        # Cache display-eligible steps for this run.
        self._display_step_numbers = {step.step_number for step in steps if step.on_display}
        self._display_filter_enabled = True

        # Create TestRun
        run_id = TestRun.generate_run_id()
        test_run = TestRun(
            run_id=run_id,
            metadata=metadata,
            start_time=datetime.now(),
            steps=steps,
            results=[]
        )

        # Apply debug mode setting.
        self.app.app_state.set_run_debug(self.debug_var.get(), self._debug_start_step())

        # Clear old data from the UI
        self.step_table.clear()
        self.progress["value"] = 0

        # Start the test
        started = self.app.test_runner.start(test_run)
        if started:
            self.start_btn.config(state=tk.DISABLED)
            self.selective_btn.config(state=tk.DISABLED)
            self.stop_btn.config(state=tk.NORMAL)

    def _on_stop_test(self):
        """Stop the test"""
        self.app.test_runner.stop()
    
    # --------- Event Handlers ----------

    def _on_step_completed(self, step_result: StepResult):
        """Insert a new row into the steps table with color coding based on the result when a test step is completed and update the progress bar"""
        self.app.ui_thread_invoke(lambda: self._add_step_row(step_result))

    def _on_test_completed(self, test_run: TestRun):
        """Restore button states and show a popup with the overall test result when the test is completed"""
        self.app.ui_thread_invoke(lambda: self._update(test_run))

    def _update(self, test_run: TestRun):
        """Update UI after test completion (must run on UI thread)."""
        # 1. Resolve final result text.
        run_status = test_run.metadata.get("RunStatus")
        overall = run_status if run_status else ("PASS" if test_run.overall_result else "FAIL")
        
        # 2. Restore button state.
        self.start_btn.config(state=tk.NORMAL)
        self.selective_btn.config(state=tk.NORMAL)
        self.stop_btn.config(state=tk.DISABLED)
        
        # 3. Show completion popup.
        messagebox.showinfo("Test Completed", f"Result: {overall}")
        
        # 4. Optional: force progress to 100% or 0% based on result.
        # self.progress['value'] = 100 if test_run.overall_result else 0

    def _on_config_loaded(self, _):
        """Clear test table and reset progress bar when a new configuration is loaded to prepare for a new test run with the new config"""
        _, steps, _ = self.app.app_state.get_config_snapshot()
        self._display_step_numbers = {step.step_number for step in steps if step.on_display}
        self._display_filter_enabled = True
        self.app.ui_thread_invoke(lambda: self._clear_steps_table())

    # ---------- UI Update Helper Methods ----------
    def _add_step_row(self, step_result: StepResult):
        """Append one completed step to the table (step_result must be displayed per OnDisplay)."""
        current_progress = self.app.app_state.get_run_progress()
        if current_progress != self.progress["value"]:
            self.progress["value"] = current_progress

        # Respect OnDisplay flag from configuration by hiding non-display steps.
        if self._display_filter_enabled and step_result.step_number not in self._display_step_numbers:
            return

        # Build display string for multiple measurement values.
        items = step_result.measurement_items
        values = step_result.measurement_values
        units = getattr(step_result, "measurement_units", [])
        if items and values:
            parts = []
            for idx, (item, val) in enumerate(zip(items, values)):
                unit = units[idx] if idx < len(units) and units[idx] is not None else ""
                if val is not None:
                    parts.append(f"{item}: {val}{unit}")
                else:
                    parts.append(f"{item}: (N/A)")
            meas_display = ", ".join(parts)
        else:
            meas_display = ""

        # Build limit display values by joining all lower/upper limits.
        lower_display = ", ".join(str(v) for v in step_result.lower_limits) if step_result.lower_limits else ""
        upper_display = ", ".join(str(v) for v in step_result.upper_limits) if step_result.upper_limits else ""

        values = (
            step_result.timestamp,
            step_result.step_number,
            step_result.test_item or "",
            step_result.test_description or "",
            lower_display,
            upper_display,
            meas_display,
            step_result.result
        )
        self.step_table.add_row(values)
        self.step_table.tree.yview_moveto(1)

    def _clear_steps_table(self):
        """Clear the steps table"""
        self.step_table.clear()
        # Loop through all existing rows in the steps table
        for row in self.step_table.tree.get_children():

            # Delete each row to clear the table
            self.step_table.tree.delete(row)

    def _update_timestamp(self):
        """Update the starting timestamp every second (display current time)"""

        # Update the starting timestamp field with the current time every second
        self.starting_timestamp_var.set(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

        # Schedule the next update after 1 second (100 milliseconds)
        self.app.root.after(1000, self._update_timestamp)