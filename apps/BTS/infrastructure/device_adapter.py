# ./infrastructure/device_adapter.py
'''Device adapter for device communication for both serial and Visa devices'''

# Import libraries
import threading
import time
from .serial_adapter import SerialBackend
from .visa_adapter import VisaBackend

class DeviceAdapter:
    '''Device adapter for device communication for both serial and Visa devices'''

    def __init__(self, device_slot: str, manufacturer: str, model: str, serial_number: str, baud: int, timeout: float, log_fn, **kwargs):
        """Remember the device identity/serial settings; the backend is created in open()."""
        # Initialize the device adapter with the specified port
        self.device_slot = device_slot
        self.manufacturer = manufacturer
        self.model = model
        self.serial_number = serial_number
        self.baud = baud
        self.timeout = timeout
        self._log = log_fn
        self._backend = None
        self.port = None
        self.lock = threading.RLock()
        self._extra_params = kwargs


    def open(self, port: str, **kwargs):
        """Open the serial or VISA backend for the given port and query device info."""
        with self.lock:
            if self._backend and self.is_connected:
                self.close()

            params = {
                "baud": self.baud,
                "timeout": self.timeout,
                **self._extra_params,
                **kwargs,
            }
            if port.upper().startswith("COM"):
                backend = SerialBackend(port, **params)
            elif any(port.upper().startswith(p) for p in ("USB", "GPIB", "TCPIP", "ASRL", "PXI", "VXI")):
                backend = VisaBackend(port)
            else:
                raise ValueError(f"Unsupported port: {port}")

            backend.open()
            self._backend = backend
            self.port = port
            self._log(f"[{self.device_slot}] Connected on {port}")
        self._query_device_info()

    def close(self):
        '''Close the connection to the device and update state accordingly'''
        
        # Ensure thread safety when closing the connection by acquiring a lock
        with self.lock:

            # Close the backend connection if it exists
            if self._backend:
                self._backend.close()

            # Reset the adapter's state to reflect the disconnected status, clear the port information, and log the disconnection event
            self._backend = None
            self.port = None
            self._log(f"[{self.device_slot}] Disconnected")

    def write(self, data: str):
        '''Write data to the device, ensuring thread safety with a lock'''

        # Ensure thread safety when writing to the device by acquiring a lock, and write data using the backend if connected
        with self.lock:

            # Write data to the device using the backend if it exists (i.e., if connected)
            if self._backend:
                self._backend.write(data)

    def write_bytes(self, data: bytes) -> bool:
        """Write a raw byte payload, with nothing added to it.

        A WRITE step whose Command is '[n]' sends the bytes a HEX2BYTE/TO_BYTE/
        PACK_FLOAT step produced. The text path appends a terminator, which would
        corrupt a captured frame, so it is bypassed here.
        """
        with self.lock:
            if not self._backend:
                return False
            write_raw = getattr(self._backend, "write_raw", None)
            if callable(write_raw):
                write_raw(bytes(data))
            else:
                self._backend.write(bytes(data).decode("latin-1"))
            return True

    def read(self, n=256) -> str:
        '''Read data from the device, ensuring thread safety with a lock, and return the read data as a string'''

        # Ensure thread safety when reading from the device by acquiring a lock, and read data using the backend if connected, returning the result
        with self.lock:

            # Read data from the device using the backend if it exists (i.e., if connected), and return the read data as a string; if not connected, return an empty string
            if self._backend:
                return self._backend.read(n)
        return ""

    def read_ups_value(self, field_name: str, should_abort=None):
        """Read one UPS field through the serial backend (the UPS protocol is serial-only)."""
        with self.lock:
            if not self._backend:
                raise RuntimeError(f"[{self.device_slot}] Device is not connected")

            read_ups_value = getattr(self._backend, "read_ups_value", None)
            if not callable(read_ups_value):
                raise RuntimeError(f"[{self.device_slot}] READ_UPS requires a serial connection")

            return read_ups_value(field_name, should_abort=should_abort)

    def query(self, data: str, delay=0.1) -> str:
        '''Write data to the device and then read the response, with an optional delay between write and read operations'''

        # Write data to the device and then read the response, ensuring thread safety with a lock
        self.write(data)
        time.sleep(delay)

        # Read the response from the device and return it as a string
        return self.read()

    @property
    def is_connected(self) -> bool:
        '''Check if the device adapter is currently connected to a device by verifying if the backend is initialized'''
        return self._backend is not None

    def _query_device_info(self):
        '''Query the device for identification information and update the adapter's manufacturer, model, and serial number attributes'''
        
        try:

            # Query the device for identification information using the standard *IDN? command
            resp = self.query("*IDN?")

            # If a response is received
            if resp:

                # Parse the response into manufacturer, model, and serial number, and update the adapter's attributes accordingly
                parts = resp.split(",")
                self.manufacturer = parts[0] if len(parts) > 0 else ""
                self.model = parts[1] if len(parts) > 1 else ""
                self.serial_number = parts[2] if len(parts) > 2 else ""
            
        except Exception:
            pass