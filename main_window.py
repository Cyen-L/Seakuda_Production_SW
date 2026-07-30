# main_window.py
from PyQt5.QtWidgets import QMainWindow, QTabWidget
from PyQt5.QtCore import pyqtSlot
from connection_tab import ConnectionTab
from measurement_tab import MeasurementTab
from record_tab import RecordTab
from history_tab import HistoryTab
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

        self.tabs.addTab(self.conn_tab, "Connection")
        self.tabs.addTab(self.meas_tab, "Measurement")
        self.tabs.addTab(self.rec_tab, "Record")
        self.tabs.addTab(self.hist_tab, "History")

        # 连接 ConnectionTab 的信号
        self.conn_tab.connect_signal.connect(self.start_serial_thread)
        self.conn_tab.disconnect_signal.connect(self.stop_serial_thread)

        # 串口线程引用
        self.serial_thread = None

    def start_serial_thread(self, params):
        if self.serial_thread and self.serial_thread.isRunning():
            self.stop_serial_thread()
        self.serial_thread = SerialReaderThread(**params)
        self.serial_thread.data_received.connect(self.on_data_received)
        self.serial_thread.connection_status.connect(self.on_connection_status)
        self.serial_thread.error_occurred.connect(self.conn_tab.on_error)
        self.serial_thread.start()

    def stop_serial_thread(self):
        if self.serial_thread and self.serial_thread.isRunning():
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
        self.conn_tab.on_connection_status(connected, message)
        self.meas_tab.update_status(connected, message)
        self.rec_tab.update_status(connected, message)

    def closeEvent(self, event):
        self.stop_serial_thread()
        event.accept()