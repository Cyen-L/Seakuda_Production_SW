"""PyQt5 engineer panels laid out like the BTS pages."""

from __future__ import annotations

from datetime import datetime

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PyQt5.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog,
                             QGridLayout, QGroupBox, QHBoxLayout, QHeaderView,
                             QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                             QProgressBar, QPushButton, QSizePolicy, QSplitter,
                             QTableWidget, QTableWidgetItem, QTabWidget,
                             QVBoxLayout, QWidget)

from engineer.status_decoder import BQ_SECTIONS, FG_SECTIONS, StatusDecoder
from engineer.step_selection import select_steps
from engineer.widgets import ConnectionDialog, EngineerStepTable


def _make_table(columns, widths=None):
    """A read-only, row-selecting table with the given headers and column widths."""
    table = QTableWidget(0, len(columns))
    table.setHorizontalHeaderLabels(list(columns))
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setAlternatingRowColors(False)
    table.verticalHeader().setVisible(False)
    for index, column in enumerate(columns):
        width = (widths or {}).get(column, 120)
        table.setColumnWidth(index, width)
    return table


def _fill_table(table, rows):
    """Replace the table's contents with `rows`, then fit the columns to the text."""
    table.setRowCount(0)
    table.setRowCount(len(rows))
    for row_index, values in enumerate(rows):
        for column, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            table.setItem(row_index, column, item)
    table.resizeColumnsToContents()


def _selected_first_value(table):
    """The first column of the selected row, or None when nothing is selected."""
    rows = table.selectionModel().selectedRows() if table.selectionModel() else []
    if not rows:
        return None
    row = rows[0].row()
    item = table.item(row, 0)
    return item.text() if item is not None else None


class ConnectionPanel(QWidget):
    """Available ports and connected devices, as on the BTS Connection page."""

    def __init__(self, service, parent=None):
        """Build the page and paint the tables from the service's current state."""
        super().__init__(parent)
        self.service = service
        self._build_ui()
        service.ports_changed.connect(self._on_ports_changed)
        service.devices_changed.connect(self._on_devices_changed)
        self._update_port_table()
        self._update_device_table()

    def _build_ui(self):
        """Available ports on top, connected devices below, one button row each."""
        layout = QVBoxLayout(self)

        ports_group = QGroupBox("Available Ports")
        ports_layout = QHBoxLayout(ports_group)
        self.port_table = _make_table(("Port", "Manufacturer", "Model",
                                       "Serial Number"),
                                      {"Port": 180, "Manufacturer": 180,
                                       "Model": 180, "Serial Number": 180})
        self.port_table.setMinimumHeight(120)
        ports_layout.addWidget(self.port_table)
        layout.addWidget(ports_group)

        port_buttons = QHBoxLayout()
        port_buttons.addStretch(1)
        self.refresh_ports_btn = QPushButton("Refresh Ports")
        self.refresh_ports_btn.clicked.connect(self.service.refresh_ports_async)
        self.auto_connect_btn = QPushButton("Auto Connect")
        self.auto_connect_btn.clicked.connect(self._on_auto_connect)
        port_buttons.addWidget(self.refresh_ports_btn)
        port_buttons.addWidget(self.auto_connect_btn)
        layout.addLayout(port_buttons)

        devices_group = QGroupBox("Connected Devices")
        devices_layout = QHBoxLayout(devices_group)
        self.device_table = _make_table(("Device", "Parameter"),
                                        {"Device": 150, "Parameter": 520})
        self.device_table.itemSelectionChanged.connect(self._on_table_select)
        devices_layout.addWidget(self.device_table)
        layout.addWidget(devices_group, 1)

        button_row = QHBoxLayout()
        self.new_btn = QPushButton("New Connection")
        self.new_btn.clicked.connect(self._on_new_connection)
        self.disconnect_btn = QPushButton("Disconnect")
        self.disconnect_btn.setEnabled(False)
        self.disconnect_btn.clicked.connect(self._on_disconnect)
        button_row.addWidget(self.new_btn)
        button_row.addWidget(self.disconnect_btn)
        button_row.addStretch(1)
        layout.addLayout(button_row)

    def _on_table_select(self):
        """Disconnect stays greyed until a device row is selected."""
        self.disconnect_btn.setEnabled(bool(
            self.device_table.selectionModel().selectedRows()))

    def _on_refresh_ports(self):
        """Ask the service to re-enumerate ports in the background."""
        self.service.refresh_ports_async()

    def _on_ports_changed(self):
        """Background port scan finished: re-enable Auto Connect and repaint."""
        self.auto_connect_btn.setEnabled(True)
        self._update_port_table()

    def _on_devices_changed(self):
        """A device was connected or dropped: re-enable Auto Connect and repaint."""
        self.auto_connect_btn.setEnabled(True)
        self._update_device_table()

    def _on_auto_connect(self):
        """Grey the button so a second scan cannot be queued; the signal re-enables it."""
        self.auto_connect_btn.setEnabled(False)
        self.service.auto_connect_async()

    def _on_new_connection(self):
        """Ask for the connection parameters, then hand them to the service."""
        available = self.service.available_ports()
        dialog = ConnectionDialog(self, available,
                                  next_name_fn=self.service.next_device_name)
        if dialog.exec_() != QDialog.Accepted or not dialog.result:
            return
        code, port, params, name = dialog.result
        self.service.connect_device(name, code, port, params)

    def _on_disconnect(self):
        """Drop the selected device; log a warning when nothing is selected."""
        name = _selected_first_value(self.device_table)
        if not name:
            self.service.log("[ConnectionPanel] Disconnect blocked: "
                             "reason=no_selection", "WARNING")
            return
        self.service.disconnect_device(name)

    def _update_port_table(self):
        """List every known port, with whatever identification we have for it.

        A port that is already connected but no longer enumerated still appears, so a
        device in use never vanishes from the list.
        """
        available = self.service.available_ports()
        connected_ports = {}
        for value in self.service.connected_devices().values():
            if value.get('port'):
                connected_ports[value['port']] = value.get('info') or {}
        identified = dict(connected_ports)
        identified.update(available)
        rows = []
        for port in sorted(identified):
            info = identified[port] or {}
            rows.append((port,
                         info.get('manufacturer', 'Unknown'),
                         info.get('model', 'Unknown'),
                         info.get('serial_number', 'Unknown')))
        _fill_table(self.port_table, rows)

    def _update_device_table(self):
        """One row per connected device, sorted by name, with its parameters."""
        connected = self.service.connected_devices()
        rows = []
        for name in sorted(connected):
            rows.append((name, self._format_params(connected[name])))
        _fill_table(self.device_table, rows)
        self.device_table.resizeColumnToContents(0)
        self._on_table_select()

    @staticmethod
    def _format_params(device_info):
        """One line of 'key=value' pairs: USB serial (or port) first, then params."""
        port = device_info.get("port")
        params = device_info.get("params", {}) or {}
        info = device_info.get("info", {}) or {}
        parts = []
        if info.get("usb"):
            parts.append(f"serial={info['usb']}")
        elif port:
            parts.append(f"port={port}")
        for key, value in params.items():
            parts.append(f"{key}={value}")
        return ", ".join(parts)


