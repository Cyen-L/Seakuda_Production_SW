"""New Connection dialog that dynamically shows device parameters."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from app.services.device_types import ARDUINO_VID, DEVICE_TYPES, RLB_USB_HID_PARAMS
from infrastructure.bic2200 import list_available_channels
from infrastructure.usb_relay8 import list_usb_relay_devices


class ConnectionDialog:
    """Modal dialog to choose a device type and enter its connection parameters.

    After the dialog closes, ``result`` holds ``(device_type_code, port, params, name)``
    or ``None`` if the user cancelled.
    """

    def __init__(self, parent, ports, next_name_fn=None):
        """Build the modal dialog, block until it closes, then expose the result."""
        self.result = None
        self._next_name_fn = next_name_fn or (lambda code, params=None: code)
        self._type_codes = list(DEVICE_TYPES.keys())
        self._name_edited = False

        # ports: {port_name: info_dict} or a plain list of port names (compat).
        if isinstance(ports, dict):
            self._port_infos = dict(ports)
            self._ports = list(ports.keys())
        else:
            self._port_infos = {p: {} for p in ports}
            self._ports = list(ports)

        self._port_name_map = {}

        self.window = tk.Toplevel(parent)
        self.window.title("New Connection")
        self.window.transient(parent)
        self.window.resizable(False, False)

        self._build_ui()

        self.window.grab_set()
        self.window.wait_window()

    def _build_ui(self):
        """Create the device-type dropdown, name entry, dynamic parameter frame and buttons."""
        pad = {"padx": 8, "pady": 6}

        type_frame = ttk.Frame(self.window)
        type_frame.pack(fill=tk.X, **pad)
        ttk.Label(type_frame, text="Device:").pack(side=tk.LEFT)
        self.device_type_var = tk.StringVar()
        self.device_combo = ttk.Combobox(type_frame, textvariable=self.device_type_var, state="readonly", width=30)
        self.device_combo["values"] = [DEVICE_TYPES[c].label for c in self._type_codes]
        self.device_combo.pack(side=tk.LEFT, padx=5)
        self.device_combo.bind("<<ComboboxSelected>>", self._on_device_selected)

        name_frame = ttk.Frame(self.window)
        name_frame.pack(fill=tk.X, **pad)
        ttk.Label(name_frame, text="Name:").pack(side=tk.LEFT)
        self.name_var = tk.StringVar()
        self.name_entry = ttk.Entry(name_frame, textvariable=self.name_var, width=22)
        self.name_entry.pack(side=tk.LEFT, padx=5)
        self.name_entry.bind("<KeyRelease>", self._on_name_edited)

        self.param_frame = ttk.LabelFrame(self.window, text="Parameters")
        self.param_frame.pack(fill=tk.BOTH, expand=True, **pad)
        self._param_vars = {}

        button_frame = ttk.Frame(self.window)
        button_frame.pack(fill=tk.X, **pad)
        ttk.Button(button_frame, text="Cancel", command=self.window.destroy).pack(side=tk.RIGHT)
        ttk.Button(button_frame, text="Connect", command=self._on_connect).pack(side=tk.RIGHT, padx=5)

        self.device_combo.current(0)
        self._on_device_selected()

    def _selected_code(self) -> str:
        """Return the device type code selected in the dropdown."""
        idx = self.device_combo.current()
        if 0 <= idx < len(self._type_codes):
            return self._type_codes[idx]
        return self._type_codes[0]

    def _on_name_edited(self, _=None):
        """Mark the name as user-edited so type changes stop overwriting it."""
        self._name_edited = True

    @staticmethod
    def _is_arduino(info: dict) -> bool:
        """True when the port descriptor carries the Arduino USB vendor ID."""
        return info.get("vid") == ARDUINO_VID

    def _build_port_options(self, code: str) -> list[str]:
        """Return display labels for the port dropdown, Arduino ports first for RMC."""
        port_names = list(self._ports)
        if code == "RMC":
            arduino = [n for n in port_names if self._is_arduino(self._port_infos.get(n, {}))]
            others = [n for n in port_names if n not in arduino]
            ordered = arduino + others
        else:
            ordered = port_names

        self._port_name_map = {}
        labels = []
        for name in ordered:
            info = self._port_infos.get(name, {})
            model = info.get("model", "Unknown")
            tag = " [Arduino]" if self._is_arduino(info) else ""
            label = f"{name} - {model}{tag}" if model != "Unknown" else f"{name}{tag}"
            labels.append(label)
            self._port_name_map[label] = name
        return labels

    @staticmethod
    def _default_param(device_type, key):
        """Return the default value of a device type parameter, or None when unknown."""
        for param in device_type.params:
            if param.key == key:
                return param.default
        return None

    def _on_device_selected(self, _=None):
        """Rebuild the parameter form for the selected device type and refresh the default name."""
        code = self._selected_code()
        device_type = DEVICE_TYPES[code]

        # Preserve the currently-selected channels (RLB) before the form is rebuilt.
        old_channels_var = self._param_vars.get("channels")
        channels_value = old_channels_var.get() if old_channels_var is not None else None
        if code == "RLB" and channels_value is None:
            channels_value = self._default_param(device_type, "channels")

        for child in self.param_frame.winfo_children():
            child.destroy()
        self._param_vars = {}

        if not self._name_edited:
            params_hint = {"channels": channels_value} if code == "RLB" else {}
            self.name_var.set(self._next_name_fn(code, params_hint))

        # MCP is a single device with a fixed name.
        if code == "MCP":
            self.name_entry.config(state="disabled")
        else:
            self.name_entry.config(state="normal")

        row = 0

        # RLB with 8 channels is a USB HID board addressed by its serial number;
        # 32 channels uses a Modbus serial port.
        if device_type.needs_port:
            is_usb_relay = code == "RLB" and int(channels_value or 8) == 8
            field_label = "Serial:" if is_usb_relay else "Port:"
            ttk.Label(self.param_frame, text=field_label).grid(row=row, column=0, sticky=tk.W, padx=4, pady=2)
            port_var = tk.StringVar()
            # A serial can be typed in when the board is not currently enumerable.
            combo_state = tk.NORMAL if is_usb_relay else "readonly"
            port_combo = ttk.Combobox(self.param_frame, textvariable=port_var, state=combo_state, width=40)
            if is_usb_relay:
                options = list_usb_relay_devices()
                port_combo["values"] = options
                if options:
                    port_combo.current(0)
            else:
                labels = self._build_port_options(code)
                port_combo["values"] = labels
                if labels:
                    default_idx = 0
                    if code == "RLB":
                        for i, label in enumerate(labels):
                            if "CH343" in label.upper():
                                default_idx = i
                                break
                    port_combo.current(default_idx)
            port_combo.grid(row=row, column=1, sticky=tk.W, padx=4, pady=2)
            self._param_vars["port"] = port_var
            row += 1

        params = list(device_type.params)
        if code == "RLB" and int(channels_value or 8) == 8:
            # A USB HID board has no Modbus slave address/baudrate; hide those.
            params = [param for param in params if param.key in RLB_USB_HID_PARAMS]

        for param in params:
            ttk.Label(self.param_frame, text=param.label + ":").grid(row=row, column=0, sticky=tk.W, padx=4, pady=2)
            if param.is_bool:
                var = tk.BooleanVar(value=bool(param.default))
                ttk.Checkbutton(self.param_frame, variable=var).grid(row=row, column=1, sticky=tk.W, padx=4, pady=2)
            elif param.is_choice:
                initial = str(channels_value) if (param.key == "channels" and channels_value is not None) else str(param.default)
                var = tk.StringVar(value=initial)
                combo = ttk.Combobox(self.param_frame, textvariable=var, state="readonly", width=28)
                choices = [str(c) for c in param.choices]
                combo["values"] = choices
                if var.get() not in choices:
                    var.set(choices[0])
                combo.grid(row=row, column=1, sticky=tk.W, padx=4, pady=2)
                if code == "RLB" and param.key == "channels":
                    combo.bind("<<ComboboxSelected>>", self._on_device_selected)
            elif code == "BPS" and param.key == "channel":
                var = tk.StringVar(value=str(param.default))
                combo = ttk.Combobox(self.param_frame, textvariable=var, state="readonly", width=28)
                channels = list_available_channels()
                if not channels:
                    channels = [str(param.default)]
                combo["values"] = channels
                if var.get() not in channels:
                    var.set(channels[0])
                combo.grid(row=row, column=1, sticky=tk.W, padx=4, pady=2)
            else:
                var = tk.StringVar(value=str(param.default))
                ttk.Entry(self.param_frame, textvariable=var, width=28).grid(row=row, column=1, sticky=tk.W, padx=4, pady=2)
            self._param_vars[param.key] = var
            row += 1

    def _on_connect(self):
        """Collect the form values into self.result and close the dialog."""
        code = self._selected_code()
        device_type = DEVICE_TYPES[code]

        is_usb_relay = (
            code == "RLB"
            and self._param_vars.get("channels") is not None
            and int(self._param_vars["channels"].get() or 8) == 8
        )

        port = None
        if device_type.needs_port and "port" in self._param_vars:
            display_value = self._param_vars["port"].get()
            port = display_value if is_usb_relay else self._port_name_map.get(display_value)

        params = {}
        for param in device_type.params:
            var = self._param_vars.get(param.key)
            if var is None:
                continue
            if param.is_bool:
                params[param.key] = bool(var.get())
            else:
                try:
                    params[param.key] = param.parse(var.get())
                except (ValueError, TypeError):
                    params[param.key] = param.default

        params_hint = {"channels": params.get("channels")} if code == "RLB" else {}
        name = self.name_var.get().strip() or self._next_name_fn(code, params_hint)
        self.result = (code, port, params, name)
        self.window.destroy()
