# infrastructure/visa_adapter.py
import pyvisa

class VisaBackend:
    """VISA communication backend."""
    def __init__(self, resource_name):
        self.resource = resource_name
        self._conn = None

    def open(self):
        rm = pyvisa.ResourceManager()
        self._conn = rm.open_resource(self.resource)
        self._conn.timeout = 5000  # 5-second timeout to prevent indefinite hangs

    def close(self):
        if self._conn:
            self._conn.close()

    def write(self, data: str):
        self._conn.write(data)

    def write_raw(self, data: bytes):
        """Write the bytes as they are; see SerialBackend.write_raw."""
        self._conn.write_raw(bytes(data))

    def read(self, _=None) -> str:
        return self._conn.read().strip()