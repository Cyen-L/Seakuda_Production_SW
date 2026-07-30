# main_window.py
from PyQt5.QtWidgets import QMainWindow, QPushButton, QTabWidget
from PyQt5.QtCore import pyqtSlot
from connection_tab import ConnectionTab
from measurement_tab import MeasurementTab
from record_tab import RecordTab
from history_tab import HistoryTab
from log_tab import LogTab
from serial_thread import SerialReaderThread


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AT526B Battery Tester V1.0")
        # 设置固定窗口大小（根据内容调整，例如1200x800）
        self.setFixedSize(1200, 800)

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)

        # 创建标签页
        self.conn_tab = ConnectionTab()
        self.meas_tab = MeasurementTab()
        self.rec_tab = RecordTab()
        self.hist_tab = HistoryTab()
        self.log_tab = LogTab()

        self.tabs.addTab(self.conn_tab, "Connection")
        self.tabs.addTab(self.meas_tab, "Measurement")
        self.tabs.addTab(self.rec_tab, "Record")
        self.tabs.addTab(self.hist_tab, "History")
        self.tabs.addTab(self.log_tab, "Log")

        # 连接 ConnectionTab 的信号
        self.conn_tab.connect_signal.connect(self.start_serial_thread)
        self.conn_tab.disconnect_signal.connect(self.stop_serial_thread)
        self.conn_tab.activity_occurred.connect(
            lambda event, details: self.log_event("Connection", event, details)
        )
        self.rec_tab.activity_occurred.connect(
            lambda event, details: self.log_event("Test", event, details)
        )
        self.tabs.currentChanged.connect(self.on_tab_changed)

        # 串口线程引用
        self.serial_thread = None
        self._track_button_clicks()
        self.log_event("Application", "Started", "AT526B Battery Tester V1.0")

    def log_event(self, category, event, details=""):
        self.log_tab.add_entry(category, event, details)

    def _track_button_clicks(self):
        for button in self.findChildren(QPushButton):
            button.clicked.connect(
                lambda checked=False, button=button: self.log_event(
                    "User action", "Button clicked", button.text()
                )
            )

    def on_tab_changed(self, index):
        if index >= 0:
            self.log_event("Navigation", "Tab opened", self.tabs.tabText(index))

    def start_serial_thread(self, params):
        if self.serial_thread and self.serial_thread.isRunning():
            self.stop_serial_thread()
        self.log_event("Connection", "Opening serial port", f"Port: {params['port']}")
        self.serial_thread = SerialReaderThread(**params)
        self.serial_thread.data_received.connect(self.on_data_received)
        self.serial_thread.connection_status.connect(self.on_connection_status)
        self.serial_thread.error_occurred.connect(self.on_serial_error)
        self.serial_thread.start()

    def stop_serial_thread(self):
        if self.serial_thread and self.serial_thread.isRunning():
            self.log_event("Connection", "Stopping serial reader")
            self.serial_thread.stop()
            self.serial_thread.wait()
            self.serial_thread = None

    @pyqtSlot(float, float)
    def on_data_received(self, voltage, resistance):
        self.conn_tab.on_data_received(voltage, resistance)
        self.meas_tab.update_data(voltage, resistance)
        self.rec_tab.update_data(voltage, resistance)

    @pyqtSlot(bool, str)
    def on_connection_status(self, connected, message):
        event = "Connected" if connected else "Disconnected"
        self.log_event("Connection", event, message)
        self.conn_tab.on_connection_status(connected, message)
        self.meas_tab.update_status(connected, message)
        self.rec_tab.update_status(connected, message)

    @pyqtSlot(str)
    def on_serial_error(self, error_message):
        self.log_event("Error", "Serial reader error", error_message)
        self.conn_tab.on_error(error_message)

    def closeEvent(self, event):
        self.log_event("Application", "Closing")
        self.stop_serial_thread()
        event.accept()