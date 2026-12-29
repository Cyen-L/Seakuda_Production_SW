"""PyQt5 widgets for the engineer window, matching the BTS controls."""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog,
                             QGridLayout, QGroupBox, QHeaderView, QLabel,
                             QLineEdit, QPushButton, QSizePolicy, QTableWidget,
                             QTableWidgetItem, QVBoxLayout)

import bps
from devices import list_usb_relay_devices
from engineer.device_types import ARDUINO_VID, DEVICE_TYPES, RLB_USB_HID_PARAMS


class EngineerStepTable(QTableWidget):
    """The live step table on the Run page (the BTS column layout)."""

    COLUMNS = ("Timestamp", "Step", "Test Item", "Description", "Lower Limit",
               "Higher Limit", "Measurement", "Result")
    PASS_COLOUR = QColor("#c8e6c9")
    FAIL_COLOUR = QColor("#ffcdd2")
    NA_COLOUR = QColor("#fff9c4")
    _WIDTHS = {
        "Timestamp": 140,
        "Step": 50,
        "Test Item": 180,
        "Description": 240,
        "Lower Limit": 90,
        "Higher Limit": 90,
        "Measurement": 180,
        "Result": 70,
    }

    def __init__(self, parent=None):
        """Empty table with the fixed column set and per-column widths below."""
        super().__init__(0, len(self.COLUMNS), parent)
        self.setHorizontalHeaderLabels(list(self.COLUMNS))
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setAlternatingRowColors(False)
        self.verticalHeader().setVisible(False)
        for index, column in enumerate(self.COLUMNS):
            self.setColumnWidth(index, self._WIDTHS[column])
        self.horizontalHeader().setSectionResizeMode(len(self.COLUMNS) - 1,
                                                     QHeaderView.Fixed)

    def clear_rows(self):
        """Drop every row; called when a new run starts or a program is loaded."""
        self.setRowCount(0)

    def add_row(self, values):
        """Append one already-formatted row and colour it by its Result column."""
        row = self.rowCount()
        self.insertRow(row)
        for column, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            if column in (1, 7):
                item.setTextAlignment(Qt.AlignCenter)
            self.setItem(row, column, item)
        result = str(values[7] if len(values) > 7 else "N/A").upper()
        colour = {"PASS": self.PASS_COLOUR, "FAIL": self.FAIL_COLOUR}.get(
            result, self.NA_COLOUR)
        for column in range(len(self.COLUMNS)):
            self.item(row, column).setBackground(colour)
        self.scrollToBottom()