class ConfigurationPanel(QWidget):
    """Test Step File selector, preview tables and Load Config."""

    def __init__(self, service, parent=None):
        """Build the page and offer the programs the service currently sees."""
        super().__init__(parent)
        self.service = service
        self._build_ui()
        service.config_loaded.connect(self._on_config_loaded)
        self.refresh_config_list()

    def _build_ui(self):
        """Two preview tables (steps and limits) above the selector bar."""
        layout = QVBoxLayout(self)

        steps_group = QGroupBox("Test Steps")
        steps_layout = QVBoxLayout(steps_group)
        self.steps_table = _make_table(())
        self.steps_table.setMinimumHeight(260)
        steps_layout.addWidget(self.steps_table)
        layout.addWidget(steps_group)

        limits_group = QGroupBox("Limits")
        limits_layout = QVBoxLayout(limits_group)
        self.limits_table = _make_table(())
        self.limits_table.setMinimumHeight(170)
        limits_layout.addWidget(self.limits_table)
        layout.addWidget(limits_group)

        control_bar = QHBoxLayout()
        control_bar.addWidget(QLabel("Test Step File:"))
        self.config_combo = QComboBox()
        self.config_combo.setFixedWidth(320)
        self.config_combo.activated[str].connect(self._on_config_selected)
        control_bar.addWidget(self.config_combo)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_config_list)
        control_bar.addWidget(self.refresh_btn)
        self.load_btn = QPushButton("Load Config")
        self.load_btn.clicked.connect(self.load_selected_config)
        control_bar.addWidget(self.load_btn)
        self.current_config_label = QLabel("No config loaded")
        self.current_config_label.setStyleSheet("color: gray;")
        control_bar.addWidget(self.current_config_label)
        control_bar.addStretch(1)
        layout.addLayout(control_bar)

    def refresh_config_list(self):
        """Re-scan the test_step tree and select the first program offered."""
        names = self.service.refresh_programs()
        self.config_combo.clear()
        self.config_combo.addItems(names)
        if names:
            self.config_combo.setCurrentIndex(0)

    def load_selected_config(self):
        """Load the program in the combo so the Run page can use its steps."""
        name = self.config_combo.currentText().strip()
        if not name:
            self.service.log("[ConfigurationPanel] Load blocked: reason=no_selection",
                             "WARNING")
            return
        try:
            self.service.load_program(name)
        except Exception as exc:
            self.service.log(f"[ConfigurationPanel] Load failed: config={name}, "
                             f"error={exc}", "ERROR", popup=True)

    def _on_config_selected(self, name=None):
        """Picking a file only previews it; the label says it is not loaded yet."""
        name = (name if name is not None else self.config_combo.currentText()).strip()
        if not name:
            return
        try:
            preview = self.service.preview_program(name)
        except Exception as exc:
            self.service.log(f"[ConfigurationPanel] Preview failed: config={name}, "
                             f"error={exc}", "ERROR", popup=True)
            return
        self._refresh_tables_from_preview(name, preview['steps'], preview['limits'])

    def _on_config_loaded(self, config_name):
        """A program was loaded: redraw both tables from the loaded steps and limits."""
        self._refresh_tables(config_name)

    def _set_columns(self, table, columns, headings=None, widths=100):
        """Replace a table's headers; headings default to the title-cased field names."""
        table.clear()
        table.setColumnCount(len(columns))
        table.setHorizontalHeaderLabels(
            list(headings) if headings else [c.replace('_', ' ').title() for c in columns])
        for index in range(len(columns)):
            table.setColumnWidth(index, widths)

    def _refresh_tables(self, config_name):
        """Show the loaded program's steps and limits with the fixed column layout."""
        steps = self.service.steps_snapshot()
        limits = self.service.limits_snapshot()
        columns = ["Step", "Device", "Action", "Command", "PassCriteria", "OnFail",
                   "DelaySec"]
        self._set_columns(self.steps_table, columns, widths=100)
        rows = []
        for step in steps:
            rows.append((
                step.step_number, step.device, step.action, step.command,
                step.pass_criteria, step.on_fail, step.delay_sec,
            ))
        _fill_table(self.steps_table, rows)
        self._fill_limits(limits)
        self.current_config_label.setText(f"Current config: {config_name}")
        self.current_config_label.setStyleSheet("color: green;")

    def _refresh_tables_from_preview(self, config_name, steps, limits):
        """Show a preview: one column per step attribute, the label left grey."""
        if steps:
            columns = list(vars(steps[0]).keys())
            self._set_columns(self.steps_table, columns, widths=100)
            rows = [[getattr(step, column, "") for column in columns]
                    for step in steps]
            _fill_table(self.steps_table, rows)
        else:
            self._set_columns(self.steps_table, [], widths=100)
        self._fill_limits(limits)
        self.current_config_label.setText(
            f"Previewing: {config_name} (not loaded)")
        self.current_config_label.setStyleSheet("color: gray;")

    def _fill_limits(self, limits):
        """Limits table: name, lower bound and upper bound; a missing bound is blank."""
        self._set_columns(self.limits_table,
                          ["Limit Name", "Min", "Max"], widths=120)
        rows = []
        for name, limit in (limits or {}).items():
            rows.append((name,
                         limit.min if limit.min is not None else "",
                         limit.max if limit.max is not None else ""))
        _fill_table(self.limits_table, rows)


