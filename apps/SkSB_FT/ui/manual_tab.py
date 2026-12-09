"""The Manual page: move one instrument by hand, on an engineer build only.

Bringing a rig up is not a test run - it is asking "is the supply at 48 V", "does
relay 3 click", "what does the FG answer at 0x3E". BTS has that page and the operator
station deliberately does not; this is the same idea built on FT's own device layer,
so a bench session drives exactly the instruments and the code path a run will.

Only FT-Eng adds this page (main_window), so an operator package does not contain it.
Each panel appears when the selected device can do that job:

  Instrument   write / query / read - anything that answers SCPI or plain text
  Relay        one channel on, off, read; all on, all off
  MCP          register read / write through the MCP2221 bridge
  BPS          one raw CAN command, write or read, like BPS_WRITE / BPS_READ

Everything blocks for as long as the instrument takes and logs its answer below; a
failed call is reported there too, never as a popup that stops the session.
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (QComboBox, QFormLayout, QGridLayout, QGroupBox,
                             QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                             QPushButton, QSpinBox, QVBoxLayout, QWidget)

import manager


def _as_int(text, default=None):
    """'0x3E' or '62' as an int; `default` when the box is empty."""
    value = (text or '').strip()
    if not value:
        return default
    return int(value, 0)


class ManualTab(QWidget):
    """One device at a time, with the controls that device supports."""

    def __init__(self, station, parent=None):
        super().__init__(parent)
        self.station = station

        root = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel("Device"))
        self._device_combo = QComboBox()
        self._device_combo.setMinimumWidth(160)
        self._device_combo.currentIndexChanged.connect(self._on_device_changed)
        top.addWidget(self._device_combo)

        self._state = QLabel("")
        top.addWidget(self._state)
        top.addStretch(1)

        self._refresh_button = QPushButton("Refresh")
        self._refresh_button.clicked.connect(self.refresh_devices)
        top.addWidget(self._refresh_button)
        root.addLayout(top)

        self._instrument_group, self._instrument = self._build_instrument()
        root.addWidget(self._instrument_group)

        self._relay_group, self._relay = self._build_relay()
        root.addWidget(self._relay_group)

        self._mcp_group, self._mcp = self._build_mcp()
        root.addWidget(self._mcp_group)

        self._bps_group, self._bps = self._build_bps()
        root.addWidget(self._bps_group)

        self._output = QPlainTextEdit()
        self._output.setReadOnly(True)
        root.addWidget(self._output, 1)

        self.station.program_ready.connect(lambda _payload: self.refresh_devices())
        self.station.connection_changed.connect(lambda _state: self._refresh_state())
        self.refresh_devices()

    # -- panels ---------------------------------------------------------

    def _build_instrument(self):
        group = QGroupBox("Instrument")
        grid = QGridLayout()
        self._command = QLineEdit()
        self._command.setPlaceholderText("e.g. *IDN?   VOLT 48   :MEASure:VOLTage:DC?")
        grid.addWidget(self._command, 0, 0, 1, 4)

        write = QPushButton("Write")
        write.clicked.connect(self._write_command)
        query = QPushButton("Query")
        query.clicked.connect(self._query_command)
        read = QPushButton("Read")
        read.clicked.connect(self._read_command)
        grid.addWidget(write, 1, 0)
        grid.addWidget(query, 1, 1)
        grid.addWidget(read, 1, 2)
        grid.setColumnStretch(3, 1)
        group.setLayout(grid)
        return group, {'write': write, 'query': query, 'read': read}

    def _build_relay(self):
        group = QGroupBox("Relay")
        row = QHBoxLayout()
        row.addWidget(QLabel("Channel"))
        self._channel = QSpinBox()
        self._channel.setRange(1, 8)
        row.addWidget(self._channel)

        on = QPushButton("On")
        on.clicked.connect(lambda: self._relay_set(True))
        off = QPushButton("Off")
        off.clicked.connect(lambda: self._relay_set(False))
        read = QPushButton("Read")
        read.clicked.connect(self._relay_read)
        all_on = QPushButton("All On")
        all_on.clicked.connect(lambda: self._relay_all(True))
        all_off = QPushButton("All Off")
        all_off.clicked.connect(lambda: self._relay_all(False))
        for button in (on, off, read, all_on, all_off):
            row.addWidget(button)
        row.addStretch(1)
        group.setLayout(row)
        return group, {'on': on, 'off': off, 'read': read,
                       'all_on': all_on, 'all_off': all_off}

    def _build_mcp(self):
        group = QGroupBox("MCP register")
        grid = QGridLayout()
        grid.addWidget(QLabel("Unit"), 0, 0)
        self._mcp_unit = QLineEdit("0x08")
        self._mcp_unit.setMaximumWidth(80)
        grid.addWidget(self._mcp_unit, 0, 1)
        grid.addWidget(QLabel("Register"), 0, 2)
        self._mcp_register = QLineEdit("0x3E")
        self._mcp_register.setMaximumWidth(90)
        grid.addWidget(self._mcp_register, 0, 3)
        grid.addWidget(QLabel("Length"), 0, 4)
        self._mcp_length = QSpinBox()
        self._mcp_length.setRange(1, 32)
        grid.addWidget(self._mcp_length, 0, 5)

        grid.addWidget(QLabel("Value"), 1, 0)
        self._mcp_value = QLineEdit("0x0")
        grid.addWidget(self._mcp_value, 1, 1, 1, 2)

        read = QPushButton("Read")
        read.clicked.connect(self._mcp_read)
        write = QPushButton("Write")
        write.clicked.connect(self._mcp_write)
        grid.addWidget(read, 1, 3)
        grid.addWidget(write, 1, 4)
        grid.setColumnStretch(5, 1)
        group.setLayout(grid)
        return group, {'read': read, 'write': write}

    def _build_bps(self):
        group = QGroupBox("BPS (CAN)")
        row = QHBoxLayout()
        row.addWidget(QLabel("Command"))
        self._bps_command = QLineEdit("0x0000")
        self._bps_command.setMaximumWidth(100)
        row.addWidget(self._bps_command)
        row.addWidget(QLabel("Value"))
        self._bps_value = QLineEdit("0")
        self._bps_value.setMaximumWidth(80)
        row.addWidget(self._bps_value)
        row.addWidget(QLabel("Data bytes"))
        self._bps_bytes = QSpinBox()
        self._bps_bytes.setRange(1, 8)
        self._bps_bytes.setValue(2)
        row.addWidget(self._bps_bytes)

        write = QPushButton("Write")
        write.clicked.connect(self._bps_write)
        read = QPushButton("Read")
        read.clicked.connect(self._bps_read)
        row.addWidget(write)
        row.addWidget(read)
        row.addStretch(1)
        group.setLayout(row)
        return group, {'write': write, 'read': read}

    # -- device selection -----------------------------------------------

    def refresh_devices(self):
        """One row per instrument the loaded program names, plus the MCP bridge."""
        previous = self._device_combo.currentText()
        names = [token for token in self.station.device_tokens
                 if not token.lower().startswith('mcp:')]
        if any(token.lower().startswith('mcp:') for token in self.station.device_tokens):
            names.append('MCP')
        self._device_combo.blockSignals(True)
        self._device_combo.clear()
        self._device_combo.addItems(names)
        if previous in names:
            self._device_combo.setCurrentText(previous)
        self._device_combo.blockSignals(False)
        self._on_device_changed()

    def _adapter(self):
        name = self._device_combo.currentText().strip()
        if not name:
            return None
        return self.station.manager.get_adapter(name)

    def _on_device_changed(self, *_args):
        adapter = self._adapter()
        name = self._device_combo.currentText()
        is_mcp = name == 'MCP'
        is_relay = adapter is not None and hasattr(adapter, 'set_channel')
        is_bps = adapter is not None and hasattr(adapter, 'write_command')
        has_scpi = adapter is not None and hasattr(adapter, 'query')

        self._instrument_group.setVisible(has_scpi and not is_mcp)
        self._relay_group.setVisible(is_relay)
        self._mcp_group.setVisible(is_mcp)
        self._bps_group.setVisible(is_bps)

        if is_relay:
            channels = manager.relay_channel_count(name, default=8)
            self._channel.setRange(1, channels)

        if is_mcp:
            token = next((t for t in self.station.device_tokens
                          if t.lower().startswith('mcp:')), '')
            address = token.split(':', 1)[1] if ':' in token else '0x08'
            if address and self._mcp_unit.text().strip() in ('', '0x08'):
                self._mcp_unit.setText(address)

        self._refresh_state()

    def _refresh_state(self):
        name = self._device_combo.currentText().strip()
        if not name:
            self._state.setText("No program loaded")
            return
        if name == 'MCP':
            service = self.station.manager.get_adapter('MCP')
            connected = bool(service and service.is_connected())
        else:
            connected = self.station.manager.is_connected(name)
        self._state.setText("connected" if connected else "not connected")

    # -- actions --------------------------------------------------------

    def _run(self, label, fn):
        try:
            result = fn()
        except Exception as exc:
            self._log(f"{label}: {type(exc).__name__}: {exc}")
            return None
        self._log(f"{label}: {result if result not in (None, True) else 'ok'}")
        return result

    def _log(self, message):
        self._output.appendPlainText(message)

    def _write_command(self):
        adapter = self._adapter()
        command = self._command.text().strip()
        if adapter is None or not command:
            self._log("Write: no device or no command")
            return
        self._run(f"Write {command}", lambda: adapter.write(command))

    def _query_command(self):
        adapter = self._adapter()
        command = self._command.text().strip()
        if adapter is None or not command:
            self._log("Query: no device or no command")
            return
        self._run(f"Query {command}", lambda: adapter.query(command))

    def _read_command(self):
        adapter = self._adapter()
        if adapter is None:
            self._log("Read: no device")
            return
        self._run("Read", lambda: adapter.read())

    def _relay_set(self, on):
        adapter = self._adapter()
        channel = self._channel.value()
        if adapter is None:
            return
        self._run(f"Relay {channel} {'on' if on else 'off'}",
                  lambda: adapter.set_channel(channel, on))

    def _relay_read(self):
        adapter = self._adapter()
        channel = self._channel.value()
        if adapter is None:
            return
        self._run(f"Relay {channel} state", lambda: adapter.read_channel(channel))

    def _relay_all(self, on):
        adapter = self._adapter()
        if adapter is None:
            return
        self._run("All relays " + ("on" if on else "off"),
                  lambda: adapter.set_all(on))

    def _mcp_read(self):
        adapter = self.station.manager.get_adapter('MCP')
        if adapter is None:
            self._log("MCP read: the bridge is not up")
            return
        unit = _as_int(self._mcp_unit.text())
        register = _as_int(self._mcp_register.text())
        length = self._mcp_length.value()
        self._run(f"MCP read unit={unit:#04x} reg={register:#04x}",
                  lambda: adapter.read_register(unit, register, length))

    def _mcp_write(self):
        adapter = self.station.manager.get_adapter('MCP')
        if adapter is None:
            self._log("MCP write: the bridge is not up")
            return
        unit = _as_int(self._mcp_unit.text())
        register = _as_int(self._mcp_register.text())
        value = _as_int(self._mcp_value.text())
        self._run(f"MCP write unit={unit:#04x} reg={register:#04x} value={value:#x}",
                  lambda: adapter.write_register(unit, register, value))

    def _bps_write(self):
        adapter = self._adapter()
        if adapter is None:
            return
        command = _as_int(self._bps_command.text())
        value = _as_int(self._bps_value.text(), 0)
        data_bytes = self._bps_bytes.value()
        self._run(f"BPS write cmd={command:#06x} value={value}",
                  lambda: adapter.write_command(command, value, data_bytes))

    def _bps_read(self):
        adapter = self._adapter()
        if adapter is None:
            return
        command = _as_int(self._bps_command.text())
        data_bytes = self._bps_bytes.value()
        self._run(f"BPS read cmd={command:#06x}",
                  lambda: adapter.read_command(command, data_bytes))
