"""Loads the station's test program: the step table and the limits it names.

The step table is the tester's own CSV (the BTS format). Only the columns the
station understands are read; the parser is the one BTS uses, so a program that
runs in the tester behaves the same here.
"""
from __future__ import annotations

import csv
import os
from typing import Dict, List, Tuple

import paths
import usb_ids
from models import Limit, TestStep, is_expression, resolve_limit_by_name

# The step table's columns, in the tester's own order.
STEP_COLUMNS = ("Step", "Enabled", "Device", "Action", "Command", "ResponseFormat",
                "RequiredPassedStep", "OnFail", "PassCriteria", "DelaySec", "OnDisplay",
                "TestItem", "TestDescription")

# The optional per-program device rules: one row per Device token this program wires
# differently from the station's own rules. Address and Baud may be left out.
DEVICE_FILE_COLUMNS = ("Device", "Type")

# Actions this station implements. A program that names one that is not here is
# refused at load time rather than failing halfway through a run.
SUPPORTED_ACTIONS = frozenset({
    "WRITE", "READ", "QUERY", "WAIT", "SLEEP",
    "MCP_READ", "MCP_READ_DSP", "MCP_WRITE", "MCP_WRITE_SUB", "READ_UPS", "WAIT_UPS",
    "BPS_READ", "BPS_WRITE",
    "CALCULATE", "TO_BYTE", "PACK_FLOAT", "COMPARE",
    "GET_INFO", "WRITE_SERIAL", "READ_SERIAL", "WRITE_OTP", "CHECK_CONNECTION",
    "DSP_WRITE_SERIAL", "DSP_READ_SERIAL",
    "CHECK_PF", "CHECK_SAFETY_A", "FLASH_IMAGE",
    "GET_RAW_ADC", "GET_ADC",
    "CAL_BOARD_OFFSET", "CAL_CC_OFFSET", "CAL_CCC", "CAL_TEMP", "CAL_VOL",
    "CAL_CURR",
    "TOGGLE", "CONFIRM", "INPUT", "VISUAL_CHECK", "HEX2BYTE", "BUTTON_CHECK",
    "WAIT_DEVICE", "SCRIPTING", "LCD_QUERY", "LCD_QUERY_CAL",
    "SERIAL_QUERY", "CHECK_OUTPUT",
})

ON_FAIL_VALUES = frozenset({"STOP", "RUN", "FINAL"})


class ProgramError(Exception):
    """A test program that cannot be loaded; the message is shown to the operator."""


def read_csv_rows(path, expected_columns=None) -> List[dict]:
    """
    Read a CSV into dicts.

    Trailing extra columns are tolerated - the tester's exports carry them - but
    a row that is short of the header is refused with a message that says so,
    rather than failing later on whichever column happened to come up empty.
    """
    try:
        with open(path, 'r', newline='', encoding='utf-8', errors='replace') as f:
            reader = csv.DictReader(f)
            fieldnames = reader.fieldnames or []
            if expected_columns:
                missing = [name for name in expected_columns if name not in fieldnames]
                if missing:
                    raise ProgramError(
                        f"{os.path.basename(str(path))}: missing column(s) "
                        f"{', '.join(missing)}; found {', '.join(fieldnames)}")
            rows = []
            for row_number, row in enumerate(reader, start=2):
                if expected_columns and any(row.get(name) is None for name in expected_columns):
                    raise ProgramError(
                        f"Row {row_number} has fewer fields than the header "
                        f"({len(fieldnames)} expected) - a value containing a comma "
                        "must be wrapped in double quotes")
                rows.append(row)
            return rows
    except OSError as exc:
        raise ProgramError(f"Cannot read {path}: {exc}") from exc
    except csv.Error as exc:
        raise ProgramError(f"Invalid CSV in {path}: {exc}") from exc


def _parse_binary_flag(value: object, field_name: str, row_number: int) -> bool:
    """A 0/1 column as a bool; anything else is refused with the row number."""
    text = str(value).strip()
    if text not in {'0', '1'}:
        raise ProgramError(f"Row {row_number}: {field_name} must be 0 or 1, got '{value}'")
    return text == '1'


def _parse_response_format(raw_text: str) -> List[Dict[str, str]]:
    """Split the ResponseFormat column into {'measurement', 'unit'} entries."""
    text = (raw_text or '').strip()
    if not text:
        return []

    response_format = []
    for item in (part.strip() for part in text.split(',') if part.strip()):
        if ':' in item:
            measurement, unit = item.split(':', 1)
            measurement, unit = measurement.strip(), unit.strip()
        elif item.startswith('<') and item.endswith('>'):
            segments = item[1:-1].strip().split()
            measurement = segments[0] if segments else ''
            unit = ' '.join(segments[1:]) if len(segments) > 1 else ''
        else:
            measurement, unit = item, ''
        response_format.append({'measurement': measurement, 'unit': unit})
    return response_format


