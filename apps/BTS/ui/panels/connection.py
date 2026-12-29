# ./ui/panels/connection.py
'''Show available ports and a dynamic table of connected devices.'''

# Import libraries
from __future__ import annotations
import tkinter as tk
from tkinter import ttk
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.application import Application

# Import Modules
from app.events import EventBus
from ui.widgets.connection_dialog import ConnectionDialog


class ConnectionPanel:
    '''ConnectionPanel manages port discovery and dynamically-created device connections.'''

    def __init__(self, parent: ttk.Notebook, app: Application):
        """Create the port/device tables and subscribe to connection events."""
        self.app = app
        self.tab = ttk.Frame(parent)
        self._build_ui()
        self._register_events()

    def _build_ui(self):
        """Build the available-ports table, the connected-devices table and the action buttons."""
        # 1. Available ports table + refresh button.
        port_frame = ttk.LabelFrame(self.tab, text="Available Ports")
        port_frame.pack(fill=tk.BOTH, expand=False, padx=10, pady=10)

        columns = ("Port", "Manufacturer", "Model", "Serial Number")
        self.port_table = ttk.Treeview(port_frame, columns=columns, show="headings", height=6)
        for col in columns:
            self.port_table.heading(col, text=col)
            self.port_table.column(col, width=120, anchor=tk.W)
        self.port_table.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        scrollbar = ttk.Scrollbar(port_frame, orient=tk.VERTICAL, command=self.port_table.yview)
        self.port_table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        port_buttons = ttk.Frame(self.tab)
        port_buttons.pack(pady=5)
        ttk.Button(port_buttons, text="Refresh Ports", command=self._on_refresh_ports).pack(side=tk.LEFT)
        self.auto_connect_btn = ttk.Button(port_buttons, text="Auto Connect", command=self._on_auto_connect)
        self.auto_connect_btn.pack(side=tk.LEFT, padx=5)

        # 2. Connected devices table.
        devices_frame = ttk.LabelFrame(self.tab, text="Connected Devices")
        devices_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        device_columns = ("Device", "Parameter")
        self.device_table = ttk.Treeview(devices_frame, columns=device_columns, show="headings", height=10)
        self.device_table.heading("Device", text="Device")
        self.device_table.heading("Parameter", text="Parameter")
        self.device_table.column("Device", width=120, anchor=tk.W)
        self.device_table.column("Parameter", width=520, anchor=tk.W)
        self.device_table.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        device_scrollbar = ttk.Scrollbar(devices_frame, orient=tk.VERTICAL, command=self.device_table.yview)
        self.device_table.configure(yscrollcommand=device_scrollbar.set)
        device_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # 3. New Connection / Disconnect buttons.
        button_frame = ttk.Frame(self.tab)
        button_frame.pack(fill=tk.X, padx=10, pady=(0, 10))
        self.new_btn = ttk.Button(button_frame, text="New Connection", command=self._on_new_connection)
        self.new_btn.pack(side=tk.LEFT)
        self.disconnect_btn = ttk.Button(button_frame, text="Disconnect", command=self._on_disconnect, state=tk.DISABLED)
        self.disconnect_btn.pack(side=tk.LEFT, padx=5)

        self.device_table.bind("<<TreeviewSelect>>", self._on_table_select)

    def _register_events(self):
        """Subscribe the table refresh callbacks to device connection and port refresh events."""
        self.app.event_bus.subscribe(EventBus.DEVICE_CONNECTION_CHANGED, self._on_device_connection_changed)
        self.app.event_bus.subscribe(EventBus.PORTS_REFRESHED, self._on_ports_refreshed)

    # ---------- Event handlers ----------
    def _on_device_connection_changed(self):
        """Repopulate the connected-devices table on the UI thread."""
        self.app.ui_thread_invoke(self._update_device_table)

    def _on_ports_refreshed(self):
        """Repopulate the available-ports table on the UI thread."""
        self.app.ui_thread_invoke(self._update_port_table)

    def _on_table_select(self, _=None):
        """Enable Disconnect only while a device row is selected."""
        has_selection = bool(self.device_table.selection())
        self.disconnect_btn.config(state=tk.NORMAL if has_selection else tk.DISABLED)

    # ---------- User actions ----------
    def _on_refresh_ports(self):
        """Rescan serial/VISA ports through the device manager."""
        self.app.device_manager.refresh_ports()

    def _on_auto_connect(self):
        """Run DeviceManager.auto_connect(), disabling the button while it probes hardware."""
        self.auto_connect_btn.config(state=tk.DISABLED)
        try:
            self.app.device_manager.auto_connect()
        except Exception as exc:
            self.app.log(f"[ConnectionPanel] Auto connect failed: error={exc}", "ERROR")
        finally:
            self.auto_connect_btn.config(state=tk.NORMAL)

    def _on_new_connection(self):
        """Open the New Connection dialog and connect the device the operator configured."""
        available_ports, _ = self.app.app_state.get_connection_snapshot()
        dialog = ConnectionDialog(self.tab, available_ports, next_name_fn=self.app.device_manager.next_device_name)
        result = dialog.result
        if not result:
            return

        device_type, port, params, device_name = result
        self.app.device_manager.connect_device(device_name, device_type, port, params)

    def _on_disconnect(self):
        """Disconnect the device row currently selected in the connected-devices table."""
        selected = self.device_table.selection()
        if not selected:
            self.app.log("[ConnectionPanel] Disconnect blocked: reason=no_selection", "WARNING")
            return
        device_name = self.device_table.item(selected[0])["values"][0]
        self.app.device_manager.disconnect_device(device_name)

    # ---------- UI update helpers ----------
    def _update_port_table(self):
        """Show available ports merged with the ports already claimed by connected devices."""
        self.port_table.delete(*self.port_table.get_children())

        available_ports, connected_devices = self.app.app_state.get_connection_snapshot()
        connected_ports = {
            val["port"]: val["info"]
            for val in connected_devices.values()
            if val.get("port")
        }
        identified_ports = connected_ports | available_ports

        for p in identified_ports:
            self.port_table.insert("", tk.END, values=(
                p,
                identified_ports[p].get("manufacturer", "Unknown"),
                identified_ports[p].get("model", "Unknown"),
                identified_ports[p].get("serial_number", "Unknown"),
            ))

    def _update_device_table(self):
        """Repopulate the connected-devices table sorted by device name."""
        self.device_table.delete(*self.device_table.get_children())

        _, connected_devices = self.app.app_state.get_connection_snapshot()
        for name in sorted(connected_devices):
            device_info = connected_devices[name]
            self.device_table.insert("", tk.END, values=(name, self._format_params(device_info)))
        self._on_table_select()

    @staticmethod
    def _format_params(device_info: dict) -> str:
        """Render a connected device's address (port or USB serial) and parameters as text."""
        port = device_info.get("port")
        params = device_info.get("params", {})
        info = device_info.get("info", {}) or {}
        parts = []
        if info.get("usb"):
            # USB-HID devices (relay boards) are addressed by serial, not by port.
            parts.append(f"serial={info['usb']}")
        elif port:
            parts.append(f"port={port}")
        for key, value in params.items():
            parts.append(f"{key}={value}")
        return ", ".join(parts)
