"""Pure calculation, byte-packing, and step-reference helpers for test steps.

Extracted from TestRunnerService so the expression evaluator and reference
resolution can be tested and reused without instantiating the full runner.
Functions that need run state take it as an explicit argument; everything else
is a pure function.
"""

from __future__ import annotations

import ast
import re

from domain.test_step import TestStep


# ----------------------------------------------------------------------
# Step-reference resolution (needs run state)
# ----------------------------------------------------------------------

def resolve_measurement_reference(state, reference: str) -> tuple[float, dict]:
    """Resolve a reference like '[12]' or '[12:2]' to a numeric measurement of an earlier step.

    The bracketed number is the step number; the optional second index is the
    1-based position among that step's numeric measurements. Returns the float
    value and the measurement descriptor (item/unit/value).
    """
    ref_text = (reference or "").strip()
    match = re.fullmatch(r'\[(\d+)(?::(\d+))?\]', ref_text)
    if not match:
        raise Exception(f"Invalid step measurement reference: '{reference}'")

    step_number = int(match.group(1))
    measurement_index = int(match.group(2)) if match.group(2) else None
    with state.locked():
        active_run = state.run.current_run
    if active_run is None:
        raise Exception("No active run available for step reference resolution")

    step_result = next((sr for sr in active_run.results if sr.step_number == step_number), None)
    if step_result is None:
        raise Exception(f"Referenced step {step_number} has no result yet")

    measurements = step_result.metadata.get('all_measurements') if step_result.metadata else None
    if measurements:
        numeric_measurements = [m for m in measurements if isinstance(m.get('value'), (int, float))]
    else:
        numeric_measurements = []

    if not numeric_measurements:
        numeric_measurements = []
        for idx, value in enumerate(step_result.measurement_values):
            if isinstance(value, (int, float)):
                numeric_measurements.append({
                    'item': step_result.measurement_items[idx] if idx < len(step_result.measurement_items) else f'Value{idx+1}',
                    'unit': step_result.measurement_units[idx] if idx < len(step_result.measurement_units) else '',
                    'value': value,
                })

    if not numeric_measurements:
        raise Exception(f"Referenced step {step_number} has no numeric measurement")
    if measurement_index is not None:
        if measurement_index < 1 or measurement_index > len(numeric_measurements):
            raise Exception(
                f"Referenced step {step_number} measurement index {measurement_index} is out of range; "
                f"found {len(numeric_measurements)} numeric measurement(s)"
            )
        measurement = numeric_measurements[measurement_index - 1]
        return float(measurement['value']), measurement

    if len(numeric_measurements) != 1:
        raise Exception(f"Referenced step {step_number} must have exactly one numeric measurement; found {len(numeric_measurements)}")

    measurement = numeric_measurements[0]
    return float(measurement['value']), measurement


def resolve_byte_payload_reference(state, reference: str) -> tuple[list[int], dict]:
    """Resolve a '[N]' reference to the byte payload produced by step N (TO_BYTE/PACK_FLOAT)."""
    ref_text = (reference or "").strip()
    match = re.fullmatch(r'\[(\d+)\]', ref_text)
    if not match:
        raise Exception(f"Invalid step reference: '{reference}'")

    step_number = int(match.group(1))
    with state.locked():
        active_run = state.run.current_run
    if active_run is None:
        raise Exception("No active run available for TO_BYTE reference resolution")

    step_result = next((sr for sr in active_run.results if sr.step_number == step_number), None)
    if step_result is None:
        raise Exception(f"Referenced step {step_number} has no result yet")

    payload_meta = step_result.metadata.get('byte_payload') if step_result.metadata else None
    if not isinstance(payload_meta, dict):
        raise Exception(f"Referenced step {step_number} is not a byte-producing output (TO_BYTE/PACK_FLOAT)")

    raw_bytes = payload_meta.get('bytes')
    if not isinstance(raw_bytes, list) or not raw_bytes:
        raise Exception(f"Referenced step {step_number} has no byte payload")

    byte_values: list[int] = []
    for idx, val in enumerate(raw_bytes):
        if not isinstance(val, int):
            raise Exception(f"Referenced step {step_number} has invalid byte at index {idx}")
        if val < 0 or val > 255:
            raise Exception(f"Referenced step {step_number} byte out of range at index {idx}: {val}")
        byte_values.append(val)

    return byte_values, payload_meta


