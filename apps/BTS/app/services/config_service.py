# ./app/services/config_service.py
'''Load and verify test configurations from CSV files in the configs directory.'''

# Import libraries
import csv
import os
from typing import List, Dict

# Import modules
from app.state import AppState
from app.events import EventBus
from domain.test_step import TestStep
from domain.limit import Limit
from infrastructure.file_io import FileIO

class ConfigService:
    """Read test-plan CSVs (config/test_steps) and limit CSVs (config/limits) into AppState."""
    SUPPORTED_ACTIONS = frozenset({
        "WRITE", "READ", "READ_UPS", "QUERY", "SLEEP", "WAIT", "WAIT_UPS", "MCP_READ", "MCP_WRITE",
        "CALCULATE", "TO_BYTE", "PACK_FLOAT", "COMPARE", "TOGGLE", "SCRIPTING", "INPUT", "FLASH_IMAGE", "CONFIRM", "BPS_WRITE", "BPS_READ", "GET_INFO", "WRITE_SERIAL", "READ_SERIAL", "CAL_BOARD_OFFSET", "GET_RAW_ADC", "GET_ADC", "CAL_CCC", "CAL_TEMP", "WRITE_OTP", "CAL_CC_OFFSET", "CAL_VOL", "CAL_VOL_NOADC", "CAL_CURR", "CHECK_PF", "MCP_WRITE_SUB", "CHECK_SAFETY_A", "FLASH_DSP", "CHECK_CONNECTION", "SET_GPIO", "ACC_MEASURE",
    })

    def __init__(self, state: AppState, event_bus: EventBus, root_dir: str):
        '''Initialize the ConfigService with references to the application state, event bus, and root directory for loading configuration files'''
        
        # Store references to the application state, event bus, and root directory for later use in loading and validating configuration files
        self.state = state
        self.event_bus = event_bus
        self.root_dir = root_dir
    
    def list_available_configs(self) -> List[str]:
        '''List all available configuration files in the configs directory'''
        
        # Obtain the path to the configs directory
        configs_dir = os.path.join(self.root_dir, 'config', 'test_steps')

        # Check if the configs directory exists, if not return an empty list
        if not os.path.exists(configs_dir):
            return []
        
        # List all files in the configs directory that end with .csv and return their names as a list
        return sorted(f[:-4] for f in os.listdir(configs_dir) if f.endswith('.csv'))
    
    def load_config(self, config_name: str):
        '''Load the specified configuration file, parse its test steps and limits, and update the application state accordingly'''
        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[ConfigService] Load started: config={config_name}", "INFO")
        try:
            # Parse the test steps and limits CSV file for the specified configuration
            steps = self._parse_steps(config_name)
            limits = self._parse_limits(config_name)
        except (FileNotFoundError, ValueError, csv.Error) as exc:
            self.event_bus.emit(EventBus.LOG_MESSAGE, f"[ConfigService] Load failed: config={config_name}, error={exc}", "ERROR", popup=True)
            return False

        # Save the parsed test steps and limits to the application state, and set the current configuration name to the specified config_name
        self.state.set_config(steps, limits, config_name)

        self.event_bus.emit(EventBus.LOG_MESSAGE, f"[ConfigService] Load completed: config={config_name}, steps={len(steps)}, limits={len(limits)}", "INFO")
        # Publish event so UI can refresh immediately.
        self.event_bus.emit(EventBus.CONFIG_LOADED, config_name)
        return True
    
    def _parse_steps(self, config_name: str) -> List[TestStep]:
        '''Parse the test steps CSV file and return a list of TestStep objects'''
        
        # Get the path to the test steps CSV file for the specified configuration
        steps_path = os.path.join(self.root_dir, "config", "test_steps", f"{config_name}.csv")

        # Check if the test steps file exists, if not raise an error
        if not os.path.exists(steps_path):
            raise FileNotFoundError(f"Test steps file not found: {steps_path}")

        # Initialize an empty list and start reading the CSV file
        steps = []
        rows = FileIO.read_csv_safe(steps_path)
        for row_index, row in enumerate(rows, start=2):
            try:
                enabled = self._parse_binary_flag(row.get('Enabled', '1'), 'Enabled')
                on_display = self._parse_binary_flag(row.get('OnDisplay', '1'), 'OnDisplay')
                action = (row.get('Action') or '').strip().upper()
                on_fail = (row.get('OnFail', 'STOP') or 'STOP').strip().upper()
                delay_sec = float(row.get('DelaySec', 0) or 0)

                if action and action not in self.SUPPORTED_ACTIONS:
                    raise ValueError(f"Unsupported Action '{action}'")
                if enabled and not action:
                    raise ValueError("Enabled step requires an Action")
                if on_fail not in {'STOP', 'RUN', 'FINAL'}:
                    raise ValueError(f"OnFail must be STOP, RUN or FINAL, got '{on_fail}'")
                if delay_sec < 0:
                    raise ValueError("DelaySec must be greater than or equal to zero")

                raw_response_format = row.get('ResponseFormat', '').strip()
                if raw_response_format:
                    items = [part.strip() for part in raw_response_format.split(',') if part.strip()]
                    response_format = []
                    for item in items:
                        if ':' in item:
                            parts = item.split(':', 1)
                            measurement = parts[0].strip()
                            unit = parts[1].strip() if len(parts) > 1 else ''
                        elif item.startswith('<') and item.endswith('>'):
                            content = item[1:-1].strip()
                            segs = content.split()
                            measurement = segs[0] if segs else ''
                            unit = ' '.join(segs[1:]) if len(segs) > 1 else ''
                        else:
                            measurement = item
                            unit = ''
                        response_format.append({'measurement': measurement, 'unit': unit})
                else:
                    response_format = []

                raw_required_pass_steps = row.get('RequiredPassedStep', '')
                required_pass_steps = [int(val.strip()) for val in raw_required_pass_steps.split(',') if val.strip()] if raw_required_pass_steps else []
                raw_pass_criteria = row.get('PassCriteria', '')
                pass_criteria = [val.strip() for val in raw_pass_criteria.split(',') if val.strip()]

                step = TestStep(
                    step_number=int(row['Step']),
                    enabled=enabled,
                    device=row.get('Device', '').strip(),
                    action=action,
                    command=row.get('Command', ''),
                    response_format=response_format,
                    required_pass_steps=required_pass_steps,
                    on_fail=on_fail,
                    pass_criteria=pass_criteria,
                    delay_sec=delay_sec,
                    on_display=on_display,
                    test_item=row.get('TestItem', ''),
                    test_description=row.get('TestDescription', '')
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"Invalid test step row {row_index} in '{config_name}': {exc}") from exc

            steps.append(step)

        self._validate_step_sequence(config_name, steps)
        return steps

    @staticmethod
    def _parse_binary_flag(value: object, field_name: str) -> bool:
        """Parse a 0/1 CSV flag into a bool, rejecting any other value."""
        text = str(value).strip()
        if text not in {'0', '1'}:
            raise ValueError(f"{field_name} must be 0 or 1, got '{value}'")
        return text == '1'

    @staticmethod
    def _validate_step_sequence(config_name: str, steps: List[TestStep]):
        """Ensure step numbers are positive, unique, and only reference earlier steps as dependencies."""
        prior_step_numbers: set[int] = set()
        for step in steps:
            if step.step_number <= 0:
                raise ValueError(f"Invalid step number in '{config_name}': {step.step_number}")
            if step.step_number in prior_step_numbers:
                raise ValueError(f"Duplicate step number in '{config_name}': {step.step_number}")
            for required_step in step.required_pass_steps:
                if required_step not in prior_step_numbers:
                    raise ValueError(
                        f"Step {step.step_number} in '{config_name}' requires earlier step {required_step}"
                    )
            prior_step_numbers.add(step.step_number)

    def _parse_limits(self, config_name: str) -> Dict[str, Limit]:
        '''Parse the limits CSV file for the specified configuration and return a dictionary of Limit objects'''

        # Retrieve the path to the limits CSV file and initialize an empty dictionary to store the limits
        limits_path = os.path.join(self.root_dir, "config", "limits", f"{config_name}.csv")
        limits = {}

        # Retrieve the path to the global limits CSV file
        global_path = os.path.join(self.root_dir, "config", "limits", "global.csv")

        # Initialize a list of paths to check for limits, starting with the global limits file if it exists
        paths = [global_path] if os.path.exists(global_path) else []
        if os.path.exists(limits_path):
            paths.append(limits_path)

        # Start reading the limits from the specified paths
        for path in paths:
            for row_index, row in enumerate(FileIO.read_csv_safe(path), start=2):
                name = row.get('LimitName', '').strip()
                if not name:
                    continue
                try:
                    min_val = float(row['Min']) if row.get('Min', '') != '' else None
                    max_val = float(row['Max']) if row.get('Max', '') != '' else None
                except (ValueError, KeyError) as exc:
                    raise ValueError(f"Invalid limit row {row_index} in '{os.path.basename(path)}': {exc}") from exc
                limits[name] = Limit(name=name, min=min_val, max=max_val)

        return limits
    
    def preview_config(self, config_name: str) -> dict:
        '''Preview the specified config file without fully loading it, returning a summary of its contents'''

        # Parse the steps and limits for the specified configuration
        steps = self._parse_steps(config_name)

        # Parse matching limits CSV into a dictionary.
        limits = self._parse_limits(config_name)
        return {'steps': steps, 'limits': limits}
    