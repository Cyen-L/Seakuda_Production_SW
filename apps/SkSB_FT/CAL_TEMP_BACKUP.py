"""Backup of the pre-change CAL_TEMP handlers from apps/SkSB_FT/runner.py.

Kept for reference only: not imported by the app. The live handlers now clear
the sensor's temperature offset to 0 before measuring.
"""


class CalTempBackup:
    """The CAL_TEMP code as it was before the zero-offset step was added."""

    def _run_cal_temp_step(self, step, result, limits=None):
        """Calibrate a temperature sensor: 'sensor,reference_temp'.

        The reference is a Celsius literal or a '[StepNumber]' reference. The sensors
        are TS1/TS2/TS3/IntTemp/ALERT/HDQ/CFETOFF/DFETOFF/DCHG/DDSG on the BQ76952,
        and IntTemp/ExtTemp on the BQ34110.
        """
        addr, adapter = self._bq_chip(step, "CAL_TEMP")
        if addr == 0x55:
            self._cal_fg_temp(step, result, addr, adapter)
            return

        parts = [part.strip() for part in (step.command or "").split(",")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception("CAL_TEMP format: 'sensor,reference_temp' "
                            "(e.g. 'TS3,25.5' or 'TS3,[3]')")

        sensor_name = parts[0]
        sensor = self.TEMP_SENSORS.get(sensor_name.upper())
        if sensor is None:
            raise Exception(f"CAL_TEMP unknown sensor: '{sensor_name}'. Supported: "
                            f"{', '.join(sorted(self.TEMP_SENSORS))}")

        temp_text = parts[1]
        if re.fullmatch(r'\[(\d+)\]', temp_text):
            reference_temp, _measurement = expr.resolve_measurement_reference(
                self._active_run, temp_text)
        else:
            try:
                reference_temp = float(temp_text)
            except ValueError:
                raise Exception(f"CAL_TEMP invalid reference_temp: '{temp_text}'")

        write_reg, read_reg = self._bq_registers(addr, adapter, "CAL_TEMP")

        measured_temp = read_reg(sensor["reading"], 2) / 10 - 273.15
        temp_diff = int(round((reference_temp - measured_temp) * 10))

        calibration = sensor["calibration"]
        addr_low = calibration & 0xFF
        addr_high = (calibration >> 8) & 0xFF
        checksum = (~(temp_diff + addr_low + addr_high)) & 0xFF

        write_reg(0x3E, addr_low)
        write_reg(0x3F, addr_high)
        time.sleep(0.5)
        write_reg(0x40, temp_diff & 0xFF)
        write_reg(0x60, checksum)
        write_reg(0x61, 2 + 1 + 2)
        time.sleep(1)

        calibrated_temp = read_reg(sensor["reading"], 2) / 10 - 273.15

        result.response = f"{calibrated_temp:.2f}"
        result.measurement_items = [sensor_name]
        result.measurement_values = [calibrated_temp]
        result.measurement_units = ["C"]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": sensor_name, "unit": "C", "value": calibrated_temp,
             "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (f"CAL_TEMP {sensor_name} reference={reference_temp} C, "
                       f"measured={measured_temp:.2f} C, "
                       f"calibrated={calibrated_temp:.2f} C")

    def _cal_fg_temp(self, step, result, addr, adapter):
        """BQ34110 temperature calibration for IntTemp/ExtTemp."""
        parts = [part.strip() for part in (step.command or "").split(",")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception("CAL_TEMP format: 'sensor,reference_temp' "
                            "(e.g. 'IntTemp,25.5')")

        sensor_name = parts[0]
        sensor = self.FG_TEMP_SENSORS.get(sensor_name.upper())
        if sensor is None:
            raise Exception(f"CAL_TEMP unknown sensor: '{sensor_name}'. Supported: "
                            f"{', '.join(sorted(self.FG_TEMP_SENSORS))}")

        temp_text = parts[1]
        if re.fullmatch(r'\[(\d+)\]', temp_text):
            actual_temp, _measurement = expr.resolve_measurement_reference(
                self._active_run, temp_text)
        else:
            try:
                actual_temp = float(temp_text)
            except ValueError:
                raise Exception(f"CAL_TEMP invalid reference_temp: '{temp_text}'")

        write_reg, read_reg = self._bq_registers(addr, adapter, "CAL_TEMP")

        measured_list = []
        for _ in range(5):
            measured_list.append((read_reg(sensor["raw_count_reg"], 2) - 2731.5) / 10.0)
            time.sleep(0.5)
        measured = sum(measured_list) / len(measured_list)

        temp_offset = round((actual_temp - measured) * 10) & 0xFF
        calibration_reg = sensor["calibration_reg"]
        cal_low = calibration_reg & 0xFF
        cal_high = (calibration_reg >> 8) & 0xFF
        checksum = (~(temp_offset + cal_low + cal_high)) & 0xFF

        write_reg(0x3E, cal_low)
        write_reg(0x3F, cal_high)
        time.sleep(0.5)
        write_reg(0x40, temp_offset)
        write_reg(0x60, checksum)
        write_reg(0x61, 0x05)
        time.sleep(0.5)

        result.response = f"{measured:.2f}"
        result.measurement_items = [sensor_name]
        result.measurement_values = [measured]
        result.measurement_units = ["C"]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": sensor_name, "unit": "C", "value": measured,
             "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (f"CAL_TEMP {sensor_name} actual={actual_temp} C, "
                       f"measured={measured:.2f} C")