def resolve_calculate_reference(state, reference: str) -> tuple[float | list[int], dict]:
    """Resolve a CALCULATE reference to either a numeric measurement or a byte payload.

    Tries the numeric path first and falls back to byte payloads so CALCULATE can
    pass raw bytes (e.g. SUM([5])) produced by an earlier packing step.
    """
    match = re.fullmatch(r'\[(\d+)(?::(\d+))?\]', reference or "")
    if not match:
        raise Exception(f"Invalid CALCULATE reference: '{reference}'")
    step_number = int(match.group(1))

    try:
        value, measurement = resolve_measurement_reference(state, reference)
        return value, {
            'step_number': step_number,
            'item': measurement.get('item', reference),
            'unit': measurement.get('unit', ''),
            'value': value,
            'kind': 'numeric',
        }
    except Exception as numeric_exc:
        try:
            byte_values, payload_meta = resolve_byte_payload_reference(state, reference)
        except Exception:
            raise Exception(str(numeric_exc))

        action_name = str(payload_meta.get('action', 'BYTE_PAYLOAD'))
        return byte_values, {
            'step_number': step_number,
            'item': action_name,
            'unit': 'bytes',
            'value': byte_values,
            'kind': 'bytes',
        }


def substitute_measurement_references(state, expression: str) -> tuple[str, list[dict]]:
    """Replace every '[N]' / '[N:M]' token with its evaluated value and collect the sources used."""
    source_measurements: list[dict] = []

    def replace_reference(match: re.Match) -> str:
        """Turn one matched reference token into its literal value for the expression."""
        reference = match.group(0)
        value, measurement = resolve_calculate_reference(state, reference)
        source_measurements.append(measurement)
        return repr(value)

    substituted_expression = re.sub(r'\[\d+(?::\d+)?\]', replace_reference, expression)
    return substituted_expression, source_measurements


def parse_pack_float_data_value(state, token: str) -> float:
    """Parse a PACK_FLOAT data token: a numeric literal or a '[Step]' measurement reference."""
    reference_match = re.fullmatch(r'\[(\d+)\]', token or "")
    if reference_match:
        value, _ = resolve_measurement_reference(state, token)
        return float(value)

    try:
        return float(token)
    except ValueError:
        raise Exception(f"Invalid PACK_FLOAT data value: '{token}'. Use numeric literal or [StepNumber]")


def parse_to_byte_data_value(state, token: str) -> int:
    """Parse a TO_BYTE data token: an integer literal (0x.. allowed) or a '[Step]' measurement reference."""
    reference_match = re.fullmatch(r'\[(\d+)\]', token or "")
    if reference_match:
        value, _ = resolve_measurement_reference(state, token)
        if not float(value).is_integer():
            raise Exception(f"TO_BYTE referenced step {reference_match.group(1)} value must be an integer")
        return int(value)

    try:
        return int(token, 0)
    except ValueError:
        raise Exception(f"Invalid TO_BYTE data value: '{token}'. Use integer literal or [StepNumber]")


# ----------------------------------------------------------------------
# Pure calculation helpers
# ----------------------------------------------------------------------

def normalize_calculate_expression(expression: str) -> str:
    """Normalize a CALCULATE expression: AND/OR/NOT keywords and IF(...),a,b shorthand."""
    text = (expression or "").strip()
    if not text:
        raise Exception("CALCULATE expression is empty")

    # Support operator-friendly boolean keywords.
    text = re.sub(r'\bAND\b', 'and', text, flags=re.IGNORECASE)
    text = re.sub(r'\bOR\b', 'or', text, flags=re.IGNORECASE)
    text = re.sub(r'\bNOT\b', 'not', text, flags=re.IGNORECASE)

    # Support shorthand IF(cond),a,b by rewriting to IF(cond,a,b).
    if re.match(r'^\s*IF\s*\(', text, flags=re.IGNORECASE):
        open_idx = text.find('(')
        depth = 0
        close_idx = -1
        for idx in range(open_idx, len(text)):
            char = text[idx]
            if char == '(':
                depth += 1
            elif char == ')':
                depth -= 1
                if depth == 0:
                    close_idx = idx
                    break
        if close_idx != -1:
            tail = text[close_idx + 1:].lstrip()
            if tail.startswith(','):
                text = f"{text[:close_idx]}{tail})"

    return text