class ConnectionDialog(QDialog):
    """New Connection dialog: the BTS labels and parameter form in PyQt5."""

    # The form is rebuilt whenever the device type changes, so the dialog keeps
    # the state the rebuild needs (edited name? which channels?) on itself.

    def __init__(self, parent, ports, next_name_fn=None,
                 usb_relay_serials_fn=None, bps_channels_fn=None):
        """Build the form; `result` is (code, port, params, name) after Connect.

        The three *_fn hooks exist so a test can supply the port list, the relay
        serials and the CAN channels without touching real hardware.
        """
        super().__init__(parent)
        self.result = None
        self._next_name_fn = next_name_fn or (lambda code, params=None: code)
        self._usb_relay_serials_fn = usb_relay_serials_fn or list_usb_relay_devices
        self._bps_channels_fn = bps_channels_fn or bps.list_channels
        self._type_codes = list(DEVICE_TYPES.keys())
        self._name_edited = False
        self._rebuilding = False
        self._param_widgets = {}
        self._port_combo = None
        self._port_name_map = {}

        if isinstance(ports, dict):
            self._port_infos = dict(ports)
            self._ports = list(ports.keys())
        else:
            self._port_infos = {p: {} for p in ports}
            self._ports = list(ports)

        self.setWindowTitle("New Connection")
        self.setModal(True)
        self.setSizeGripEnabled(False)
        self._build_ui()
        self.device_combo.setCurrentIndex(0)
        self._on_device_selected()

    def _build_ui(self):
        """Device picker, editable name, an empty parameter group and the buttons."""
        layout = QVBoxLayout(self)

        type_row = QGridLayout()
        type_row.addWidget(QLabel("Device:"), 0, 0)
        self.device_combo = QComboBox()
        self.device_combo.setFixedWidth(280)
        self.device_combo.addItems([DEVICE_TYPES[c].label for c in self._type_codes])
        self.device_combo.currentIndexChanged.connect(self._on_device_selected)
        type_row.addWidget(self.device_combo, 0, 1)
        layout.addLayout(type_row)

        name_row = QGridLayout()
        name_row.addWidget(QLabel("Name:"), 0, 0)
        self.name_edit = QLineEdit()
        self.name_edit.setFixedWidth(200)
        self.name_edit.textEdited.connect(self._on_name_edited)
        name_row.addWidget(self.name_edit, 0, 1)
        layout.addLayout(name_row)

        self.param_group = QGroupBox("Parameters")
        self.param_layout = QGridLayout(self.param_group)
        layout.addWidget(self.param_group)

        button_row = QGridLayout()
        self.connect_btn = QPushButton("Connect")
        self.cancel_btn = QPushButton("Cancel")
        self.connect_btn.clicked.connect(self._on_connect)
        self.cancel_btn.clicked.connect(self.reject)
        button_row.setColumnStretch(0, 1)
        button_row.addWidget(self.connect_btn, 0, 1)
        button_row.addWidget(self.cancel_btn, 0, 2)
        layout.addLayout(button_row)

    def _selected_code(self):
        """The device code of the combo's current row; the first type if out of range."""
        idx = self.device_combo.currentIndex()
        if 0 <= idx < len(self._type_codes):
            return self._type_codes[idx]
        return self._type_codes[0]

    def _on_name_edited(self, _text=""):
        """The operator typed a name: stop overwriting it when the type changes."""
        self._name_edited = True

    def _on_device_selected(self, _index=None):
        """Rebuild the parameter form for the chosen type, keeping the name in step.

        The parameters differ per device type, so the whole grid is thrown away and
        built again. `_rebuilding` stops the combo signals fired while doing so from
        re-entering this handler.
        """
        if self._rebuilding:
            return
        self._rebuilding = True
        try:
            code = self._selected_code()
            device_type = DEVICE_TYPES[code]
            old_channels = self._channels_value()
            if code == "RLB" and old_channels is None:
                old_channels = self._default_param(device_type, "channels")

            self._clear_params()
            if not self._name_edited:
                hint = {"channels": old_channels} if code == "RLB" else {}
                self.name_edit.setText(self._next_name_fn(code, hint))
            self.name_edit.setEnabled(code != "MCP")

            row = 0
            if device_type.needs_port:
                is_usb_relay = code == "RLB" and int(old_channels or 8) == 8
                label = "Serial:" if is_usb_relay else "Port:"
                self.param_layout.addWidget(QLabel(label), row, 0)
                port_combo = QComboBox()
                port_combo.setFixedWidth(360)
                if is_usb_relay:
                    port_combo.setEditable(True)
                    options = list(self._usb_relay_serials_fn() or [])
                    port_combo.addItems([str(item) for item in options])
                    if options:
                        port_combo.setCurrentIndex(0)
                    else:
                        port_combo.setEditText("")
                else:
                    port_combo.setEditable(False)
                    labels = self._build_port_options(code)
                    port_combo.addItems(labels)
                    if labels:
                        default_idx = 0
                        if code == "RLB":
                            for idx, item in enumerate(labels):
                                if "CH343" in item.upper():
                                    default_idx = idx
                                    break
                        port_combo.setCurrentIndex(default_idx)
                self.param_layout.addWidget(port_combo, row, 1)
                self._port_combo = port_combo
                row += 1

            params = list(device_type.params)
            if code == "RLB" and int(old_channels or 8) == 8:
                params = [p for p in params if p.key in RLB_USB_HID_PARAMS]

            for param in params:
                self.param_layout.addWidget(QLabel(param.label + ":"), row, 0)
                if param.is_bool:
                    widget = QCheckBox()
                    widget.setChecked(bool(param.default))
                elif param.is_choice:
                    widget = QComboBox()
                    widget.setFixedWidth(240)
                    choices = [str(choice) for choice in param.choices]
                    widget.addItems(choices)
                    if param.key == "channels" and old_channels is not None:
                        initial = str(old_channels)
                        if initial in choices:
                            widget.setCurrentText(initial)
                    if code == "RLB" and param.key == "channels":
                        widget.currentTextChanged.connect(
                            lambda _text: self._on_device_selected())
                elif code == "BPS" and param.key == "channel":
                    widget = QComboBox()
                    widget.setFixedWidth(240)
                    try:
                        channels = [str(item) for item in self._bps_channels_fn() or []]
                    except Exception:
                        channels = []
                    if not channels:
                        channels = [str(param.default)]
                    widget.addItems(channels)
                    widget.setCurrentText(str(param.default)
                                          if str(param.default) in channels else channels[0])
                else:
                    widget = QLineEdit(str(param.default))
                    widget.setFixedWidth(240)
                self.param_layout.addWidget(widget, row, 1)
                self._param_widgets[param.key] = widget
                row += 1
        finally:
            self._rebuilding = False

    def _clear_params(self):
        """Drop every widget in the parameter grid and forget the saved references."""
        while self.param_layout.count():
            item = self.param_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._param_widgets = {}
        self._port_combo = None

    def _channels_value(self):
        """The channels combo's current value, or None when there is no such widget."""
        widget = self._param_widgets.get("channels")
        if isinstance(widget, QComboBox):
            text = widget.currentText().strip()
            return int(text) if text.isdigit() else 8
        return None

    @staticmethod
    def _default_param(device_type, key):
        """The declared default for one parameter of a device type, else None."""
        for param in device_type.params:
            if param.key == key:
                return param.default
        return None

    @staticmethod
    def _is_arduino(info):
        """True for a port whose USB vendor id says it is an Arduino board."""
        return info.get("vid") == ARDUINO_VID

    def _build_port_options(self, code):
        """The port combo's display labels, with Arduino ports first for RMC.

        Labels carry the model for readability; _port_name_map translates a label
        back to the bare port name that gets connected.
        """
        port_names = list(self._ports)
        if code == "RMC":
            arduino = [n for n in port_names
                       if self._is_arduino(self._port_infos.get(n, {}))]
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

    def _widget_text(self, widget):
        """The typed value of any of the three parameter widget types."""
        if isinstance(widget, QLineEdit):
            return widget.text()
        if isinstance(widget, QComboBox):
            return widget.currentText()
        if isinstance(widget, QCheckBox):
            return bool(widget.isChecked())
        return None

    def _on_connect(self):
        """Collect the form into `result` and accept; bad numbers fall back to defaults.

        The 8-channel USB relay is addressed by its serial number rather than a COM
        port, so in that case the combo's text is passed through untouched.
        """
        code = self._selected_code()
        device_type = DEVICE_TYPES[code]
        is_usb_relay = (
            code == "RLB"
            and "channels" in self._param_widgets
            and int(self._widget_text(self._param_widgets["channels"]) or 8) == 8
        )
        port = None
        if device_type.needs_port and self._port_combo is not None:
            displayed = self._port_combo.currentText()
            port = displayed if is_usb_relay else self._port_name_map.get(
                displayed, displayed)

        params = {}
        for param in device_type.params:
            widget = self._param_widgets.get(param.key)
            if widget is None:
                continue
            if param.is_bool:
                params[param.key] = bool(widget.isChecked())
            else:
                text = self._widget_text(widget)
                try:
                    params[param.key] = param.parse(text)
                except (ValueError, TypeError):
                    params[param.key] = param.default

        hint = {"channels": params.get("channels")} if code == "RLB" else {}
        name = self.name_edit.text().strip() or self._next_name_fn(code, hint)
        self.result = (code, port, params, name)
        self.accept()
