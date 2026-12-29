"""Status page decoding BQ76952 (0x08) and BQ34110 (0x55) status registers."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from datetime import datetime
from typing import TYPE_CHECKING

from infrastructure.status_decoder import StatusDecoder, BQ_SECTIONS, FG_SECTIONS

if TYPE_CHECKING:
    from app.application import Application


class StatusPanel:
    """Status page for BQ(0x08) and FG(0x55) monitoring with table-based decoding."""

    POLL_MS = 5000

    def __init__(self, parent: ttk.Notebook, app: Application):
        """Build the panel, create the decoder and start the periodic poll."""
        self.app = app
        self.tab = ttk.Frame(parent)
        self.bq_sections: dict[str, ttk.Treeview] = {}
        self.fg_sections: dict[str, ttk.Treeview] = {}
        self._panel_enabled = True
        self._build_ui()
        self._decoder = StatusDecoder(self._read, self._write)
        self._schedule_poll()

    def _build_ui(self):
        """Create the header bar and the two BQ/FG section notebooks."""
        pad = {"padx": 8, "pady": 8}

        top_bar = ttk.Frame(self.tab)
        top_bar.pack(fill=tk.X, **pad)

        self.updated_var = tk.StringVar(value="Last update: -")
        self.updated_label = ttk.Label(top_bar, textvariable=self.updated_var)
        self.updated_label.pack(side=tk.LEFT)
        self.refresh_button = ttk.Button(top_bar, text="Refresh Now", command=self.refresh_now)
        self.refresh_button.pack(side=tk.RIGHT)

        body = ttk.Panedwindow(self.tab, orient=tk.VERTICAL)
        body.pack(fill=tk.BOTH, expand=True, **pad)

        bq_frame = ttk.LabelFrame(body, text="BQ Status (unit 0x08)")
        fg_frame = ttk.LabelFrame(body, text="FG Status (unit 0x55)")
        body.add(bq_frame, weight=1)
        body.add(fg_frame, weight=1)

        self._build_section_notebook(bq_frame, self.bq_sections, BQ_SECTIONS)
        self._build_section_notebook(fg_frame, self.fg_sections, FG_SECTIONS)

    def _build_section_notebook(self, parent: ttk.Widget, store: dict[str, ttk.Treeview], sections):
        """Create one tab per Section and store its Treeview under the section key."""
        notebook = ttk.Notebook(parent)
        notebook.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        for section in sections:
            section_tab = ttk.Frame(notebook)
            notebook.add(section_tab, text=section.title)
            store[section.key] = self._build_status_table(section_tab)

    @staticmethod
    def _build_status_table(parent: ttk.Widget) -> ttk.Treeview:
        """Create the Item/Value/Description table with a vertical scrollbar."""
        cols = ("item", "value", "description")
        table = ttk.Treeview(parent, columns=cols, show="headings", height=10)
        table.heading("item", text="Item")
        table.heading("value", text="Value")
        table.heading("description", text="Description")
        table.column("item", width=160, anchor=tk.W)
        table.column("value", width=90, anchor=tk.CENTER)
        table.column("description", width=700, anchor=tk.W)

        vsb = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=table.yview)
        table.configure(yscrollcommand=vsb.set)

        table.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        return table

    @staticmethod
    def _set_rows(table: ttk.Treeview, rows: list[tuple[str, str, str]]):
        """Replace all rows of a status table."""
        table.delete(*table.get_children())
        for row in rows:
            table.insert("", tk.END, values=row)

    def _schedule_poll(self):
        """Queue the next periodic refresh while the tab still exists."""
        if self.tab.winfo_exists():
            self.tab.after(self.POLL_MS, self._poll_status)

    def _poll_status(self):
        """Timer callback: refresh once and re-arm the timer."""
        if not self.tab.winfo_exists():
            return
        self.refresh_now()
        self._schedule_poll()

    def refresh_now(self):
        """Decode and display all status registers, skipped while a test run is active."""
        try:
            if self.app.app_state.is_run_active():
                return

            connected = self._is_adapter_connected()
            self._set_panel_enabled(connected)
            if not connected:
                return

            bq_rows = self._decoder.decode_bq()
            fg_rows = self._decoder.decode_fg()
            for key, rows in bq_rows.items():
                self._set_rows(self.bq_sections[key], rows)
            for key, rows in fg_rows.items():
                self._set_rows(self.fg_sections[key], rows)
            self.updated_var.set(f"Last update: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        except Exception as exc:
            self.app.log(f"[StatusPanel] Refresh failed: error={exc}", "ERROR")

    @staticmethod
    def _mask(raw: int, length: int) -> int:
        """Keep only the low `length` bytes of a register value."""
        return raw & ((1 << (8 * length)) - 1)

    def _read(self, unit: int, register: int, length: int = 1, reg_bytes: int = 1, byte_order: str = "little"):
        """Register read callback for StatusDecoder; returns None when MCP is not connected."""
        adapter = self.app.device_manager.get_adapter("MCP")
        if adapter is None or not self._is_connected(adapter):
            return None

        value = adapter.read_register(unit, register, length=length, reg_bytes=reg_bytes, byte_order=byte_order)
        if value is None:
            return None
        return self._mask(value, length)

    def _write(self, unit: int, register: int, data: int, reg_bytes: int = 1, byte_order: str = "little") -> bool:
        """Register write callback for StatusDecoder; False when MCP is not connected."""
        adapter = self.app.device_manager.get_adapter("MCP")
        if adapter is None or not self._is_connected(adapter):
            return False
        return bool(adapter.write_register(unit, register, data, reg_bytes=reg_bytes, byte_order=byte_order))

    def _is_adapter_connected(self) -> bool:
        """True when the MCP adapter exists and reports a connection."""
        adapter = self.app.device_manager.get_adapter("MCP")
        if adapter is None:
            return False
        return self._is_connected(adapter)

    @staticmethod
    def _is_connected(adapter) -> bool:
        """Check is_connected() when the adapter has it, otherwise fall back to the raw mcp handle."""
        check_fn = getattr(adapter, "is_connected", None)
        if callable(check_fn):
            try:
                return bool(check_fn())
            except Exception:
                return False

        mcp = getattr(adapter, "mcp", None)
        return mcp is not None

    def _set_panel_enabled(self, enabled: bool):
        """Enable or disable the refresh button and every status table (no-op when unchanged)."""
        if self._panel_enabled == enabled:
            return

        self._panel_enabled = enabled
        button_state = tk.NORMAL if enabled else tk.DISABLED
        self.refresh_button.configure(state=button_state)

        state_flag = "!disabled" if enabled else "disabled"
        for table in list(self.bq_sections.values()) + list(self.fg_sections.values()):
            table.state([state_flag])