def evaluate_calculate_expression(expression: str) -> float:
    """Evaluate a normalized CALCULATE expression with a restricted AST walker (no eval).

    Supports arithmetic, boolean/comparison operators, lists/tuples, and the
    functions IF, MIN, MAX, ABS, ROUND and SUM. The result must be numeric.
    """
    try:
        parsed = ast.parse(expression, mode='eval')
    except SyntaxError as exc:
        raise Exception(f"CALCULATE syntax error: {exc.msg}")

    def eval_node(node):
        """Recursively evaluate one AST node, rejecting anything outside the whitelist."""
        if isinstance(node, ast.Expression):
            return eval_node(node.body)

        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool):
                return node.value
            if isinstance(node.value, (int, float)):
                return float(node.value)
            raise Exception("Only numeric constants are allowed")

        if isinstance(node, ast.List):
            return [eval_node(item) for item in node.elts]

        if isinstance(node, ast.Tuple):
            return tuple(eval_node(item) for item in node.elts)

        if isinstance(node, ast.UnaryOp):
            operand = eval_node(node.operand)
            if isinstance(node.op, ast.UAdd):
                return +float(operand)
            if isinstance(node.op, ast.USub):
                return -float(operand)
            if isinstance(node.op, ast.Not):
                return not bool(operand)
            if isinstance(node.op, ast.Invert):
                return int(~int(operand))
            raise Exception("Unsupported unary operator")

        if isinstance(node, ast.BinOp):
            left = eval_node(node.left)
            right = eval_node(node.right)
            if isinstance(node.op, ast.Add):
                return float(left) + float(right)
            if isinstance(node.op, ast.Sub):
                return float(left) - float(right)
            if isinstance(node.op, ast.Mult):
                return float(left) * float(right)
            if isinstance(node.op, ast.Div):
                return float(left) / float(right)
            if isinstance(node.op, ast.FloorDiv):
                return float(left) // float(right)
            if isinstance(node.op, ast.Mod):
                return float(left) % float(right)
            if isinstance(node.op, ast.BitAnd):
                return int(left) & int(right)
            raise Exception("Unsupported arithmetic operator")

        if isinstance(node, ast.BoolOp):
            values = [bool(eval_node(v)) for v in node.values]
            if isinstance(node.op, ast.And):
                return all(values)
            if isinstance(node.op, ast.Or):
                return any(values)
            raise Exception("Unsupported boolean operator")

        if isinstance(node, ast.Compare):
            left = eval_node(node.left)
            for operator, comparator_node in zip(node.ops, node.comparators):
                right = eval_node(comparator_node)
                if isinstance(operator, ast.Gt):
                    ok = float(left) > float(right)
                elif isinstance(operator, ast.GtE):
                    ok = float(left) >= float(right)
                elif isinstance(operator, ast.Lt):
                    ok = float(left) < float(right)
                elif isinstance(operator, ast.LtE):
                    ok = float(left) <= float(right)
                elif isinstance(operator, ast.Eq):
                    ok = float(left) == float(right)
                elif isinstance(operator, ast.NotEq):
                    ok = float(left) != float(right)
                else:
                    raise Exception("Unsupported comparison operator")
                if not ok:
                    return False
                left = right
            return True

        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise Exception("Only simple function calls are allowed")
            fn_name = node.func.id.upper()
            args = [eval_node(arg) for arg in node.args]
            if node.keywords:
                raise Exception("Keyword arguments are not allowed")

            if fn_name == 'IF':
                if len(args) != 3:
                    raise Exception("IF requires exactly 3 arguments")
                return args[1] if bool(args[0]) else args[2]
            if fn_name == 'MIN':
                if not args:
                    raise Exception("MIN requires at least 1 argument")
                return min(float(a) for a in args)
            if fn_name == 'MAX':
                if not args:
                    raise Exception("MAX requires at least 1 argument")
                return max(float(a) for a in args)
            if fn_name == 'ABS':
                if len(args) != 1:
                    raise Exception("ABS requires exactly 1 argument")
                return abs(float(args[0]))
            if fn_name == 'ROUND':
                if len(args) != 1:
                    raise Exception("ROUND requires exactly 1 argument")
                return int(round(float(args[0])))
            if fn_name == 'SUM':
                if len(args) != 1:
                    raise Exception("SUM requires exactly 1 argument")
                data = args[0]
                if isinstance(data, (list, tuple)):
                    return sum(float(v) for v in data)
                return float(data)
            raise Exception(f"Unsupported function '{node.func.id}'")

        if isinstance(node, ast.Name):
            raise Exception(f"Unknown identifier '{node.id}'")

        raise Exception("Expression contains unsupported syntax")

    value = eval_node(parsed)
    if isinstance(value, bool):
        return float(value)
    if not isinstance(value, (int, float)):
        raise Exception("CALCULATE expression must evaluate to a number")
    return float(value)


