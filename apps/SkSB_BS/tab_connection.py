"""The Connection tab: serial-port settings, port list refresh and the connect/disconnect requests."""
# Import library
import serial.tools.list_ports
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
                             QGroupBox, QLabel, QComboBox, QPushButton,
                             QLineEdit, QMessageBox)
from PyQt5.QtCore import QTimer, pyqtSignal

# Import local modules
from utils import BAUDRATES, BYTESIZES, PARITIES, STOPBITS

class ConnectionTab(QWidget):
    """
    Provide serial-port configuration and display the committed connection state.
    """

    # Initialize signals for communication with the main window
    connect_signal = pyqtSignal(dict)  # Validated serial settings requested by the user.
    disconnect_signal = pyqtSignal()  # Request to stop the active serial reader.
    activity_occurred = pyqtSignal(str, str)  # User action for the application log.

    # Interval for keeping the port list in sync with devices plugged in or removed.
    PORT_REFRESH_MS = 1000

    def __init__(self):
        """Build the tab, populate the port list and prepare the periodic port refresh."""

        super().__init__()

        # Initialize the user interface and refresh the available serial ports.
        self.init_ui()

        # Refresh the available serial ports to populate the port selection combo box.
        self.update_ports()

        # Refresh the port list every second, but only while this tab is visible.
        self.port_refresh_timer = QTimer(self)
        self.port_refresh_timer.setInterval(self.PORT_REFRESH_MS)
        self.port_refresh_timer.timeout.connect(self.update_ports)

    def showEvent(self, event):
        """
        Start the periodic port refresh when the Connection tab becomes visible.
        """

        super().showEvent(event)
        self.update_ports()
        self.port_refresh_timer.start()

    def hideEvent(self, event):
        """
        Stop the periodic port refresh when the Connection tab is not visible.
        """

        super().hideEvent(event)
        self.port_refresh_timer.stop()

    def init_ui(self):
        """
        Build the status summary and editable serial connection controls.
        """

        # Create the main layout for the connection tab
        layout = QVBoxLayout()

        # Create panels for status summary and editable connection settings, each with a group box.
        status_group = QGroupBox("Status")
        status_layout = QGridLayout()
        self.status_labels = {
            'Port': QLabel("N/A"),
            'Baudrate': QLabel("N/A"),
            'Bytesize': QLabel("N/A"),
            'Parity': QLabel("N/A"),
            'Stopbits': QLabel("N/A"),
            'Timeout': QLabel("N/A"),
            'Device': QLabel("Not connected")
        }

        # Populate the status summary with labels for each connection parameter and the device state.
        row = 0
        for key, label in self.status_labels.items():
            status_layout.addWidget(QLabel(key + ":"), row, 0)
            status_layout.addWidget(label, row, 1)
            row += 1
        status_group.setLayout(status_layout)
        layout.addWidget(status_group)

        # Create the editable connection settings panel with a group box and grid layout.
        setting_group = QGroupBox("Connection Settings")
        setting_layout = QGridLayout()

        ## Create the port selection combo box for different parameters
        # Port selection
        setting_layout.addWidget(QLabel("Port:"), 0, 0)
        self.port_combo = QComboBox()
        self.port_combo.setEditable(True)
        setting_layout.addWidget(self.port_combo, 0, 1)
        # Baudrate selection
        setting_layout.addWidget(QLabel("Baudrate:"), 1, 0)
        self.baud_combo = QComboBox()
        self.baud_combo.addItems([str(b) for b in BAUDRATES])
        self.baud_combo.setCurrentText("9600")
        setting_layout.addWidget(self.baud_combo, 1, 1)
        # Bytesize selection
        setting_layout.addWidget(QLabel("Bytesize:"), 2, 0)
        self.bytesize_combo = QComboBox()
        self.bytesize_combo.addItems([str(b) for b in BYTESIZES])
        self.bytesize_combo.setCurrentText("8")
        setting_layout.addWidget(self.bytesize_combo, 2, 1)
        # Parity selection
        setting_layout.addWidget(QLabel("Parity:"), 3, 0)
        self.parity_combo = QComboBox()
        self.parity_combo.addItems(PARITIES)
        self.parity_combo.setCurrentText("NONE")
        setting_layout.addWidget(self.parity_combo, 3, 1)
        # Stopbits selection
        setting_layout.addWidget(QLabel("Stopbits:"), 4, 0)
        self.stopbits_combo = QComboBox()
        self.stopbits_combo.addItems([str(s) for s in STOPBITS])
        self.stopbits_combo.setCurrentText("1")
        setting_layout.addWidget(self.stopbits_combo, 4, 1)
        # Timeout input
        setting_layout.addWidget(QLabel("Timeout (s):"), 5, 0)
        self.timeout_edit = QLineEdit("0.2")
        setting_layout.addWidget(self.timeout_edit, 5, 1)

        # Connect and Disconnect buttons with their respective event handlers
        btn_layout = QHBoxLayout()
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.clicked.connect(self.on_connect)
        self.disconnect_btn = QPushButton("Disconnect")
        self.disconnect_btn.clicked.connect(self.on_disconnect)
        self.disconnect_btn.setEnabled(False)

        # Add the buttons to the layout and align them to the left
        btn_layout.addWidget(self.connect_btn)
        btn_layout.addWidget(self.disconnect_btn)
        btn_layout.addStretch()  # Keep the commands aligned to the left.
        setting_layout.addLayout(btn_layout, 6, 0, 1, 2)

        # Set the layout for the settings group box and add it to the main layout
        setting_group.setLayout(setting_layout)
        layout.addWidget(setting_group)
        layout.setStretchFactor(status_group, 10)
        layout.setStretchFactor(setting_group, 15)
        self.setLayout(layout)

    def update_ports(self):
        """
        Refresh the selectable port list, preserving the current selection.
        """

        # Leave the list untouched while the dropdown is open so it does not close under the user.
        if self.port_combo.view().isVisible():
            return

        # Identify available serial ports
        ports = [port.device for port in serial.tools.list_ports.comports()]

        # Skip rebuilding when the list has not changed since the last refresh.
        current_items = [self.port_combo.itemText(i) for i in range(self.port_combo.count())]
        if ports == current_items:
            return

        # Remember the selected or typed port so a periodic refresh keeps it.
        current_text = self.port_combo.currentText().strip()

        # Clear the existing items in the port combo box
        self.port_combo.clear()

        # Add identified ports to the combo box
        self.port_combo.addItems(ports)
        if current_text:
            self.port_combo.setCurrentText(current_text)
        elif ports:
            self.port_combo.setCurrentText(ports[0])

    def on_connect(self):
        """
        Validate serial settings, log the request, and emit them to MainWindow.
        """

        # Retrieve the selected port
        port = self.port_combo.currentText().strip()

        # Validate if a port is selected
        if not port:
            self.activity_occurred.emit("Connection request rejected", "No serial port selected.")
            QMessageBox.warning(self, "Error", "Please select a port.")
            return
        
        try:

            # Retrieve and validate the serial parameters from the UI controls
            baud = int(self.baud_combo.currentText())
            bytesize = int(self.bytesize_combo.currentText())
            parity = self.parity_combo.currentText()
            stopbits = float(self.stopbits_combo.currentText())
            timeout = float(self.timeout_edit.text())

        # Handle ValueError exceptions that may occur during the conversion of parameters to their respective types
        except ValueError:
            self.activity_occurred.emit("Connection request rejected", "Connection settings contain an invalid value.")
            QMessageBox.warning(self, "Error", "Invalid parameter value.")
            return

        # Initialize a dictionary to hold the validated serial parameters
        params = {
            'port': port,
            'baudrate': baud,
            'bytesize': bytesize,
            'parity': parity,
            'stopbits': stopbits,
            'timeout': timeout
        }
        # Log the connection request with the selected parameters for debugging and auditing purposes
        self.activity_occurred.emit(
            "Connection requested",
            f"Port: {port}; Baudrate: {baud}; Bytesize: {bytesize}; Parity: {parity}; "
            f"Stopbits: {stopbits}; Timeout: {timeout}s"
        )
        self.connect_signal.emit(params)

    def on_disconnect(self):
        """
        Log the selected port and ask MainWindow to stop the serial reader.
        """

        # Retrieve the selected port
        port = self.port_combo.currentText().strip() or "N/A"

        # Log the disconnect request for debugging and auditing purposes
        self.activity_occurred.emit("Disconnect requested", f"Port: {port}")
        self.disconnect_signal.emit()

    def on_connection_status(self, connected, message):
        """
        Reflect the reader's reported state in the controls and status summary.
        """

        # Check the connection flag and update the UI controls and status summary accordingly.
        if connected:
            self.connect_btn.setEnabled(False)
            self.disconnect_btn.setEnabled(True)
            self.status_labels['Port'].setText(self.port_combo.currentText())
            self.status_labels['Baudrate'].setText(self.baud_combo.currentText())
            self.status_labels['Bytesize'].setText(self.bytesize_combo.currentText())
            self.status_labels['Parity'].setText(self.parity_combo.currentText())
            self.status_labels['Stopbits'].setText(self.stopbits_combo.currentText())
            self.status_labels['Timeout'].setText(self.timeout_edit.text())
            self.status_labels['Device'].setText(message)

        # If no connection is established, reset the controls and status summary to reflect the disconnected state.
        else:
            self.connect_btn.setEnabled(True)
            self.disconnect_btn.setEnabled(False)
            self.status_labels['Device'].setText("Disconnected: " + message)

    def on_error(self, err_msg):
        """
        Display a critical error message box with the provided error message.
        """

        # Display a critical error message box to inform the user of the error that occurred during serial communication.
        QMessageBox.critical(self, "Serial Error", err_msg)