# serial_thread.py
import serial
import time
import threading
from PyQt5.QtCore import QThread, pyqtSignal


class SerialReaderThread(QThread):
    """独立线程，定时读取串口数据"""
    data_received = pyqtSignal(float, float)   # voltage, resistance
    connection_status = pyqtSignal(bool, str)  # connected, message
    error_occurred = pyqtSignal(str)

    def __init__(self, port, baudrate, bytesize, parity, stopbits, timeout):
        super().__init__()
        self.port = port
        self.baudrate = baudrate
        self.bytesize = bytesize
        self.parity = parity
        self.stopbits = stopbits
        self.timeout = timeout
        self.serial = None
        self.running = False
        self.connected = False

    def run(self):
        self.running = True
        try:
            self.serial = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                bytesize=self.bytesize,
                parity=self._get_parity(),
                stopbits=self._get_stopbits(),
                timeout=self.timeout
            )
            self.connected = True
            self.connection_status.emit(True, f"Connected to {self.port}")
            # 发送 *IDN? 验证
            self.serial.write(b"*IDN?\n")
            time.sleep(0.2)
            response = self.serial.readline().decode('ascii').strip()
            if "Applent Instruments,AT526B" in response:
                self.connection_status.emit(True, response)
            else:
                self.connection_status.emit(False, "Unexpected response: " + response)
                self.connected = False
                self.serial.close()
                return
        except Exception as e:
            self.connection_status.emit(False, str(e))
            self.connected = False
            return

        # 循环读取
        from utils import MEASURE_INTERVAL
        while self.running and self.connected:
            try:
                self.serial.write(b"FETC?\n")
                time.sleep(0.05)
                line = self.serial.readline().decode('ascii').strip()
                if line:
                    parts = line.split(',')
                    if len(parts) == 2:
                        resistance = float(parts[0])
                        voltage = float(parts[1])
                        self.data_received.emit(voltage, resistance)
                time.sleep(MEASURE_INTERVAL - 0.05)
            except Exception as e:
                self.error_occurred.emit(f"Read error: {e}")
                self.connected = False
                self.connection_status.emit(False, "Read error")
                break

    def _get_parity(self):
        mapping = {'NONE': serial.PARITY_NONE, 'EVEN': serial.PARITY_EVEN,
                   'ODD': serial.PARITY_ODD, 'MARK': serial.PARITY_MARK,
                   'SPACE': serial.PARITY_SPACE}
        return mapping.get(self.parity, serial.PARITY_NONE)

    def _get_stopbits(self):
        mapping = {1: serial.STOPBITS_ONE, 1.5: serial.STOPBITS_ONE_POINT_FIVE,
                   2: serial.STOPBITS_TWO}
        return mapping.get(self.stopbits, serial.STOPBITS_ONE)

    def stop(self):
        self.running = False
        if self.serial and self.serial.is_open:
            self.serial.close()
        self.connected = False
        self.connection_status.emit(False, "Disconnected")