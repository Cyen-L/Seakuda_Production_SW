"""BQ76952 (I2C 0x08) and BQ34110 (I2C 0x55) status-register decoding.

Holds register addresses, bit-field mappings, and MAC-command decoding so the
UI layer only renders the decoded rows. Register reads/writes are injected as
callables, keeping this module free of Tkinter and DeviceManager dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

# read(unit, register, length) -> masked unsigned value, or None on failure
ReadFn = Callable[[int, int, int], Optional[int]]
# write(unit, register, data) -> True on success
WriteFn = Callable[[int, int, int], bool]

BQ_UNIT = 0x08
FG_UNIT = 0x55

Row = tuple[str, str, str]  # (item, value, description)


@dataclass(frozen=True)
class BitField:
    """Mapping of one status bit to its name and the texts shown when set/clear."""
    bit: int
    name: str
    on_text: str
    off_text: str


@dataclass(frozen=True)
class Section:
    """Titled status section (key used for the dict entry, title shown in the UI)."""
    key: str
    title: str


BQ_SECTIONS = (
    Section("status_12", "Battery"),
    Section("safety_a", "Safety A (Hardware)"),
    Section("safety_b", "Safety B (Temperature)"),
    Section("safety_c", "Safety C (Firmware)"),
    Section("pf", "Permanant Fault"),
)

FG_SECTIONS = (
    Section("control", "Control Status"),
    Section("battery", "Battery Status"),
    Section("operation", "Operation Status"),
    Section("gauging", "Gauging Status"),
    Section("mfg", "Manufacturing Status"),
    Section("eos_learn", "EOS Learn Status"),
    Section("eos_safety", "EOS Safety Status"),
    Section("eos", "EOS Status"),
    Section("flash", "Flash Update Check"),
)


class StatusDecoder:
    """Decode BQ/FG status registers into display rows."""

    def __init__(self, read: ReadFn, write: WriteFn):
        """Store the injected register read/write callables used for all decoding."""
        self._read = read
        self._write = write

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _read_mac_word(self, subcommand: int) -> Optional[int]:
        """Execute a BQ34110 MAC subcommand and read its 16-bit result."""
        unit = FG_UNIT
        low = subcommand & 0xFF
        high = (subcommand >> 8) & 0xFF
        if not self._write(unit, 0x3E, low):
            return None
        if not self._write(unit, 0x3F, high):
            return None
        return self._read(unit, 0x40, 2)

    @staticmethod
    def _raw_rows(
        raw: Optional[int],
        _: int,
        status_name: str,
        address_text: str,
        status_description: str,
    ) -> list[Row]:
        """Build the header row for a status section, plus a read-failed row when raw is None."""
        header: Row = (status_name, address_text, status_description)
        if raw is None:
            return [header, ("Read Status", "N/A", "Read failed")]
        return [header]

    @staticmethod
    def _append_bit_rows(rows: list[Row], raw: Optional[int], mappings: list[BitField]):
        """Append one decoded row per named BitField (sorted by bit number)."""
        if raw is None:
            rows.append(("Decoded Fields", "N/A", "Read failed"))
            return
        for field in sorted(mappings, key=lambda item: item.bit):
            val = (raw >> field.bit) & 1
            rows.append(
                (f"Bit {field.bit} {field.name}", str(val), field.on_text if val else field.off_text)
            )

    @staticmethod
    def _append_raw_bit_rows(rows: list[Row], raw: Optional[int], label: str, description: str, count: int):
        """Append generic per-bit rows for registers without named mappings."""
        if raw is None:
            return
        for bit in range(count):
            val = (raw >> bit) & 1
            rows.append((f"Bit {bit} {label}", str(val), description))

    # ------------------------------------------------------------------
    # BQ76952 (0x08)
    # ------------------------------------------------------------------
    def decode_bq(self) -> dict[str, list[Row]]:
        """Decode all BQ76952 (0x08) sections keyed by BQ_SECTIONS."""
        return {
            "status_12": self._decode_bq_status_12(),
            "safety_a": self._decode_bq_safety("a", 0x02),
            "safety_b": self._decode_bq_safety("b", 0x04),
            "safety_c": self._decode_bq_safety("c", 0x06),
            "pf": self._decode_bq_pf(),
        }

    def _decode_bq_status_12(self) -> list[Row]:
        """Decode Battery Status (0x12) flags and the 2-bit security state (bits 8-9)."""
        raw = self._read(BQ_UNIT, 0x12, 2)
        rows = self._raw_rows(raw, 2, "Battery Status", "0x12", "Overall battery status flags and security state")
        self._append_bit_rows(rows, raw, [
            BitField(0, "Configuration Update", "Configuration update mode", "Normal mode"),
            BitField(1, "Pre-Charge Mode", "Pre-charge mode active", "Not in pre-charge mode"),
            BitField(2, "Auto Sleep Enable", "Auto Sleep allowed", "Auto Sleep disabled"),
            BitField(3, "Power-On Reset", "Power-on reset occurred", "No power-on reset"),
            BitField(4, "Watchdog Reset", "Watchdog reset occurred", "Last reset normal"),
            BitField(5, "Cell Open-Wire Check", "Cell Open-Wire check active", "No open-wire check running"),
            BitField(6, "OTP Write Pending", "OTP write pending", "No OTP write pending"),
            BitField(7, "OTP Write Block", "OTP write blocked", "OTP write not blocked"),
            BitField(10, "Fuse Trigger", "FUSE pin triggered", "FUSE pin not triggered"),
            BitField(11, "Safety Status", "Safety fault active", "No safety fault"),
            BitField(12, "Permanent Fault", "Permanent fault active", "No permanent fault"),
            BitField(13, "Shutdown Command", "Shutdown command pending", "No shutdown pending"),
            BitField(15, "Sleep State", "Device currently sleeping", "Device not in sleep"),
        ])
        if raw is not None:
            sec = (raw >> 8) & 0x03
            sec_map = {0: "Uninitialized", 1: "Full Access", 2: "Unsealed", 3: "Sealed"}
            rows.append(("Bit 8-9 Security State", f"{sec:02b}", sec_map.get(sec, "Unknown")))
        return rows

    def _decode_bq_safety(self, label: str, register: int) -> list[Row]:
        """Decode a Safety A/B/C alert+status register pair as 16 generic bit flags."""
        raw = self._read(BQ_UNIT, register, 2)
        descriptions = {
            "a": ("Safety A Status", "0x02/0x03", "Hardware comparator alert and status flags", "Hardware"),
            "b": ("Safety B Status", "0x04/0x05", "Temperature-related alert and status flags", "Temperature"),
            "c": ("Safety C Status", "0x06/0x07", "Latched and firmware-related alert/status flags", "Firmware"),
        }
        status_name, address_text, status_description, flag_label = descriptions[label]
        rows = self._raw_rows(raw, 2, status_name, address_text, status_description)
        if raw is not None:
            self._append_raw_bit_rows(
                rows, raw, f"{flag_label} Flag", f"Safety {label.upper()} {flag_label.lower()} status flag", 16
            )
        return rows

    def _decode_bq_pf(self) -> list[Row]:
        """Decode the four Permanent Fault status bytes (0x0B/0x0D/0x0F/0x11)."""
        rows: list[Row] = [
            ("Permanent Fault Status", "0x0B/0x0D/0x0F/0x11", "Permanent fault registers A-D"),
        ]
        for reg in (0x0B, 0x0D, 0x0F, 0x11):
            raw = self._read(BQ_UNIT, reg, 1)
            if raw is None:
                rows.append((f"Register 0x{reg:02X}", "N/A", "Read failed"))
                continue
            rows.append((f"Register 0x{reg:02X}", f"0x{raw:02X}", "Permanent fault status byte"))
            self._append_raw_bit_rows(rows, raw, "Fault Flag", f"Permanent fault flag in register 0x{reg:02X}", 8)
        return rows

    # ------------------------------------------------------------------
    # BQ34110 (0x55)
    # ------------------------------------------------------------------
    def decode_fg(self) -> dict[str, list[Row]]:
        """Decode all BQ34110 (0x55) sections keyed by FG_SECTIONS."""
        return {
            "control": self._decode_fg_control(),
            "battery": self._decode_fg_battery(),
            "operation": self._decode_fg_operation(),
            "gauging": self._decode_fg_gauging(),
            "mfg": self._decode_fg_mfg(),
            "eos_learn": self._decode_fg_eos_learn(),
            "eos_safety": self._decode_fg_eos_safety(),
            "eos": self._decode_fg_eos(),
            "flash": self._decode_fg_flash(),
        }

    def _decode_fg_control(self) -> list[Row]:
        """Decode Control Status (0x00): snooze and calibration flags."""
        raw = self._read(FG_UNIT, 0x00, 2)
        rows = self._raw_rows(raw, 2, "Control Status", "0x00", "Core control mode and calibration flags")
        self._append_bit_rows(rows, raw, [
            BitField(3, "Snooze Mode", "SNOOZE mode active/requested", "SNOOZE inactive"),
            BitField(4, "Board Calibration", "Board calibration active", "Board calibration inactive"),
            BitField(5, "Coulomb Counter Calibration", "Coulomb counter calibration active", "Coulomb counter calibration inactive"),
        ])
        return rows

    def _decode_fg_battery(self) -> list[Row]:
        """Decode Battery Status (0x0A/0x0B): charge/discharge and temperature flags."""
        raw = self._read(FG_UNIT, 0x0A, 2)
        rows = self._raw_rows(raw, 2, "Battery Status", "0x0A/0x0B", "Charge, temperature, and SOC-related status flags")
        self._append_bit_rows(rows, raw, [
            BitField(0, "Discharge Detect", "Discharge current detected", "No discharge current"),
            BitField(1, "Charge Detect", "Charge current detected", "No charge current"),
            BitField(2, "Terminate Discharge Alarm", "Terminate discharge alarm", "No terminate discharge alarm"),
            BitField(3, "Terminate Charge Alarm", "Terminate charge alarm", "No terminate charge alarm"),
            BitField(4, "Full Charge", "Full charge detected", "Not full"),
            BitField(5, "Full Discharge", "Full discharge detected", "Not full discharge"),
            BitField(6, "Charge Inhibit", "Charge inhibited by temperature", "Charge allowed"),
            BitField(7, "Sleep Mode", "Device in sleep mode", "Not in sleep mode"),
            BitField(8, "Battery Low", "Battery low threshold triggered", "Battery low not triggered"),
            BitField(9, "Battery High", "Battery high threshold triggered", "Battery high not triggered"),
            BitField(10, "Overtemp Discharge", "Overtemperature in discharge", "No overtemperature in discharge"),
            BitField(11, "Overtemp Charge", "Overtemperature in charge", "No overtemperature in charge"),
            BitField(12, "Undertemp Discharge", "Undertemperature in discharge", "No undertemperature in discharge"),
            BitField(13, "Undertemp Charge", "Undertemperature in charge", "No undertemperature in charge"),
            BitField(14, "Low SOC", "SOC below threshold", "SOC above recovery threshold"),
        ])
        return rows

    def _decode_fg_operation(self) -> list[Row]:
        """Decode Operation Status (0x3A/0x3B) flags and the 2-bit security state (bits 1-2)."""
        raw = self._read(FG_UNIT, 0x3A, 2)
        rows = self._raw_rows(raw, 2, "Operation Status", "0x3A/0x3B", "Security, initialization, and operating state flags")
        self._append_bit_rows(rows, raw, [
            BitField(0, "Calibration Mode", "Calibration mode enabled", "Normal mode"),
            BitField(3, "EDV2 Threshold", "Cell voltage below EDV2", "Above EDV2"),
            BitField(4, "Qualified Discharge", "Qualified discharge in progress", "No qualified discharge"),
            BitField(5, "Accumulated Charge Threshold", "Accumulated charge threshold crossed", "No threshold crossed"),
            BitField(6, "Smoothing", "Smoothing active", "Smoothing inactive"),
            BitField(7, "Battery Level Threshold", "Battery level threshold triggered", "No BLT trigger"),
            BitField(8, "Authentication", "Authentication in progress", "Authentication idle"),
            BitField(9, "Initialization Complete", "Initialization complete", "Initializing"),
        ])
        if raw is not None:
            sec = (raw >> 1) & 0x03
            sec_map = {0: "Invalid", 1: "FULL ACCESS", 2: "UNSEALED", 3: "SEALED"}
            rows.append(("Bit 1-2 Security State", f"{sec:02b}", sec_map.get(sec, "Unknown")))
        return rows

    def _decode_fg_gauging(self) -> list[Row]:
        """Decode Gauging Status from MAC subcommand 0x0056."""
        raw = self._read_mac_word(0x0056)
        rows = self._raw_rows(raw, 2, "Gauging Status", "MAC 0x0056", "Fuel-gauging learning and qualification flags")
        self._append_bit_rows(rows, raw, [
            BitField(15, "Qualified Discharge", "Qualified discharge", "Not qualified discharge"),
            BitField(14, "EDV2 Reached", "Reached EDV2", "EDV2 not reached"),
            BitField(13, "EDV1 Reached", "Reached EDV1", "EDV1 not reached"),
            BitField(10, "FCC Updated", "FCC updated", "FCC not updated"),
            BitField(8, "Relax Mode", "Relax mode active", "Relax mode inactive"),
            BitField(7, "Condition Cycle Flag", "Condition cycle required", "No condition cycle required"),
            BitField(6, "Discharge State", "Discharge/relax state", "Charging state"),
            BitField(5, "EDV0 Reached", "Reached EDV0", "EDV0 not reached"),
            BitField(3, "Charge Termination", "Charge termination detected", "No charge termination"),
            BitField(2, "Discharge Termination", "Discharge termination detected", "No discharge termination"),
            BitField(1, "Fully Charged", "Fully charged", "Not fully charged"),
            BitField(0, "Fully Discharged", "Fully discharged", "Not fully discharged"),
        ])
        return rows

    def _decode_fg_mfg(self) -> list[Row]:
        """Decode Manufacturing Status from MAC subcommand 0x0057."""
        raw = self._read_mac_word(0x0057)
        rows = self._raw_rows(raw, 2, "Manufacturing Status", "MAC 0x0057", "Manufacturing and feature enable flags")
        self._append_bit_rows(rows, raw, [
            BitField(15, "Calibration Enable", "Calibration mode active", "Calibration mode inactive"),
            BitField(0, "Accumulate Discharge Current", "Discharge current integration enabled", "Discharge current integration disabled"),
            BitField(1, "Accumulate Charge Current", "Charge current integration enabled", "Charge current integration disabled"),
            BitField(2, "Ignore Self-Discharge", "Ignore self-discharge", "Include self-discharge"),
            BitField(3, "EOS Enable", "EOS determination enabled", "EOS determination disabled"),
            BitField(4, "Pin Control Enable", "Manual pin control enabled", "Manual pin control disabled"),
            BitField(5, "Lifetime Data Enable", "Lifetime data collection enabled", "Lifetime data collection disabled"),
            BitField(6, "WHr Termination Enable", "WHr charge termination enabled", "WHr charge termination disabled"),
        ])
        return rows

    def _decode_fg_eos_learn(self) -> list[Row]:
        """Decode EOS Learn Status (0x64/0x65): learn phase and abort/fault flags."""
        raw = self._read(FG_UNIT, 0x64, 2)
        rows = self._raw_rows(raw, 2, "EOS Learn Status", "0x64/0x65", "End-of-service learn phase and fault flags")
        self._append_bit_rows(rows, raw, [
            BitField(0, "Learn Discharge Phase", "Learn discharge phase active", "Learn discharge phase inactive"),
            BitField(1, "Learn Charge Phase", "Learn charge phase active", "Learn charge phase inactive"),
            BitField(2, "Learn Relax Phase", "Learn relax phase active", "Learn relax phase inactive"),
            BitField(3, "Periodic Learn Mode", "Periodic learning mode", "Manual learning mode"),
            BitField(4, "Learn Started by Command", "Started by EOS_START_LEARN", "Not started by EOS_START_LEARN"),
            BitField(5, "Learn Aborted by Command", "Aborted by EOS_ABORT_LEARN", "Not aborted by command"),
            BitField(6, "Learn Fault", "Learn fault occurred", "No learn fault"),
            BitField(7, "Learn Charge Timeout", "Learn charge timeout", "No learn charge timeout"),
            BitField(8, "Discharge Abort Current", "Discharge aborted by current", "Current criteria ok"),
            BitField(9, "Discharge Abort Temperature", "Discharge aborted by temperature", "Temperature criteria ok"),
            BitField(10, "Discharge Abort Time", "Discharge aborted by time", "Time criteria ok"),
            BitField(11, "Unexpected Current Detect", "Unexpected current detected", "No unexpected current"),
            BitField(12, "LDSG Edge Detect", "LDSG edge detected", "No LDSG edge detected"),
            BitField(13, "Voltage Restore Phase", "Voltage restore phase active", "Voltage restore inactive"),
            BitField(14, "New Rcell Learned", "New Rcell acquired", "No new Rcell acquired"),
            BitField(15, "Learn Complete", "Learn completed", "Learn not complete"),
        ])
        return rows

    def _decode_fg_eos_safety(self) -> list[Row]:
        """Decode EOS Safety Status (0x66/0x67): resistance alert and warning flags."""
        raw = self._read(FG_UNIT, 0x66, 2)
        rows = self._raw_rows(raw, 2, "EOS Safety Status", "0x66/0x67", "End-of-service alert and warning flags")
        self._append_bit_rows(rows, raw, [
            BitField(0, "Direct Resistance Alert", "Direct resistance alert", "No direct resistance alert"),
            BitField(1, "Resistance Slope Alert", "Resistance slope alert", "No resistance slope alert"),
            BitField(2, "Long-Term Slope Alert", "Long-term slope alert", "No long-term slope alert"),
            BitField(8, "Direct Resistance Warning", "Direct resistance warning", "No direct resistance warning"),
            BitField(9, "Resistance Slope Warning", "Resistance slope warning", "No resistance slope warning"),
            BitField(10, "Long-Term Slope Warning", "Long-term slope warning", "No long-term slope warning"),
        ])
        return rows

    def _decode_fg_eos(self) -> list[Row]:
        """Decode EOS Status (0x68): learning completion and validity flags."""
        raw = self._read(FG_UNIT, 0x68, 1)
        rows = self._raw_rows(raw, 1, "EOS Status", "0x68", "End-of-service progression and validity flags")
        self._append_bit_rows(rows, raw, [
            BitField(0, "Initial Rcell Complete", "Initial Rcell learning complete", "Initial Rcell learning incomplete"),
            BitField(1, "Initial RRate Complete", "Initial RRate learning complete", "Initial RRate learning incomplete"),
            BitField(2, "Rcell Reduction", "Rcell reduced >2%", "No significant Rcell reduction"),
            BitField(3, "RSD Long-Term Validity", "RSD long-term invalid", "RSD long-term valid"),
            BitField(4, "Learn Timer Validity", "Learn timer invalid", "Learn timer valid"),
            BitField(6, "Initial Rcell Learning Active", "Initial Rcell learning in progress", "Initial Rcell learning idle"),
            BitField(7, "Initial RRate Learning Active", "Initial RRate learning in progress", "Initial RRate learning idle"),
        ])
        return rows

    def _decode_fg_flash(self) -> list[Row]:
        """Compare the battery voltage (0x08) with the Flash Update OK threshold (MAC 0x4157)."""
        threshold_mv = self._read_mac_word(0x4157)
        voltage_mv = self._read(FG_UNIT, 0x08, 2)
        rows: list[Row] = [
            ("Flash Update Check", "MAC 0x4157 + 0x08", "Compares current voltage against flash update threshold"),
        ]
        if threshold_mv is None or voltage_mv is None:
            rows.append(("Update Check Status", "N/A", "Read failed"))
        else:
            status = "OK" if voltage_mv >= threshold_mv else "NOT OK"
            rows.extend([
                ("Threshold Voltage", f"{threshold_mv} mV", "Flash Update OK Voltage threshold from MAC 0x4157"),
                ("Current Voltage", f"{voltage_mv} mV", "Current measured battery voltage (register 0x08)"),
                ("Update Check Result", status, "OK when current voltage is greater than or equal to threshold"),
            ])
        return rows
