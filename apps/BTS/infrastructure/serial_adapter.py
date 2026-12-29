# infrastructure/serial_adapter.py
"""Serial communication backend and the binary UPS telemetry packet decoder.

SerialBackend handles line-oriented text IO for instruments, raw byte writes
for captured frames, and polling/decoding of the 62-byte binary UPS packet
described by UPS_PACKET_FIELDS / UPS_PROCESSED_FIELDS.
"""
import struct

import serial


UPS_PACKET_FORMAT = "<31h"
UPS_PACKET_SIZE = struct.calcsize(UPS_PACKET_FORMAT)
UPS_PACKET_FIELDS = (
    "Vac_rms_raw",
    "Vpack_raw",
    "MB_BMS_fetsON",
    "sw_fault",
    "temp_BBchg_raw",
    "Ibat_raw",
    "fet_status",
    "sw_fault_code",
    "Pac_avg_raw",
    "Vpack_BB_raw",
    "bms_ok",
    "UPS_ST_raw",
    "Vhv_serial_raw",
    "Ibat_BB_raw",
    "Vlv_raw",
    "temp_TF_raw",
    "max_cell_temp",
    "max_cell_temp_BB",
    "max_int_temp",
    "max_int_temp_BB",
    "max_cell_volt_raw",
    "max_cell_volt_BB_raw",
    "min_cell_volt_raw",
    "min_cell_volt_BB_raw",
    "soc",
    "safety_fault",
    "bb_chg_status",
    "mb_nack_cntr",
    "i2ca_cntr",
    "p_usbc",
    "SW_ver_raw",
)

UPS_PROCESSED_FIELDS = (
    "ups_state",
    "ups_ac_v",
    "ups_ac_p",
    "ups_mb_soc",
    "ups_mb_v",
    "ups_mb_i",
    "ups_bb_v",
    "ups_bb_i",
    "ups_vlv",
    "ups_vhv",
    "ups_temp_tf",
    "ups_mb_tcell",
    "ups_mb_tint",
    "ups_mb_vcellmax",
    "ups_mb_vcellmin",
    "ups_bb_tcell",
    "ups_bb_tint",
    "ups_bb_vcellmax",
    "ups_bb_vcellmin",
)

UPS_READ_FIELDS = UPS_PACKET_FIELDS + UPS_PROCESSED_FIELDS


def parse_ups_packet(data: bytes) -> dict[str, int | float]:
    """Decode a 62-byte UPS packet and expose raw and engineering-unit values."""
    packet = dict(zip(UPS_PACKET_FIELDS, struct.unpack(UPS_PACKET_FORMAT, data)))
    packet.update({
        "ups_state": round(packet["UPS_ST_raw"] * 0.1, 1),
        "ups_ac_v": round(packet["Vac_rms_raw"] * 0.1, 1),
        "ups_ac_p": round(packet["Pac_avg_raw"] * 0.1, 1),
        "ups_mb_soc": packet["soc"],
        "ups_mb_v": round(packet["Vpack_raw"] * 0.1, 1),
        "ups_mb_i": round(packet["Ibat_raw"] * 0.1, 1),
        "ups_bb_v": round(packet["Vpack_BB_raw"] * 0.1, 1),
        "ups_bb_i": round(packet["Ibat_BB_raw"] * 0.1, 1),
        "ups_vlv": round(packet["Vlv_raw"] * 0.1, 1),
        "ups_vhv": round(packet["Vhv_serial_raw"] * 0.00080566 * 400, 1),
        "ups_temp_tf": round(packet["temp_TF_raw"] * 0.1, 1),
        "ups_mb_tcell": round(packet["max_cell_temp"], 1),
        "ups_mb_tint": round(packet["max_int_temp"], 1),
        "ups_mb_vcellmax": round(packet["max_cell_volt_raw"] * 0.1, 1),
        "ups_mb_vcellmin": round(packet["min_cell_volt_raw"] * 0.1, 1),
        "ups_bb_tcell": round(packet["max_cell_temp_BB"], 1),
        "ups_bb_tint": round(packet["max_int_temp_BB"], 1),
        "ups_bb_vcellmax": round(packet["max_cell_volt_BB_raw"] * 0.1, 1),
        "ups_bb_vcellmin": round(packet["min_cell_volt_BB_raw"] * 0.1, 1),
    })
    return packet

class SerialBackend:
    """Serial communication backend."""
    def __init__(self, port, baud=9600, timeout=0.2, encoding='utf-8'):
        """Store the serial port settings; the pyserial handle is created in open()."""
        self.port = port
        self.baud = baud
        self.timeout = timeout
        self.encoding = encoding
        self._conn = None

    def open(self):
        """Open the pyserial port with the configured baudrate and timeout."""
        self._conn = serial.Serial(port=self.port, baudrate=self.baud, timeout=self.timeout)

    def close(self):
        """Close the serial port if it is open."""
        if self._conn and self._conn.is_open:
            self._conn.close()

    def write(self, data: str):
        """Send a text command terminated by a newline."""
        self._conn.write((data + '\n').encode(self.encoding, errors='replace'))

    def write_raw(self, data: bytes):
        """Write the bytes as they are: no newline, no encoding.

        HEX2BYTE exists because a captured frame has to go out byte for byte, and the
        text path would append a terminator the frame does not have.
        """
        self._conn.write(bytes(data))

    def read(self, n=256) -> str:
        """Read one newline-terminated line (up to n bytes) decoded to text."""
        return self._conn.readline(n).decode(self.encoding, errors='replace').strip()

    def read_ups_value(self, field_name: str, should_abort=None):
        """Poll the UPS binary stream until one full packet is decoded and return a field.

        Returns None when should_abort() reports a stop request; short or
        undecodable reads are discarded and retried.
        """
        if field_name not in UPS_READ_FIELDS:
            raise ValueError(
                f"Unknown UPS data field '{field_name}'. "
                f"Expected one of: {', '.join(UPS_READ_FIELDS)}"
            )

        while True:
            if should_abort and should_abort():
                return None

            self._conn.reset_input_buffer()
            data = self._conn.read(UPS_PACKET_SIZE)
            if len(data) < UPS_PACKET_SIZE:
                continue

            try:
                packet = parse_ups_packet(data)
            except struct.error:
                continue

            return packet[field_name]