def resolve_output_measurement_format(step: TestStep, default_name: str) -> tuple[str, str]:
    """Return the (measurement name, unit) a computed step should report from its response_format."""
    if step.response_format:
        fmt = step.response_format[0] or {}
        return fmt.get('measurement', default_name) or default_name, fmt.get('unit', '') or ''
    return default_name, ''


def parse_compare_tolerance(pass_criteria: list[str]) -> float:
    """Parse a COMPARE step tolerance from the first criteria entry ('0.5' or 'tol=0.5')."""
    if not pass_criteria:
        return 0.0

    tolerance_text = next((item.strip() for item in pass_criteria if item and item.strip()), "")
    if not tolerance_text:
        return 0.0

    if tolerance_text.lower().startswith('tol='):
        tolerance_text = tolerance_text[4:].strip()

    try:
        tolerance = float(tolerance_text)
    except ValueError:
        raise Exception(f"Invalid COMPARE tolerance value: '{tolerance_text}'")

    if tolerance < 0:
        raise Exception("COMPARE tolerance must be >= 0")
    return tolerance


def evaluate_comparison(left_value: float, right_value: float, operator: str, tolerance: float) -> bool:
    """Compare two values with an operator, applying the tolerance as an inclusive band."""
    if operator == '==':
        return abs(left_value - right_value) <= tolerance
    if operator == '!=':
        return abs(left_value - right_value) > tolerance
    if operator == '>':
        return left_value > (right_value + tolerance)
    if operator == '<':
        return left_value < (right_value - tolerance)
    if operator == '>=':
        return left_value >= (right_value - tolerance)
    if operator == '<=':
        return left_value <= (right_value + tolerance)
    raise Exception(f"Unsupported comparison operator '{operator}'")


def normalize_byte_order(byte_order_text: str, field_name: str = "byte order") -> str:
    """Normalize a byte-order string to 'little' or 'big', accepting le/lsb and be/msb aliases."""
    value = (byte_order_text or "").strip().lower()
    alias_map = {
        "little": "little",
        "le": "little",
        "lsb": "little",
        "big": "big",
        "be": "big",
        "msb": "big",
    }
    normalized = alias_map.get(value)
    if not normalized:
        raise Exception(
            f"Invalid {field_name}: '{byte_order_text}'. Supported values: little/big (or aliases le/be/lsb/msb)"
        )
    return normalized


def normalize_byte_order_strict(byte_order_text: str, field_name: str = "byte order") -> str:
    """Normalize a byte-order string accepting only the exact words 'little' or 'big'."""
    value = (byte_order_text or "").strip().lower()
    if value in ("little", "big"):
        return value
    raise Exception(f"Invalid {field_name}: '{byte_order_text}'. Supported values: little or big")


def normalize_signed_flag(value: str) -> tuple[bool, str]:
    """Parse a TO_BYTE signed flag ('True'/'False') into (bool, canonical text)."""
    text = (value or "").strip().lower()
    if text == "true":
        return True, "True"
    if text == "false":
        return False, "False"
    raise Exception(f"Invalid TO_BYTE signed value: '{value}'. Supported values: True or False")


def normalize_pack_float_format(fmt: str) -> str:
    """Validate a struct-style float format ('f', '<f', '>f', '=f', '!f') and return it."""
    text = (fmt or "").strip()
    supported = {"f", "<f", ">f", "=f", "!f"}
    if text not in supported:
        raise Exception(f"Invalid PACK_FLOAT format: '{fmt}'. Supported values: f, <f, >f, =f, !f")
    return text


def parse_mcp_device_address(device_label: str) -> int | None:
    """Parse an MCP device label like 'MCP:0x05' and return the integer address."""
    if not device_label:
        return None
    text = str(device_label).strip()
    if not text.upper().startswith("MCP"):
        return None
    if ":" not in text:
        return None
    raw_addr = text.split(":", 1)[1].strip()
    if not raw_addr:
        return None
    try:
        return int(raw_addr, 0)
    except ValueError:
        return None
