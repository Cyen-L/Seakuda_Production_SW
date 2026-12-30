"""Backup of the pre-change CAL_TEMP handlers from apps/BTS/app/services/test_runner.py.

Kept for reference only: not imported by the app. The live handlers now clear
the sensor's temperature offset to 0 before measuring.
"""


class CalTempBackup:
    """The CAL_TEMP code as it was before the zero-offset step was added."""

    def _run_cal_temp_step(self, step, result, limits=None):
        """Calibrate a temperature sensor on the BQ chip selected by Device.

        Command format: 'sensor,reference_temp' where sensor is a short name
        (0x08: TS1/TS2/TS3/IntTemp/ALERT/HDQ/CFETOFF/DFETOFF/DCHG/DDSG;
        0x55: IntTemp/ExtTemp) and reference_temp is a Celsius literal or a
        '[StepNumber]' reference.
        """
        addr = expr.parse_mcp_device_address(step.device)
        if addr is None:
            raise Exception("CAL_TEMP requires Device='MCP:0x..' to select the target chip")

        adapter = self.device_manager.get_adapter("MCP")
        if not adapter:
            raise Exception("MCP adapter not available")

        if addr == 0x55:
            self._cal_fg_temp(step, result, addr, adapter)
            return

        parts = [p.strip() for p in (step.command or "").split(",")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception("CAL_TEMP format: 'sensor,reference_temp' (e.g. 'TS3,25.5' or 'TS3,[3]')")

        sensor_name = parts[0]
        sensor = self._TEMP_SENSORS.get(sensor_name.upper())
        if sensor is None:
            raise Exception(
                f"CAL_TEMP unknown sensor: '{sensor_name}'. "
                f"Supported: {', '.join(sorted(self._TEMP_SENSORS))}"
            )

        temp_text = parts[1]
        if re.fullmatch(r'\[(\d+)\]', temp_text):
            reference_temp, _ = expr.resolve_measurement_reference(self.state, temp_text)
        else:
            try:
                reference_temp = float(temp_text)
            except ValueError:
                raise Exception(f"CAL_TEMP invalid reference_temp: '{temp_text}'")

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"CAL_TEMP write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int) -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = adapter.read_register(addr, reg, length)
            if val is None:
                raise Exception(f"CAL_TEMP read failed at reg={reg:#x}")
            return val

        raw = read_reg(sensor["reading"], 2)
        measured_temp = raw / 10 - 273.15

        temp_diff = reference_temp - measured_temp
        temp_diff = int(round(temp_diff * 10))

        calibration = sensor["calibration"]
        addr_low = calibration & 0xFF
        addr_high = (calibration >> 8) & 0xFF
        checksum = (~(temp_diff + addr_low + addr_high)) & 0xFF
        length = 2 + 1 + 2

        write_reg(0x3E, addr_low)
        write_reg(0x3F, addr_high)
        time.sleep(0.5)
        write_reg(0x40, temp_diff & 0xFF)
        write_reg(0x60, checksum)
        write_reg(0x61, length)

        time.sleep(1)

        calibrated_raw = read_reg(sensor["reading"], 2)
        calibrated_temp = calibrated_raw / 10 - 273.15

        result.response = f"{calibrated_temp:.2f}"
        result.measurement_items = [sensor_name]
        result.measurement_values = [calibrated_temp]
        result.measurement_units = ["C"]
        result.lower_limits = [None]
        result.upper_limits = [None]
        result.metadata["all_measurements"] = [
            {"item": sensor_name, "unit": "C", "value": calibrated_temp, "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (
            f"CAL_TEMP {sensor_name} reference={reference_temp} C, "
            f"measured={measured_temp:.2f} C, calibrated={calibrated_temp:.2f} C"
        )
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] CAL_TEMP {sensor_name} calibrated={calibrated_temp:.2f} C", "INFO")

    def _cal_fg_temp(self, step: TestStep, result: StepResult, addr: int, adapter):
        """BQ34110 (0x55) temperature calibration for IntTemp/ExtTemp."""
        parts = [p.strip() for p in (step.command or "").split(",")]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise Exception("CAL_TEMP format: 'sensor,reference_temp' (e.g. 'IntTemp,25.5')")

        sensor_name = parts[0]
        sensor = self._FG_TEMP_SENSORS.get(sensor_name.upper())
        if sensor is None:
            raise Exception(
                f"CAL_TEMP unknown sensor: '{sensor_name}'. Supported: {', '.join(sorted(self._FG_TEMP_SENSORS))}"
            )

        temp_text = parts[1]
        if re.fullmatch(r'\[(\d+)\]', temp_text):
            actual_temp, _ = expr.resolve_measurement_reference(self.state, temp_text)
        else:
            try:
                actual_temp = float(temp_text)
            except ValueError:
                raise Exception(f"CAL_TEMP invalid reference_temp: '{temp_text}'")

        def write_reg(reg: int, data: int):
            """Write one byte to the given register; raise when the adapter reports failure."""
            if not adapter.write_register(addr, reg, data):
                raise Exception(f"CAL_TEMP write failed at reg={reg:#x}")

        def read_reg(reg: int, length: int) -> int:
            """Read the given register value; raise when the chip returns no value."""
            val = adapter.read_register(addr, reg, length)
            if val is None:
                raise Exception(f"CAL_TEMP read failed at reg={reg:#x}")
            return val

        measured_list = []
        for _ in range(5):
            raw_data = read_reg(sensor["raw_count_reg"], 2)
            measured_list.append((raw_data - 2731.5) / 10.0)
            time.sleep(0.5)
        measured = sum(measured_list) / len(measured_list)

        temp_offset = round((actual_temp - measured) * 10)
        temp_offset_8b = temp_offset & 0xFF

        calibration_reg = sensor["calibration_reg"]
        cal_low = calibration_reg & 0xFF
        cal_high = (calibration_reg >> 8) & 0xFF
        checksum = (~(temp_offset_8b + cal_low + cal_high)) & 0xFF

        write_reg(0x3E, cal_low)
        write_reg(0x3F, cal_high)
        time.sleep(0.5)
        write_reg(0x40, temp_offset_8b)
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
            {"item": sensor_name, "unit": "C", "value": measured, "lower_limit": None, "higher_limit": None}
        ]
        result.result = "PASS"
        result.info = (
            f"CAL_TEMP {sensor_name} actual={actual_temp} C, measured={measured:.2f} C, "
            f"offset={temp_offset / 10:.1f} C"
        )
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[TestRunnerService] CAL_TEMP {sensor_name} offset={temp_offset / 10:.1f} C", "INFO")