def load_steps(steps_path) -> List[TestStep]:
    """Parse the step table, validating every row before a run can start."""
    if not steps_path.is_file():
        raise ProgramError(f"Test steps file not found: {steps_path}")

    steps = []
    for row_number, row in enumerate(read_csv_rows(steps_path, STEP_COLUMNS), start=2):
        try:
            enabled = _parse_binary_flag(row.get('Enabled', '1'), 'Enabled', row_number)
            on_display = _parse_binary_flag(row.get('OnDisplay', '1'), 'OnDisplay', row_number)
            action = (row.get('Action') or '').strip().upper()
            on_fail = (row.get('OnFail', 'STOP') or 'STOP').strip().upper()
            delay_sec = float(row.get('DelaySec', 0) or 0)

            if action and action not in SUPPORTED_ACTIONS:
                raise ProgramError(f"Row {row_number}: unsupported Action '{action}'")
            if enabled and not action:
                raise ProgramError(f"Row {row_number}: an enabled step needs an Action")
            if on_fail not in ON_FAIL_VALUES:
                raise ProgramError(
                    f"Row {row_number}: OnFail must be STOP, RUN or FINAL, got '{on_fail}'")
            if delay_sec < 0:
                raise ProgramError(f"Row {row_number}: DelaySec must be zero or more")

            raw_required = (row.get('RequiredPassedStep') or '').strip()
            required_pass_steps = [int(v.strip()) for v in raw_required.split(',') if v.strip()]
            raw_criteria = row.get('PassCriteria') or ''
            pass_criteria = [v.strip() for v in raw_criteria.split(',') if v.strip()]

            steps.append(TestStep(
                step_number=int(row['Step']),
                enabled=enabled,
                device=(row.get('Device') or '').strip(),
                action=action,
                command=row.get('Command', ''),
                response_format=_parse_response_format(row.get('ResponseFormat', '')),
                required_pass_steps=required_pass_steps,
                on_fail=on_fail,
                pass_criteria=pass_criteria,
                delay_sec=delay_sec,
                on_display=on_display,
                test_item=row.get('TestItem', ''),
                test_description=row.get('TestDescription', ''),
            ))
        except ProgramError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise ProgramError(f"Invalid step row {row_number}: {exc}") from exc

    _validate_step_sequence(steps)
    return steps


def _validate_step_sequence(steps: List[TestStep]):
    """Step numbers are unique and a dependency always names an earlier step."""
    seen = set()
    for step in steps:
        if step.step_number <= 0:
            raise ProgramError(f"Invalid step number: {step.step_number}")
        if step.step_number in seen:
            raise ProgramError(f"Duplicate step number: {step.step_number}")
        for required in step.required_pass_steps:
            if required not in seen:
                raise ProgramError(
                    f"Step {step.step_number} requires earlier step {required}")
        seen.add(step.step_number)


def load_limits(limits_path) -> Dict[str, Limit]:
    """Read the named limits the PassCriteria column refers to."""
    if limits_path is None or not limits_path.is_file():
        return {}

    limits: Dict[str, Limit] = {}
    for row_number, row in enumerate(read_csv_rows(limits_path), start=2):
        name = (row.get('LimitName') or '').strip()
        if not name:
            continue
        try:
            min_text = (row.get('Min') or '').strip()
            max_text = (row.get('Max') or '').strip()
            limits[name] = Limit(
                name=name,
                min=float(min_text) if min_text else None,
                max=float(max_text) if max_text else None,
            )
        except (TypeError, ValueError) as exc:
            raise ProgramError(
                f"Invalid limit row {row_number} in {limits_path.name}: {exc}") from exc
    return limits


