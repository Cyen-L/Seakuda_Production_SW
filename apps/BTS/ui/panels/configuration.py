# ./ui/panels/configuration.py
'''Show configuration options for the application'''

# Import libraries
from __future__ import annotations
import tkinter as tk
from tkinter import ttk
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.application import Application

# Import Modules
from app.events import EventBus

class ConfigurationPanel:
    '''ConfigurationPanel class that defines the UI for managing application configurations'''

    def __init__(self, parent: ttk.Notebook, app: Application):
        """Build the panel, subscribe to config events and list the available config files."""
        # Initialize the ConfigurationPanel
        self.app = app
        self.tab = ttk.Frame(parent)

        # State variable to hold the current configuration name for display in the UI
        self.config_var = tk.StringVar()

        # Initialize label to show the currently loaded configuration name, updated via events when configuration changes
        self.current_config_label: ttk.Label = None

        # Initialize tables for displaying configuration steps and limits, which will be populated based on the loaded configuration
        self.steps_table: ttk.Treeview = None
        self.limits_table: ttk.Treeview = None

        # Build the UI components of the ConfigurationPanel
        self.build_ui()

        # Register event handlers for configuration-related events to update the UI accordingly
        self.register_events()

        # Initial refresh of the configuration list to populate the UI with available configurations
        self.refresh_config_list()
    
    def build_ui(self):
        '''Construct the UI elements of the ConfigurationPanel, including controls for selecting and loading configurations, and tables for displaying test steps and limits'''
        
        # Initalize the main tab frame for this panel
        control_bar = ttk.Frame(self.tab)
        control_bar.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=(5, 10))

        # Label for the configuration selection dropdown
        ttk.Label(control_bar, text="Test Step File:").pack(side=tk.LEFT)

        # Combobox for selecting from available configuration files, bound to a StringVar for tracking the selected value, and an event handler for when the selection changes
        self.config_combo = ttk.Combobox(control_bar, textvariable=self.config_var, state="readonly", width=40)
        self.config_combo.pack(side=tk.LEFT, padx=5)
        self.config_combo.bind("<<ComboboxSelected>>", self._on_config_selected)

        # Button to refresh the list of available configurations
        refresh_btn = ttk.Button(control_bar, text="Refresh", command=self.refresh_config_list)
        refresh_btn.pack(side=tk.LEFT, padx=2)

        # Load button to load the currently selected configuration from the dropdown, which will trigger the loading process and update the UI with the new configuration details
        load_btn = ttk.Button(control_bar, text="Load Config", command=self.load_selected_config)
        load_btn.pack(side=tk.LEFT, padx=2)

        # Label to display the currently loaded configuration
        self.current_config_label = ttk.Label(control_bar, text="No config loaded", foreground="gray")
        self.current_config_label.pack(side=tk.LEFT, padx=10)

        # Test steps table frame
        steps_frame = ttk.LabelFrame(self.tab, text="Test Steps", height=300)
        steps_frame.pack(fill=tk.BOTH, expand=False, padx=10, pady=(10, 5))
        steps_frame.pack_propagate(False)

        # Test steps table (with scrollbars)
        steps_container = ttk.Frame(steps_frame)
        steps_container.pack(fill=tk.BOTH, expand=True)
        self.steps_table = ttk.Treeview(steps_container, show="headings")
        vsb = ttk.Scrollbar(steps_container, orient="vertical", command=self.steps_table.yview)
        hsb = ttk.Scrollbar(steps_container, orient="horizontal", command=self.steps_table.xview)
        self.steps_table.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.steps_table.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        steps_container.grid_rowconfigure(0, weight=1)
        steps_container.grid_columnconfigure(0, weight=1)

        # Limits table frame
        limits_frame = ttk.LabelFrame(self.tab, text="Limits", height=200)
        limits_frame.pack(fill=tk.BOTH, expand=False, padx=10, pady=5)
        limits_frame.pack_propagate(False)

        # Limits table (with scrollbars)
        limits_container = ttk.Frame(limits_frame)
        limits_container.pack(fill=tk.BOTH, expand=True)
        self.limits_table = ttk.Treeview(limits_container, show="headings")
        vsb2 = ttk.Scrollbar(limits_container, orient="vertical", command=self.limits_table.yview)
        hsb2 = ttk.Scrollbar(limits_container, orient="horizontal", command=self.limits_table.xview)
        self.limits_table.configure(yscrollcommand=vsb2.set, xscrollcommand=hsb2.set)
        self.limits_table.grid(row=0, column=0, sticky="nsew")
        vsb2.grid(row=0, column=1, sticky="ns")
        hsb2.grid(row=1, column=0, sticky="ew")
        limits_container.grid_rowconfigure(0, weight=1)
        limits_container.grid_columnconfigure(0, weight=1)

    # ---------- Event Subscription ----------
    def register_events(self):
        '''Subscribe related event handlers to the event bus for configuration-related events'''

        # Subscribe to the CONFIG_LOADED event to update the table when a new configuration is loaded
        self.app.event_bus.subscribe(EventBus.CONFIG_LOADED, self._on_config_loaded)

    # ---------- Public Methods (User Actions) ----------
    def refresh_config_list(self):
        '''Refresh the list of available test step CSV files and populate the dropdown menu'''

        # Get the list of available configurations from the config service and update the combobox in the UI
        configs = self.app.config_service.list_available_configs()
        self.app.ui_thread_invoke(lambda: self._update_config_combo(configs))

    def load_selected_config(self):
        '''Load the currently selected configuration from the dropdown menu'''

        # Get the selected configuration name from the combobox
        name = self.config_var.get().strip()
        if not name:
            self.app.event_bus.emit(EventBus.LOG_MESSAGE, "[ConfigurationPanel] Load blocked: reason=no_selection", "WARNING")
            return
        
        # Load the selected configuration using the config service, which will trigger the CONFIG_LOADED event and update the UI with the new configuration details
        self.app.config_service.load_config(name)

    # ---------- Event Handlers (Internal) ----------
    def _on_config_loaded(self, config_name):
        '''Event handler for when a new configuration is loaded, which will refresh the tables in the UI to show the steps and limits of the newly loaded configuration'''
        
        # Refresh the steps and limits tables in the UI to show the newly loaded configuration's details
        self.app.ui_thread_invoke(lambda: self._refresh_tables(config_name))

    def _on_config_selected(self, _=None):
        '''Upon selecting a configuration from the dropdown, preview its contents in the tables without fully loading it'''
        
        # Get the selected configuration name from the combobox
        config_name = self.config_var.get().strip()

        # If no configuration is selected, do nothing (this can happen when the list is refreshed and the selection is cleared)
        if not config_name:
            return
        
        try:

            # Get the steps and limits for the selected configuration
            preview = self.app.config_service.preview_config(config_name)

            # Refresh the steps and limits tables in the UI with the preview data
            self.app.ui_thread_invoke(lambda: self._refresh_tables_from_preview(config_name, preview['steps'], preview['limits']))
        
        except Exception as e:
            self.app.event_bus.emit(EventBus.LOG_MESSAGE, f"[ConfigurationPanel] Preview failed: config={config_name}, error={e}", "ERROR", popup=True)

    # ---------- UI Update Helpers ----------
    def _update_config_combo(self, configs):
        '''Update the configuration selection combobox with the latest list of available configurations'''
        
        # Update the combobox options with the latest list of available configurations and reset the selection
        self.config_combo["values"] = configs

        # If there are any configurations available, select the first one by default to show a preview in the tables
        if configs:
            self.config_combo.current(0)

    def _refresh_tables(self, config_name):
        '''Refresh the steps and limits tables in the UI based on the currently loaded configuration'''

        # Get the currently loaded configuration's steps and limits from the application state
        _, steps, limits = self.app.app_state.get_config_snapshot()

        # Clear the steps table
        self._clear_table(self.steps_table)

        # Check if there are any steps to display before setting up the columns and populating the table
        if steps:

            # Initialize the columns for the steps table based on the attributes of the TestStep objects
            columns = ["Step", "Device", "Action", "Command", "PassCriteria", "OnFail", "DelaySec"]
            self.steps_table["columns"] = columns

            # Set the headings and column properties for each column in the steps table
            for col in columns:
                self.steps_table.heading(col, text=col)
                self.steps_table.column(col, width=100, anchor="w")

            # Populate the steps table with the data from each TestStep object
            for step in steps:
                values = (
                    step.step_number,
                    step.device,
                    step.action,
                    step.command,
                    step.pass_criteria,
                    step.on_fail,
                    step.delay_sec
                )

                # Insert a new row into the steps table with the values for this TestStep object
                self.steps_table.insert("", "end", values=values)

        # Clear the limits table
        self._clear_table(self.limits_table)
        if limits:
            lim_columns = ["Limit Name", "Min", "Max"]
            self.limits_table["columns"] = lim_columns
            for col in lim_columns:
                self.limits_table.heading(col, text=col)
                self.limits_table.column(col, width=120, anchor="w")

            for name, lim in limits.items():
                self.limits_table.insert("", "end", values=(
                    name,
                    lim.min if lim.min is not None else "",
                    lim.max if lim.max is not None else ""
                ))

        # Update current configuration label.
        self.current_config_label.config(
            text=f"✅ Current config: {config_name}", foreground="green"
        )

    def _clear_table(self, table: ttk.Treeview):
        '''Clear all rows from the specified table'''

        # Loop through all existing rows and delete them
        for row in table.get_children():
            table.delete(row)

    def _refresh_tables_from_preview(self, config_name, steps, limits):
        '''Refresh the steps and limits tables in the UI based on the preview data for the selected configuration'''

        # Clear the steps table
        self._clear_table(self.steps_table)

        # Check if there are any steps to display
        if steps:

            # Genarate and set the columns for the steps table based on the attributes of the TestStep objects
            columns = list(vars(steps[0]).keys())
            self.steps_table["columns"] = columns

            # Set the headings and column properties for each column in the steps table
            for col in columns:
                self.steps_table.heading(col, text=col.replace('_', ' ').title())
                self.steps_table.column(col, width=100, anchor=tk.CENTER)
            
            # Populate the steps table with the preview data for each TestStep object
            for step in steps:
                self.steps_table.insert("", tk.END, values=[getattr(step, col, "") for col in columns])

        self._clear_table(self.limits_table)

        # Check if there are any limits to display
        if limits:

            # Set the columns for the limits table
            lim_columns = ["Limit Name", "Min", "Max"]
            self.limits_table["columns"] = lim_columns

            # Set the headings and column properties for each column in the limits table
            for col in lim_columns:
                self.limits_table.heading(col, text=col)
                self.limits_table.column(col, width=120, anchor=tk.CENTER)

            # Populate the limits table with the preview data for each Limit object
            for name, limit in limits.items():
                self.limits_table.insert("", tk.END, values = [name, limit.min if limit.min is not None else "", limit.max if limit.max is not None else ""])

        # Update the current configuration label to indicate that the user is previewing a configuration without fully loading it
        self.current_config_label.config(
            text=f"Previewing: {config_name} (not loaded)", foreground="gray"
        )