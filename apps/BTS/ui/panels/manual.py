# ./ui/panels/manual.py
"""Manual device control panel.

Lets the operator pick a connected device and drive it directly with
type-specific buttons (BPS / RLB / RMC / ELD / PSU / MCP).
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from app.events import EventBus


class ManualPanel:
    """Manual control page for connected devices."""

    # Longest-prefix-safe ordering: RLB before RMC, etc.
    DEVICE_CODES = ("DMM", "PSU", "ELD", "PWA", "UPS", "RLB", "RMC", "MCP", "BPS")

    def __init__(self, parent, app):
        """Build the panel, subscribe to connection changes and list connected devices."""
        self.app = app
        self.tab = ttk.Frame(parent)
        self._device_types: dict[str, str] = {}
        self._build_ui()
        self._register_events()
        self.refresh_devices()

    # ---------- UI construction ----------

    def _build_ui(self):
        """Create the device selector, the control container and the result log."""
        pad = {"padx": 8, "pady": 8}

        top = ttk.Frame(self.tab)
        top.pack(fill=tk.X, **pad)
        ttk.Label(top, text="Device:").pack(side=tk.LEFT)
        self.device_var = tk.StringVar()
        self.device_combo = ttk.Combobox(top, textvariable=self.device_var, state="readonly", width=30)
        self.device_combo.pack(side=tk.LEFT, padx=5)
        self.device_combo.bind("<<ComboboxSelected>>", self._on_device_selected)
        ttk.Button(top, text="Refresh", command=self.refresh_devices).pack(side=tk.LEFT, padx=5)

        self.control_frame = ttk.LabelFrame(self.tab, text="Controls")
        self.control_frame.pack(fill=tk.X, **pad)

        result_frame = ttk.LabelFrame(self.tab, text="Result")
        result_frame.pack(fill=tk.BOTH, expand=True, **pad)
        self.result_text = tk.Text(result_frame, height=10, state=tk.DISABLED)
        self.result_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb = ttk.Scrollbar(result_frame, orient=tk.VERTICAL, command=self.result_text.yview)
        self.result_text.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

    def _register_events(self):
        """Refresh the device list whenever devices connect or disconnect."""
        self.app.event_bus.subscribe(EventBus.DEVICE_CONNECTION_CHANGED, self._on_connection_changed)

    def _on_connection_changed(self, *args):
        """Connection-event handler that refreshes the device list on the UI thread."""
        self.app.ui_thread_invoke(self.refresh_devices)

    # ---------- Device list ----------

    def refresh_devices(self):
        """Rebuild the device dropdown from connected devices and reselect or clear the controls."""
        connected = self.app.app_state.get_connected_devices_snapshot()
        self._device_types = {}
        names = []
        for name in connected:
            code = self._device_type_of(name)
            if code:
                self._device_types[name] = code
                names.append(name)
        names.sort()

        self.device_combo["values"] = names
        current = self.device_var.get()
        if names:
            if current not in names:
                self.device_var.set(names[0])
            self._on_device_selected()
        else:
            self.device_var.set("")
            self._clear_controls()

    def _device_type_of(self, name):
        """Return the device type code matching the device name prefix, or None."""
        upper = (name or "").upper()
        for code in self.DEVICE_CODES:
            if upper.startswith(code):
                return code
        return None

    def _on_device_selected(self, _=None):
        """Rebuild the control area with the builder for the selected device type."""
        self._clear_controls()
        name = self.device_var.get()
        code = self._device_types.get(name)
        if not code:
            return
        builder = getattr(self, f"_build_{code.lower()}_controls", None)
        if builder is None:
            ttk.Label(self.control_frame, text=f"Manual control not implemented for {code}").grid(
                row=0, column=0, sticky=tk.W, padx=8, pady=8
            )
        else:
            builder(name)

    def _clear_controls(self):
        """Destroy every widget currently in the control container."""
        for child in self.control_frame.winfo_children():
            child.destroy()

    # ---------- Helpers ----------

    def _adapter(self, name):
        """Return the adapter for a connected device name."""
        return self.app.device_manager.get_adapter(name)

    def _entry(self, parent, label, default, row, col=0, width=10):
        """Create a label + entry pair at the given grid position and return its StringVar."""
        ttk.Label(parent, text=label).grid(row=row, column=col, sticky=tk.W, padx=4, pady=2)
        var = tk.StringVar(value=str(default))
        ttk.Entry(parent, textvariable=var, width=width).grid(row=row, column=col + 1, sticky=tk.W, padx=4, pady=2)
        return var

    def _button(self, parent, text, command, row, col, colspan=2):
        """Create a button at the given grid position."""
        ttk.Button(parent, text=text, command=command).grid(
            row=row, column=col, columnspan=colspan, sticky=tk.W, padx=4, pady=2
        )

    def _log_result(self, text):
        """Append a line to the read-only result text box."""
        self.result_text.configure(state=tk.NORMAL)
        self.result_text.insert(tk.END, text + "\n")
        self.result_text.see(tk.END)
        self.result_text.configure(state=tk.DISABLED)

    def _run(self, name, action, fn):
        """Run a manual action, log the outcome, and never raise into Tk."""
        try:
            value = fn()
            msg = f"[{name}] {action} -> {value}"
            self._log_result(msg)
            self.app.log(f"[ManualPanel] {msg}", "INFO")
        except Exception as exc:
            msg = f"[{name}] {action} failed: {exc}"
            self._log_result(msg)
            self.app.log(f"[ManualPanel] {msg}", "ERROR")

    # ---------- SCPI devices (PSU / ELD) ----------

    def _build_psu_controls(self, name):
        """Build SCPI controls for a power supply (OUTP output command, voltage settable)."""
        self._scpi_controls(name, output_cmd="OUTP", supports_voltage=True)

    def _build_eld_controls(self, name):
        """Build SCPI controls for an electric load (INP input command, no voltage setpoint)."""
        self._scpi_controls(name, output_cmd="INP", supports_voltage=False)

    def _scpi_controls(self, name, output_cmd, supports_voltage):
        """Build voltage/current setpoints, output toggle and measurement buttons for a SCPI device."""
        frame = self.control_frame
        row = 0

        voltage_var = None
        if supports_voltage:
            voltage_var = self._entry(frame, "Voltage (V)", "0", row)
            self._button(frame, "Set Voltage", lambda: self._run(name, "set voltage", lambda: self._scpi_set(name, f"VOLT {voltage_var.get()}")), row, 2)
            row += 1

        current_var = self._entry(frame, "Current (A)", "1", row)
        self._button(frame, "Set Current", lambda: self._run(name, "set current", lambda: self._scpi_set(name, f"CURR {current_var.get()}")), row, 2)
        row += 1

        self._button(frame, "Output ON", lambda: self._run(name, "output ON", lambda: self._scpi_set(name, f"{output_cmd} ON")), row, 0)
        self._button(frame, "Output OFF", lambda: self._run(name, "output OFF", lambda: self._scpi_set(name, f"{output_cmd} OFF")), row, 2)
        row += 1

        self._button(frame, "Read Voltage", lambda: self._run(name, "read voltage", lambda: self._scpi_query(name, "MEAS:VOLT?")), row, 0)
        self._button(frame, "Read Current", lambda: self._run(name, "read current", lambda: self._scpi_query(name, "MEAS:CURR?")), row, 2)
        row += 1

    def _scpi_set(self, name, command):
        """Send a SCPI write command and report OK."""
        self._adapter(name).write(command)
        return "OK"

    def _scpi_query(self, name, command):
        """Send a SCPI query and return the response."""
        return self._adapter(name).query(command)

    # ---------- RMC (Arduino relay module controller) ----------

    def _build_rmc_controls(self, name):
        """Build temperature/status queries and relay ON/OFF buttons for the Arduino RMC."""
        frame = self.control_frame
        row = 0

        self._button(frame, "Read Temperature", lambda: self._run(name, "read temperature", lambda: self._scpi_query(name, "TEMP")), row, 0)
        self._button(frame, "Read Raw Temp", lambda: self._run(name, "read raw temp", lambda: self._scpi_query(name, "RAW_TEMP")), row, 2)
        row += 1
        self._button(frame, "Status", lambda: self._run(name, "status", lambda: self._scpi_query(name, "STATUS")), row, 0)
        row += 1

        channel_var = self._entry(frame, "Channel (2-6)", "2", row)
        row += 1
        self._button(frame, "Relay ON", lambda: self._run(name, "relay ON", lambda: self._scpi_set(name, f"ON{channel_var.get().strip()}")), row, 0)
        self._button(frame, "Relay OFF", lambda: self._run(name, "relay OFF", lambda: self._scpi_set(name, f"OFF{channel_var.get().strip()}")), row, 2)
        row += 1

    # ---------- RLB (relay box) ----------

    def _build_rlb_controls(self, name):
        """Build channel ON/OFF/read and all-OFF controls for a relay box."""
        frame = self.control_frame
        row = 0

        channel_var = self._entry(frame, "Channel", "1", row)
        row += 1
        self._button(frame, "Channel ON", lambda: self._run(name, "channel ON", lambda: self._rlb_set(name, channel_var, True)), row, 0)
        self._button(frame, "Channel OFF", lambda: self._run(name, "channel OFF", lambda: self._rlb_set(name, channel_var, False)), row, 2)
        row += 1
        self._button(frame, "Read Channel", lambda: self._run(name, "read channel", lambda: self._rlb_read(name, channel_var)), row, 0)
        row += 1
        self._button(frame, "All OFF", lambda: self._run(name, "all OFF", lambda: self._rlb_all(name, False)), row, 0)
        row += 1

    def _with_relay(self, name, fn):
        """Run fn(adapter) opening/closing the adapter when it is lazy per step."""
        adapter = self._adapter(name)
        lazy = getattr(adapter, "lazy_per_step", False)
        if lazy:
            adapter.open()
        try:
            return fn(adapter)
        finally:
            if lazy:
                adapter.close()

    def _rlb_set(self, name, channel_var, on):
        """Switch a relay channel and return the read-back state as a string."""
        channel = int(channel_var.get())
        state = self._with_relay(name, lambda a: (a.set_channel(channel, on), a.read_channel(channel))[1])
        return f"channel {channel} = {state}"

    def _rlb_read(self, name, channel_var):
        """Read the selected relay channel state."""
        channel = int(channel_var.get())
        return self._with_relay(name, lambda a: a.read_channel(channel))

    def _rlb_all(self, name, on):
        """Switch all relay channels at once."""
        self._with_relay(name, lambda a: a.set_all(on))
        return "OK"

    # ---------- MCP (I2C) ----------

    def _build_mcp_controls(self, name):
        """Build unit/register read and write controls for the MCP2221 I2C bridge."""
        frame = self.control_frame
        row = 0

        unit_var = self._entry(frame, "Unit (0x..)", "0x08", row)
        reg_var = self._entry(frame, "Register (0x..)", "0x00", row + 1)
        row += 2

        length_var = self._entry(frame, "Length", "1", row)
        self._button(frame, "Read Register", lambda: self._run(name, "read register", lambda: self._mcp_read(name, unit_var, reg_var, length_var)), row, 2)
        row += 1

        data_var = self._entry(frame, "Data", "0", row)
        self._button(frame, "Write Register", lambda: self._run(name, "write register", lambda: self._mcp_write(name, unit_var, reg_var, data_var)), row, 2)
        row += 1

    def _mcp_read(self, name, unit_var, reg_var, length_var):
        """Read a register from the I2C target entered in the form."""
        unit = int(unit_var.get(), 0)
        reg = int(reg_var.get(), 0)
        length = int(length_var.get())
        return self._adapter(name).read_register(unit, reg, length)

    def _mcp_write(self, name, unit_var, reg_var, data_var):
        """Write a byte to the I2C target entered in the form; returns OK or FAILED."""
        unit = int(unit_var.get(), 0)
        reg = int(reg_var.get(), 0)
        data = int(data_var.get(), 0)
        ok = self._adapter(name).write_register(unit, reg, data)
        return "OK" if ok else "FAILED"

    # ---------- BPS (CANbus) ----------

    def _build_bps_controls(self, name):
        """Build CAN command read/write controls for a bidirectional power supply."""
        frame = self.control_frame
        row = 0

        cmd_var = self._entry(frame, "Cmd (0x..)", "0x0000", row)
        row += 1

        value_var = self._entry(frame, "Value", "0", row)
        bytes_var = self._entry(frame, "Data bytes", "1", row, col=2)
        self._button(frame, "Write", lambda: self._run(name, "write", lambda: self._bps_write(name, cmd_var, value_var, bytes_var)), row, 4)
        row += 1

        read_bytes_var = self._entry(frame, "Read bytes", "2", row)
        self._button(frame, "Read", lambda: self._run(name, "read", lambda: self._bps_read(name, cmd_var, read_bytes_var)), row, 2)
        row += 1

    def _with_bps(self, name, fn):
        """Open the BPS per operation and close it afterwards (multiple instances interfere)."""
        adapter = self._adapter(name)
        adapter.open()
        try:
            return fn(adapter)
        finally:
            adapter.close()

    def _bps_write(self, name, cmd_var, value_var, bytes_var):
        """Parse the form values and send one BPS write command."""
        cmd = int(cmd_var.get(), 0)
        value = int(value_var.get(), 0)
        data_bytes = int(bytes_var.get())
        self._with_bps(name, lambda a: a.write_command(cmd, value, data_bytes))
        return "OK"

    def _bps_read(self, name, cmd_var, bytes_var):
        """Parse the form values and send one BPS read command."""
        cmd = int(cmd_var.get(), 0)
        data_bytes = int(bytes_var.get())
        return self._with_bps(name, lambda a: a.read_command(cmd, data_bytes))