class RunPanel(QWidget):
    """Metadata fields, Test Control Panel and the live Test Steps table."""

    def __init__(self, service, parent=None):
        """Build the page, wire the run signals and start the timestamp clock."""
        super().__init__(parent)
        self.service = service
        # Steps whose OnDisplay flag is set: only these are added to the live table.
        self._display_step_numbers = set()
        # Off until a program is loaded or a run starts, so steps that arrive
        # before either are not silently filtered out.
        self._display_filter_enabled = False
        self._build_ui()
        service.run_started.connect(self._on_run_started)
        service.step_completed.connect(self._on_step_completed)
        service.progress_changed.connect(self._on_progress)
        service.run_finished.connect(self._on_test_completed)
        service.config_loaded.connect(self._on_config_loaded)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._update_timestamp)
        self._timer.start()
        self._update_timestamp()

    def _build_ui(self):
        """Metadata fields, the control panel, the progress bar and the step table."""
        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        info_group = QGroupBox("Current Product & Operator Info")
        info_layout = QGridLayout(info_group)
        self.product_id_edit = QLineEdit()
        self.work_order_edit = QLineEdit()
        self.employee_id_edit = QLineEdit()
        self.product_serial_edit = QLineEdit()
        self.starting_timestamp_edit = QLineEdit()
        self.starting_timestamp_edit.setReadOnly(True)
        fields = (
            ("Product ID", self.product_id_edit),
            ("Work Order", self.work_order_edit),
            ("Employee ID", self.employee_id_edit),
            ("Product Serial", self.product_serial_edit),
            ("Starting Timestamp", self.starting_timestamp_edit),
        )
        for row, (label, widget) in enumerate(fields):
            info_layout.addWidget(QLabel(label), row, 0)
            widget.setFixedWidth(240)
            info_layout.addWidget(widget, row, 1)
        top.addWidget(info_group, 1)

        control_group = QGroupBox("Test Control Panel")
        control_layout = QGridLayout(control_group)
        self.start_btn = QPushButton("Start Test")
        self.start_btn.clicked.connect(self._on_start_test)
        self.stop_btn = QPushButton("Stop Test")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._on_stop_test)
        control_layout.addWidget(self.start_btn, 0, 0)
        control_layout.addWidget(self.stop_btn, 0, 1)

        self.selective_btn = QPushButton("Selective Run")
        self.selective_btn.clicked.connect(self._on_selective_run)
        self.selective_edit = QLineEdit()
        self.selective_edit.setFixedWidth(140)
        control_layout.addWidget(self.selective_btn, 1, 0)
        control_layout.addWidget(self.selective_edit, 1, 1)

        self.debug_check = QCheckBox("Debug Mode")
        control_layout.addWidget(self.debug_check, 2, 0)
        debug_row = QHBoxLayout()
        debug_row.addWidget(QLabel("From Step"))
        self.debug_start_edit = QLineEdit("1")
        self.debug_start_edit.setFixedWidth(50)
        debug_row.addWidget(self.debug_start_edit)
        debug_row.addStretch(1)
        control_layout.addLayout(debug_row, 2, 1)
        top.addWidget(control_group)
        layout.addLayout(top)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        layout.addWidget(self.progress)

        steps_group = QGroupBox("Test Steps")
        steps_layout = QVBoxLayout(steps_group)
        self.step_table = EngineerStepTable()
        steps_layout.addWidget(self.step_table)
        layout.addWidget(steps_group, 1)

    def _debug_start_step(self):
        """The step Debug Mode should hold at; falls back to 1 on bad input."""
        text = (self.debug_start_edit.text() or "").strip()
        if text.isdigit() and int(text) >= 1:
            return int(text)
        if text:
            self.service.log(
                f"[RunPanel] Debug start step '{text}' is not a positive number; using 1",
                "WARNING")
        return 1

    def _on_start_test(self):
        """Start Test: run every enabled step of the loaded program."""
        self._start_run()

    def _on_selective_run(self):
        """Selective Run: run only the steps named in the expression box."""
        expression = (self.selective_edit.text() or "").strip()
        if not expression:
            self.service.log("[RunPanel] Selective run blocked: reason=no_selection",
                             "WARNING", popup=True)
            return
        self._start_run(expression)

    def _start_run(self, selection=None):
        """Validate the request, build the metadata and hand the run to the service.

        A selective run is checked here first so the operator gets an immediate popup
        instead of a run that starts and fails on the first step.
        """
        config_name = self.service.current_program
        if not config_name:
            self.service.log("[RunPanel] Start blocked: reason=no_config",
                             "WARNING", popup=True)
            return
        if selection is not None:
            try:
                selected = select_steps(self.service.steps_snapshot(), selection)
            except ValueError as exc:
                self.service.log(f"[RunPanel] Selective run blocked: "
                                 f"reason=bad_selection, error={exc}", "WARNING",
                                 popup=True)
                return
            if not selected:
                self.service.log(f"[RunPanel] Selective run blocked: "
                                 f"reason=no_matching_steps, selection={selection}",
                                 "WARNING", popup=True)
                return
        metadata = {
            "ProductID": self.product_id_edit.text(),
            "WorkOrder": self.work_order_edit.text(),
            "EmployeeID": self.employee_id_edit.text(),
            "ProductSerial": self.product_serial_edit.text(),
            "StartingTimestamp": self.starting_timestamp_edit.text(),
        }
        debug_start = self._debug_start_step()
        started = self.service.start_run(metadata, selection,
                                         self.debug_check.isChecked(),
                                         debug_start)
        if started:
            self.start_btn.setEnabled(False)
            self.selective_btn.setEnabled(False)
            self.stop_btn.setEnabled(True)

    def _on_stop_test(self):
        """Stop Test: ask the service to stop the run in progress."""
        self.service.stop_run()

    def _on_run_started(self, test_run):
        """A run began: clear the page and learn which steps are allowed to show."""
        self._display_step_numbers = {step.step_number for step in test_run.steps
                                      if step.on_display}
        self._display_filter_enabled = True
        self.step_table.clear_rows()
        self.progress.setValue(0)

    def _on_step_completed(self, step_result):
        """Add one finished step to the live table unless its OnDisplay flag is off."""
        if (self._display_filter_enabled
                and step_result.step_number not in self._display_step_numbers):
            return
        items = step_result.measurement_items
        # Measurements are parallel lists; the units list may be shorter than the rest.
        values = step_result.measurement_values
        units = getattr(step_result, "measurement_units", [])
        if items and values:
            parts = []
            for idx, (item, val) in enumerate(zip(items, values)):
                unit = (units[idx] if idx < len(units) and units[idx] is not None
                        else "")
                if val is not None:
                    parts.append(f"{item}: {val}{unit}")
                else:
                    parts.append(f"{item}: (N/A)")
            meas_display = ", ".join(parts)
        else:
            meas_display = ""
        lower_display = (", ".join(str(v) for v in step_result.lower_limits)
                         if step_result.lower_limits else "")
        upper_display = (", ".join(str(v) for v in step_result.upper_limits)
                         if step_result.upper_limits else "")
        self.step_table.add_row((
            step_result.timestamp,
            step_result.step_number,
            step_result.test_item or "",
            step_result.test_description or "",
            lower_display,
            upper_display,
            meas_display,
            step_result.result,
        ))

    def _on_progress(self, percent):
        """Move the bar; the service has already clamped the percentage to 0-100."""
        self.progress.setValue(int(percent))

    def _on_test_completed(self, test_run):
        """A run ended: re-enable the buttons and report the verdict."""
        run_status = test_run.metadata.get("RunStatus")
        overall = run_status if run_status else (
            "PASS" if test_run.overall_result else "FAIL")
        self.start_btn.setEnabled(True)
        self.selective_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        QMessageBox.information(self, "Test Completed", f"Result: {overall}")

    def _on_config_loaded(self, _name):
        """A program loaded: rebuild the display filter and empty the old step table."""
        steps = self.service.steps_snapshot()
        self._display_step_numbers = {step.step_number for step in steps
                                      if step.on_display}
        self._display_filter_enabled = True
        self.step_table.clear_rows()

    def _update_timestamp(self):
        """Keep the (read-only) Starting Timestamp field on the current time."""
        self.starting_timestamp_edit.setText(
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class StatusPanel(QWidget):
    """BQ (0x08) and FG (0x55) status register pages."""

    POLL_MS = 5000

    def __init__(self, service, parent=None):
        """Build the pages and poll them every POLL_MS from the GUI thread."""
        super().__init__(parent)
        self.service = service
        self.bq_tables = {}
        self.fg_tables = {}
        # The panel starts enabled so the first poll does not have to flip it;
        # _set_panel_enabled only acts on a real change.
        self._panel_enabled = True
        self._build_ui()
        # The decoder is given the service round-trips, not the device objects, so
        # it never touches the instruments itself.
        self._decoder = StatusDecoder(self._read, self._write)
        self._timer = QTimer(self)
        self._timer.setInterval(self.POLL_MS)
        self._timer.timeout.connect(self.refresh_now)
        self._timer.start()

    def _build_ui(self):
        """BQ and FG groups stacked vertically, each a notebook of section tables."""
        layout = QVBoxLayout(self)

        top_bar = QHBoxLayout()
        self.updated_label = QLabel("Last update: -")
        top_bar.addWidget(self.updated_label)
        top_bar.addStretch(1)
        self.refresh_btn = QPushButton("Refresh Now")
        self.refresh_btn.clicked.connect(self.refresh_now)
        top_bar.addWidget(self.refresh_btn)
        layout.addLayout(top_bar)

        splitter = QSplitter(Qt.Vertical)
        bq_group = QGroupBox("BQ Status (unit 0x08)")
        bq_layout = QVBoxLayout(bq_group)
        bq_notebook = QTabWidget()
        bq_layout.addWidget(bq_notebook)
        self._build_section_notebook(bq_notebook, self.bq_tables, BQ_SECTIONS)
        fg_group = QGroupBox("FG Status (unit 0x55)")
        fg_layout = QVBoxLayout(fg_group)
        fg_notebook = QTabWidget()
        fg_layout.addWidget(fg_notebook)
        self._build_section_notebook(fg_notebook, self.fg_tables, FG_SECTIONS)
        splitter.addWidget(bq_group)
        splitter.addWidget(fg_group)
        layout.addWidget(splitter, 1)

    def _build_section_notebook(self, notebook, store, sections):
        """Create one tab per section and remember its table under the section key."""
        for section in sections:
            page = QWidget()
            page_layout = QVBoxLayout(page)
            table = _make_table(("Item", "Value", "Description"),
                                {"Item": 160, "Value": 90, "Description": 700})
            page_layout.addWidget(table)
            notebook.addTab(page, section.title)
            store[section.key] = table

    def _set_rows(self, table, rows):
        """Fill a section table with its (item, value, description) rows."""
        table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            for column, value in enumerate(row):
                item = QTableWidgetItem(str(value))
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                table.setItem(row_index, column, item)

    def refresh_now(self):
        """Read and decode every status register; skipped while a run owns the bus.

        Never raises: a failed refresh is logged so the 5-second timer keeps going.
        """
        try:
            if self.service.is_run_active():
                return
            connected = self.service.is_mcp_connected()
            self._set_panel_enabled(connected)
            if not connected:
                return
            bq_rows = self._decoder.decode_bq()
            fg_rows = self._decoder.decode_fg()
            for key, rows in bq_rows.items():
                self._set_rows(self.bq_tables[key], rows)
            for key, rows in fg_rows.items():
                self._set_rows(self.fg_tables[key], rows)
            self.updated_label.setText(
                "Last update: " + datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        except Exception as exc:
            self.service.log(f"[StatusPanel] Refresh failed: error={exc}", "ERROR")

    def _read(self, unit, register, length=1, reg_bytes=1, byte_order="little"):
        """ReadFn for the decoder: read through the service's MCP connection."""
        return self.service.read_mcp(unit, register, length, reg_bytes, byte_order)

    def _write(self, unit, register, data, reg_bytes=1, byte_order="little"):
        """WriteFn for the decoder: needed for the FG MAC subcommands."""
        return self.service.write_mcp(unit, register, data, reg_bytes, byte_order)

    def _set_panel_enabled(self, enabled):
        """Grey out (or re-enable) the Refresh button and every status table."""
        if self._panel_enabled == enabled:
            return
        self._panel_enabled = enabled
        self.refresh_btn.setEnabled(enabled)
        for table in list(self.bq_tables.values()) + list(self.fg_tables.values()):
            table.setEnabled(enabled)


class ManualPanel(QWidget):
    """Manual device control: the BTS buttons and fields for each device type."""

    DEVICE_CODES = ("DMM", "PSU", "ELD", "PWA", "UPS", "RLB", "RMC", "MCP", "BPS",
                    "LCD", "LCD_DATA", "GSC")

    def __init__(self, service, parent=None):
        """Build the page and fill the device list from the service."""
        super().__init__(parent)
        self.service = service
        # Device name -> device code (PSU, RLB, ...) for everything connected.
        self._device_types = {}
        # Guards refresh_devices against re-entry: rebuilding the combo can emit a
        # selection change, which would otherwise come straight back in here.
        self._refreshing = False
        self._build_ui()
        service.devices_changed.connect(self.refresh_devices)
        self.refresh_devices()

    def _build_ui(self):
        """Device picker on top, per-type controls in the middle, result below."""
        layout = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel("Device:"))
        self.device_combo = QComboBox()
        self.device_combo.setFixedWidth(260)
        self.device_combo.currentTextChanged.connect(self._on_device_selected)
        top.addWidget(self.device_combo)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_devices)
        top.addWidget(self.refresh_btn)
        top.addStretch(1)
        layout.addLayout(top)

        self.control_group = QGroupBox("Controls")
        self.control_layout = QGridLayout(self.control_group)
        layout.addWidget(self.control_group)

        result_group = QGroupBox("Result")
        result_layout = QVBoxLayout(result_group)
        self.result_text = QPlainTextEdit()
        self.result_text.setReadOnly(True)
        result_layout.addWidget(self.result_text)
        layout.addWidget(result_group, 1)

    def refresh_devices(self):
        """Rebuild the device combo, keeping the previous pick when it is still there.

        A connected device whose name matches no known code is left out: there is no
        control page to show for it.
        """
        if self._refreshing:
            return
        self._refreshing = True
        try:
            connected = self.service.connected_devices()
            self._device_types = {}
            names = []
            for name in connected:
                code = self._device_type_of(name)
                if code:
                    self._device_types[name] = code
                    names.append(name)
            names.sort()
            current = self.device_combo.currentText()
            self.device_combo.blockSignals(True)
            self.device_combo.clear()
            self.device_combo.addItems(names)
            if names:
                index = names.index(current) if current in names else 0
                self.device_combo.setCurrentIndex(index)
            self.device_combo.blockSignals(False)
            if names:
                self._on_device_selected(self.device_combo.currentText())
            else:
                self._clear_controls()
        finally:
            self._refreshing = False

    def _device_type_of(self, name):
        """Device code guessed from the name prefix (PSU1 -> PSU); None if unknown."""
        upper = (name or "").upper()
        for code in self.DEVICE_CODES:
            if upper.startswith(code):
                return code
        return None

    def _on_device_selected(self, _text=None):
        """Replace the control grid with the page for the selected device type."""
        self._clear_controls()
        name = self.device_combo.currentText()
        code = self._device_types.get(name)
        if not code:
            return
        builder = getattr(self, f"_build_{code.lower()}_controls", None)
        if builder is None:
            self.control_layout.addWidget(
                QLabel(f"Manual control not implemented for {code}"), 0, 0)
        else:
            builder(name)

    def _clear_controls(self):
        """Remove every widget from the control grid and schedule it for deletion."""
        while self.control_layout.count():
            item = self.control_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
            elif item.layout() is not None:
                self._delete_layout(item.layout())

    @staticmethod
    def _delete_layout(layout):
        """Recursive helper: clear a nested layout and delete the widgets inside it."""
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
            elif item.layout() is not None:
                ManualPanel._delete_layout(item.layout())

    def _adapter(self, name):
        """The connection object for one device, as the service holds it."""
        return self.service.get_adapter(name)

    def _entry(self, label, default, row, col=0, width=10):
        """Add a 'label + line edit' pair to the control grid and return the edit."""
        self.control_layout.addWidget(QLabel(label), row, col)
        edit = QLineEdit(str(default))
        edit.setFixedWidth(width * 12)
        self.control_layout.addWidget(edit, row, col + 1)
        return edit

    def _button(self, text, command, row, col, colspan=2):
        """Add a button wired to `command` at (row, col), spanning `colspan` columns."""
        button = QPushButton(text)
        button.clicked.connect(command)
        self.control_layout.addWidget(button, row, col, 1, colspan)

    def _log_result(self, text):
        """Append one line to the Result box on the page."""
        self.result_text.appendPlainText(text)

    def _run(self, name, action, fn):
        """Run one manual action, show the value or the exception, and log both.

        This is the wrapper every button uses so a device error never escapes into
        the Qt event loop.
        """
        try:
            value = fn()
            msg = f"[{name}] {action} -> {value}"
            self._log_result(msg)
            self.service.log(f"[ManualPanel] {msg}", "INFO")
        except Exception as exc:
            msg = f"[{name}] {action} failed: {exc}"
            self._log_result(msg)
            self.service.log(f"[ManualPanel] {msg}", "ERROR")

    # -- SCPI devices (PSU / ELD) --------------------------------------

    def _build_psu_controls(self, name):
        """PSU page: voltage, current, OUTP on/off and the two measurements."""
        self._scpi_controls(name, output_cmd="OUTP", supports_voltage=True)

    def _build_eld_controls(self, name):
        """ELD page: an electronic load has no setpoint voltage, and INP is its input."""
        self._scpi_controls(name, output_cmd="INP", supports_voltage=False)

    def _scpi_controls(self, name, output_cmd, supports_voltage):
        """Shared SCPI form for PSU and ELD; the lambdas read the edits when clicked."""
        row = 0
        voltage_edit = None
        if supports_voltage:
            voltage_edit = self._entry("Voltage (V)", "0", row)
            self._button("Set Voltage",
                         lambda: self._run(name, "set voltage",
                                           lambda: self._scpi_set(
                                               name, f"VOLT {voltage_edit.text()}")),
                         row, 2)
            row += 1
        current_edit = self._entry("Current (A)", "1", row)
        self._button("Set Current",
                     lambda: self._run(name, "set current",
                                       lambda: self._scpi_set(
                                           name, f"CURR {current_edit.text()}")),
                     row, 2)
        row += 1
        self._button("Output ON",
                     lambda: self._run(name, "output ON",
                                       lambda: self._scpi_set(name, f"{output_cmd} ON")),
                     row, 0)
        self._button("Output OFF",
                     lambda: self._run(name, "output OFF",
                                       lambda: self._scpi_set(name,
                                                              f"{output_cmd} OFF")),
                     row, 2)
        row += 1
        self._button("Read Voltage",
                     lambda: self._run(name, "read voltage",
                                       lambda: self._scpi_query(name, "MEAS:VOLT?")),
                     row, 0)
        self._button("Read Current",
                     lambda: self._run(name, "read current",
                                       lambda: self._scpi_query(name, "MEAS:CURR?")),
                     row, 2)
        row += 1

    def _scpi_set(self, name, command):
        """Send a SCPI command; a write that raises is caught by _run."""
        self._adapter(name).write(command)
        return "OK"

    def _scpi_query(self, name, command):
        """Send a SCPI query and return the instrument's reply."""
        return self._adapter(name).query(command)

    # -- RMC (Arduino relay module controller) -------------------------

    def _build_rmc_controls(self, name):
        """RMC page: temperature/status queries plus the per-channel relay switches."""
        row = 0
        self._button("Read Temperature",
                     lambda: self._run(name, "read temperature",
                                       lambda: self._scpi_query(name, "TEMP")), row, 0)
        self._button("Read Raw Temp",
                     lambda: self._run(name, "read raw temp",
                                       lambda: self._scpi_query(name, "RAW_TEMP")),
                     row, 2)
        row += 1
        self._button("Status",
                     lambda: self._run(name, "status",
                                       lambda: self._scpi_query(name, "STATUS")),
                     row, 0)
        row += 1
        channel_edit = self._entry("Channel (2-6)", "2", row)
        row += 1
        self._button("Relay ON",
                     lambda: self._run(name, "relay ON",
                                       lambda: self._scpi_set(
                                           name, f"ON{channel_edit.text().strip()}")),
                     row, 0)
        self._button("Relay OFF",
                     lambda: self._run(name, "relay OFF",
                                       lambda: self._scpi_set(
                                           name, f"OFF{channel_edit.text().strip()}")),
                     row, 2)
        row += 1

    # -- RLB (relay box) -----------------------------------------------

    def _build_rlb_controls(self, name):
        """RLB page: one channel on/off with a readback, plus All OFF."""
        row = 0
        channel_edit = self._entry("Channel", "1", row)
        row += 1
        self._button("Channel ON",
                     lambda: self._run(name, "channel ON",
                                       lambda: self._rlb_set(name, channel_edit, True)),
                     row, 0)
        self._button("Channel OFF",
                     lambda: self._run(name, "channel OFF",
                                       lambda: self._rlb_set(name, channel_edit, False)),
                     row, 2)
        row += 1
        self._button("Read Channel",
                     lambda: self._run(name, "read channel",
                                       lambda: self._rlb_read(name, channel_edit)),
                     row, 0)
        row += 1
        self._button("All OFF",
                     lambda: self._run(name, "all OFF",
                                       lambda: self._rlb_all(name, False)), row, 0)
        row += 1

    def _with_relay(self, name, fn):
        """Run `fn` against the relay adapter, opening it first only when it is lazy.

        A lazy relay keeps its port shut between operations, so a manual click has
        to open it for the duration of the call and close it again afterwards.
        """
        adapter = self._adapter(name)
        lazy = getattr(adapter, "lazy_per_step", False)
        if lazy:
            adapter.open()
        try:
            return fn(adapter)
        finally:
            if lazy:
                adapter.close()

    def _rlb_set(self, name, channel_edit, on):
        """Switch one channel and report the state read back, not the one requested."""
        channel = int(channel_edit.text())
        state = self._with_relay(
            name, lambda a: (a.set_channel(channel, on),
                             a.read_channel(channel))[1])
        return f"channel {channel} = {state}"

    def _rlb_read(self, name, channel_edit):
        """Read one relay channel's state."""
        channel = int(channel_edit.text())
        return self._with_relay(name, lambda a: a.read_channel(channel))

    def _rlb_all(self, name, on):
        """Switch every relay channel at once."""
        self._with_relay(name, lambda a: a.set_all(on))
        return "OK"

    # -- MCP (I2C) -----------------------------------------------------

    def _build_mcp_controls(self, name):
        """MCP page: unit and register in hex, a length for reads, one data byte."""
        row = 0
        unit_edit = self._entry("Unit (0x..)", "0x08", row)
        reg_edit = self._entry("Register (0x..)", "0x00", row + 1)
        row += 2
        length_edit = self._entry("Length", "1", row)
        self._button("Read Register",
                     lambda: self._run(name, "read register",
                                       lambda: self._mcp_read(
                                           name, unit_edit, reg_edit, length_edit)),
                     row, 2)
        row += 1
        data_edit = self._entry("Data", "0", row)
        self._button("Write Register",
                     lambda: self._run(name, "write register",
                                       lambda: self._mcp_write(
                                           name, unit_edit, reg_edit, data_edit)),
                     row, 2)
        row += 1

    def _mcp_read(self, name, unit_edit, reg_edit, length_edit):
        """Read `length` bytes from the I2C unit's register (base 0: 0x.. allowed)."""
        unit = int(unit_edit.text(), 0)
        reg = int(reg_edit.text(), 0)
        length = int(length_edit.text())
        return self._adapter(name).read_register(unit, reg, length)

    def _mcp_write(self, name, unit_edit, reg_edit, data_edit):
        """Write one byte to the I2C unit's register; reports OK or FAILED."""
        unit = int(unit_edit.text(), 0)
        reg = int(reg_edit.text(), 0)
        data = int(data_edit.text(), 0)
        ok = self._adapter(name).write_register(unit, reg, data)
        return "OK" if ok else "FAILED"

    # -- BPS (CANbus) --------------------------------------------------

    def _build_bps_controls(self, name):
        """BPS page: one command/value/byte-count form driving both write and read."""
        row = 0
        cmd_edit = self._entry("Cmd (0x..)", "0x0000", row)
        row += 1
        value_edit = self._entry("Value", "0", row)
        bytes_edit = self._entry("Data bytes", "1", row, col=2)
        self._button("Write",
                     lambda: self._run(name, "write",
                                       lambda: self._bps_write(
                                           name, cmd_edit, value_edit, bytes_edit)),
                     row, 4)
        row += 1
        read_bytes_edit = self._entry("Read bytes", "2", row)
        self._button("Read",
                     lambda: self._run(name, "read",
                                       lambda: self._bps_read(
                                           name, cmd_edit, read_bytes_edit)),
                     row, 2)
        row += 1

    def _with_bps(self, name, fn):
        """Open the CAN channel, run one command on it, and always close it again.

        The channel is held only for the duration of the command, the same way a
        BPS step uses it, so it is not left open between clicks.
        """
        adapter = self._adapter(name)
        adapter.open()
        try:
            return fn(adapter)
        finally:
            adapter.close()

    def _bps_write(self, name, cmd_edit, value_edit, bytes_edit):
        """Send one command with its value and data-byte count."""
        cmd = int(cmd_edit.text(), 0)
        value = int(value_edit.text(), 0)
        data_bytes = int(bytes_edit.text())
        self._with_bps(name, lambda a: a.write_command(cmd, value, data_bytes))
        return "OK"

    def _bps_read(self, name, cmd_edit, bytes_edit):
        """Read `read bytes` back for one command."""
        cmd = int(cmd_edit.text(), 0)
        data_bytes = int(bytes_edit.text())
        return self._with_bps(name, lambda a: a.read_command(cmd, data_bytes))


