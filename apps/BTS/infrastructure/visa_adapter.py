# infrastructure/visa_adapter.py
"""VISA (pyvisa) communication backend for SCPI instruments."""
import pyvisa

class VisaBackend:
    """VISA communication backend."""
    def __init__(self, resource_name):
        """Remember the VISA resource name; the session is opened in open()."""
        self.resource = resource_name
        self._conn = None

    def open(self):
        """Open the VISA resource with a 5 s session timeout."""
        rm = pyvisa.ResourceManager()
        self._conn = rm.open_resource(self.resource)
        self._conn.timeout = 5000  # 5-second timeout to prevent indefinite hangs

    def close(self):
        """Close the VISA session if it exists."""
        if self._conn:
            self._conn.close()

    def write(self, data: str):
        """Send a text SCPI command."""
        self._conn.write(data)

    def write_raw(self, data: bytes):
        """Write the bytes as they are; see SerialBackend.write_raw."""
        self._conn.write_raw(bytes(data))

    def read(self, _=None) -> str:
        """Read one response from the instrument and strip surrounding whitespace."""
        return self._conn.read().strip()