def load_devices(devices_path) -> Dict[str, dict]:
    """
    The program's own device rules: token -> {'type', 'address', 'baud', 'deferred'}.

    One row per Device token this program wires differently from the station:

        Device,Type,Address,Baud,Deferred
        RLB1,RLB,COM14,,
        GSC,GSC,COM16,,
        MCP:0x08,MCP,,,1

    Address is optional - a COM port, a VISA resource, a <vid>:<pid> pair, that pair
    with the adapter's USB serial ('2184:0052@GEZ873356', to pick one of two boards
    that report the same ids) or a relay board's serial - and empty means "find it by
    type". A token this file does not mention keeps whatever the station's own rules
    say, so a program only lists what is different about it. The type is checked
    against the station's drivers by the caller, which is where they live.

    Deferred (optional, 1 or 0) says the run is what brings the device up, so the
    start gate must not wait for it - see deferred_tokens().
    """
    devices = {}
    seen = {}
    for row_number, row in enumerate(read_csv_rows(devices_path, DEVICE_FILE_COLUMNS),
                                     start=2):
        token = (row.get('Device') or '').strip()
        if not token:
            raise ProgramError(f"Row {row_number}: Device is empty - it is the name "
                               "the step table uses")
        if token.lower() in seen:
            raise ProgramError(f"Row {row_number}: {token} is already declared on "
                               f"row {seen[token.lower()]}")
        seen[token.lower()] = row_number

        device_type = (row.get('Type') or '').strip().upper()
        if not device_type:
            raise ProgramError(f"Row {row_number}: {token} needs a Type")

        address = (row.get('Address') or '').strip()
        pair_text, serial_number = usb_ids.split_serial(address)
        if serial_number is not None and not usb_ids.is_pair(pair_text):
            raise ProgramError(
                f"Row {row_number}: {token} Address '{address}': what comes before "
                "'@' must be a <vid>:<pid> pair")
        if pair_text and ':' in pair_text and '::' not in pair_text \
                and not usb_ids.is_pair(pair_text):
            raise ProgramError(
                f"Row {row_number}: {token} Address '{address}' has more than one ':' - "
                "a USB id pair is '<vid>:<pid>', and a VISA resource uses '::'")
        if usb_ids.is_pair(pair_text):
            try:
                usb_ids.parse(pair_text)
            except ValueError as exc:
                raise ProgramError(f"Row {row_number}: {token} Address: {exc}")

        baud_text = (row.get('Baud') or '').strip()
        if baud_text and not baud_text.isdigit():
            raise ProgramError(f"Row {row_number}: {token} Baud must be a whole "
                               f"number, got '{baud_text}'")

        deferred_text = (row.get('Deferred') or '').strip()
        deferred = (_parse_binary_flag(deferred_text, 'Deferred', row_number)
                    if deferred_text else False)

        devices[token] = {'type': device_type, 'address': address,
                          'baud': int(baud_text) if baud_text else None,
                          'deferred': deferred}
    return devices


def named_limits_used(steps: List[TestStep]) -> List[str]:
    """Every PassCriteria token that names a limit rather than an expression."""
    names = []
    for step in steps:
        if not step.enabled:
            continue
        for criteria in step.pass_criteria:
            text = criteria.strip()
            # '==text' and '*=text' are string criteria, not limit names.
            if text and not text.startswith(('==', '*=')) and not is_expression(text):
                if text not in names:
                    names.append(text)
    return names


def load_program(steps_csv, limits_csv) -> Tuple[List[TestStep], Dict[str, Limit], List[str]]:
    """
    Load the step table and its limits.

    Returns the steps, the limits, and the names the steps refer to that the
    limits file does not define - those steps would fail with "Unknown limit
    name", so the caller warns about them as soon as the program is loaded. A
    limit row with neither Min nor Max counts as undefined: it judges nothing, so
    a half-filled limits file reads as "not filled in yet" rather than as "pass".
    """
    steps_path = paths.resolve_app_path(steps_csv)
    limits_path = paths.resolve_app_path(limits_csv) if limits_csv else None

    steps = load_steps(steps_path)
    limits = load_limits(limits_path)
    missing = [name for name in named_limits_used(steps)
               if _judges_nothing(resolve_limit_by_name(limits, name))]
    return steps, limits, missing


def _judges_nothing(limit) -> bool:
    """True when the name resolves to nothing, or to a row with no Min and no Max."""
    return limit is None or (limit.min is None and limit.max is None)


def device_tokens(steps: List[TestStep]) -> List[str]:
    """
    The devices the program talks to, in the order they first appear.

    Only enabled steps count, and steps without a device (CALCULATE, GET_INFO,
    SLEEP) are skipped. This is what the Connection panel lists: one row per
    device the program actually uses.
    """
    tokens = []
    for step in steps:
        if not step.enabled:
            continue
        device = (step.device or '').strip()
        if not device:
            continue
        if device.upper() == 'N/A':
            continue
        if device not in tokens:
            tokens.append(device)
    return tokens


def deferred_tokens(steps: List[TestStep], declarations: Dict[str, dict] = None) -> List[str]:
    """
    The devices the run itself brings up, kept out of the start gate.

    A board powered from the unit under test does not exist before the run turns the
    supply on, so requiring it to be green before Start can never be satisfied. A
    program says so in one of two ways:

      * a WAIT_DEVICE step that names it - the program will connect this one mid-run
        (the LCD's data channel, and any board the operator plugs in);
      * `Deferred = 1` in its own devices.csv - there is nothing to wait for and the
        station can do nothing about it, because the chip behind an always-present
        bridge only answers once the run has powered it (MCP:0x08 on a BUB board).

    Either way the token is left out of the gate and the Connection panel shows it
    as waiting rather than missing.
    """
    tokens = []

    def add(device):
        """Add one token once, comparing case-insensitively (tokens differ only in case)."""
        text = (device or '').strip()
        if text and text.lower() not in [token.lower() for token in tokens]:
            tokens.append(text)

    for step in steps:
        if not step.enabled or step.action.upper() != 'WAIT_DEVICE':
            continue
        add(step.device)
    for token, declaration in (declarations or {}).items():
        if declaration.get('deferred'):
            add(token)
    return tokens