class HistoryPanel(QWidget):
    """Previous Test History table."""

    COLUMNS = ("ProductID", "ProductSerial", "WorkOrder", "EmployeeID",
               "StartingTimestamp", "Result", "CSVPath")

    def __init__(self, service, parent=None):
        """Build the page and load the history file the service keeps."""
        super().__init__(parent)
        self.service = service
        self._build_ui()
        service.history_changed.connect(self.refresh)
        self.refresh()

    def _build_ui(self):
        """The history table in a grouped box, with the Refresh button below it."""
        layout = QVBoxLayout(self)
        history_group = QGroupBox("Previous Test History")
        history_layout = QVBoxLayout(history_group)
        self.table = _make_table(self.COLUMNS)
        history_layout.addWidget(self.table)
        layout.addWidget(history_group, 1)
        self.refresh_btn = QPushButton("Refresh History")
        self.refresh_btn.clicked.connect(self.refresh)
        layout.addWidget(self.refresh_btn, 0, Qt.AlignHCenter)

    def refresh(self):
        """Re-read history.csv; the CSVPath column is the file the run was saved to."""
        try:
            history = self.service.load_history()
        except Exception as exc:
            self.service.log(f"[HistoryPanel] Refresh failed: error={exc}",
                             "ERROR", popup=True)
            return
        rows = []
        for record in history:
            rows.append((
                record.get("ProductID", ""),
                record.get("ProductSerial", ""),
                record.get("WorkOrder", ""),
                record.get("EmployeeID", ""),
                record.get("StartingTimestamp", ""),
                record.get("Result", ""),
                record.get("File", ""),
            ))
        _fill_table(self.table, rows)


class LogPanel(QWidget):
    """Read-only coloured event log."""

    COLOURS = {"INFO": QColor("black"), "WARNING": QColor("#b05a00"),
               "ERROR": QColor("red")}

    def __init__(self, service, parent=None):
        """Build the read-only log view and subscribe it to the service's log signal."""
        super().__init__(parent)
        self.service = service
        layout = QVBoxLayout(self)
        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setFont(QFont("Consolas", 10))
        layout.addWidget(self.log_text)
        service.log_message.connect(self.append_log)

    def append_log(self, line, level="INFO"):
        """Append one coloured line; the block only opens once text is already there."""
        cursor = self.log_text.textCursor()
        cursor.movePosition(QTextCursor.End)
        char_format = QTextCharFormat()
        char_format.setForeground(self.COLOURS.get(str(level).upper(),
                                                   self.COLOURS["INFO"]))
        if self.log_text.document().characterCount() > 1:
            cursor.insertBlock()
        cursor.insertText(str(line), char_format)
        self.log_text.setTextCursor(cursor)
        self.log_text.ensureCursorVisible()
