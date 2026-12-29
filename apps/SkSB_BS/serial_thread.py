"""Background serial reader for the AT526B battery tester.

Polls the instrument for voltage and resistance on a QThread and emits the readings to the
GUI, which must never block on the serial port.
"""
# Serial thread for the AT526B Battery Tester application

# Import libraries
import serial
import time
import threading
from PyQt5.QtCore import QThread, pyqtSignal

# Import local modules
from utils import MEASURE_INTERVAL

class SerialReaderThread(QThread):
    """
    * This thread handles serial communication with the AT526B battery tester.
    * It connects to the specified serial port, sends commands, and reads responses.
    """

    # Initialize signals for communication with the main thread
    data_received = pyqtSignal(float, float)
    connection_status = pyqtSignal(bool, str)
    error_occurred = pyqtSignal(str)

    def __init__(self, port, baudrate, bytesize, parity, stopbits, timeout):
        """Remember the serial settings; the port is opened in run() on the worker thread."""

        # Initialize the thread and set up serial parameters
        super().__init__()

        # Initialize serial parameters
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
        """
        * This method runs in a separate thread and handles the serial communication.
        * It connects to the serial port, sends commands, and reads responses in a loop.
        """

        # Set the running flag to True to indicate that the thread is active
        self.running = True

        try:

            # Attempt to connect to the serial port
            self.serial = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                bytesize=self.bytesize,
                parity=self._get_parity(),
                stopbits=self._get_stopbits(),
                timeout=self.timeout
            )

            # Set the connected flag to True and emit a connection status signal after successful connection
            self.connected = True
            self.connection_status.emit(True, f"Connected to {self.port}")

            # Check the device identity
            self.serial.write(b"*IDN?\n")
            time.sleep(0.2)
            response = self.serial.readline().decode('ascii').strip()

            # Check if the device identity matches the expected response for the AT526B battery tester
            if "Applent Instruments,AT526B" in response:
                self.connection_status.emit(True, response)
            else:
                self.connection_status.emit(False, "Unexpected response: " + response)
                self.connected = False
                self.serial.close()
                return

        # Handle exceptions that may occur during serial communication
        except Exception as e:
            self.connection_status.emit(False, str(e))
            self.connected = False
            return

        # Continously read data from the serial port while the thread is running and connected
        while self.running and self.connected:

            try:

                # Fetch the voltage and resistance measurements from the device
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

            # Handle exceptions that may occur during reading from the serial port
            except Exception as e:
                # stop() closes the port while a read may be in flight, which raises here.
                # That is an intentional shutdown, not a device error, so exit silently.
                if not self.running:
                    break
                self.error_occurred.emit(f"Read error: {e}")
                self.connected = False
                self.connection_status.emit(False, "Read error")
                break

    def _get_parity(self):
        """
        Returns the pySerial constant corresponding to the specified parity.
        """

        # Map string representations of parity to pySerial constants
        mapping = {'NONE': serial.PARITY_NONE, 'EVEN': serial.PARITY_EVEN,
                   'ODD': serial.PARITY_ODD, 'MARK': serial.PARITY_MARK,
                   'SPACE': serial.PARITY_SPACE}

        # Return the corresponding pySerial constant for the specified parity, defaulting to PARITY_NONE if not found
        return mapping.get(self.parity, serial.PARITY_NONE)

    def _get_stopbits(self):
        """
        Returns the pySerial constant corresponding to the specified stop bits.
        """

        # Map numeric stop bits values to pySerial constants
        mapping = {1: serial.STOPBITS_ONE, 1.5: serial.STOPBITS_ONE_POINT_FIVE,
                   2: serial.STOPBITS_TWO}

        # Return the corresponding pySerial constant for the specified stop bits, defaulting to STOPBITS_ONE if not found
        return mapping.get(self.stopbits, serial.STOPBITS_ONE)

    def stop(self):
        """
        * Stops the serial communication thread and closes the serial port.
        """

        # Set the running flag to False to indicate that the thread should stop
        self.running = False

        # Close the serial port if it is open
        if self.serial and self.serial.is_open:
            self.serial.close()

        # Set the connected flag to False
        self.connected = False

        # Emit a connection status signal indicating disconnection
        self.connection_status.emit(False, "Disconnected")