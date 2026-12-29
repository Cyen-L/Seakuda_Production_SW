"""Calculation, byte-packing and step-reference helpers for test steps.

Ported from BTS (apps/BTS/app/services/expression_evaluator.py). The reference
resolvers take the active TestRun directly instead of reaching into a global
state object, so the runner owns its run and nothing else can change it
underneath.
"""
from __future__ import annotations

import ast
import re

from models import TestRun, TestStep


# ----------------------------------------------------------------------
# Step-reference resolution
# ----------------------------------------------------------------------

def resolve_measurement_reference(active_run: TestRun, reference: str):
    """Resolve '[4]' or '[64:1]' to (value, measurement) from an earlier step."""
    ref_text = (reference or "").strip()
    match = re.fullmatch(r'\[(\d+)(?::(\d+))?\]', ref_text)
    if not match:
        raise Exception(f"Invalid step measurement reference: '{reference}'")

    step_number = int(match.group(1))
    measurement_index = int(match.group(2)) if match.group(2) else None
    if active_run is None:
        raise Exception("No active run available for step reference resolution")

    step_result = next((sr for sr in active_run.results if sr.step_number == step_number), None)
    if step_result is None:
        raise Exception(f"Referenced step {step_number} has no result yet")

    measurements = step_result.metadata.get('all_measurements') if step_result.metadata else None
    numeric_measurements = []
    if measurements:
        numeric_measurements = [m for m in measurements if isinstance(m.get('value'), (int, float))]
    if not numeric_measurements:
        for idx, value in enumerate(step_result.measurement_values):
            if isinstance(value, (int, float)):
                numeric_measurements.append({
                    'item': (step_result.measurement_items[idx]
                             if idx < len(step_result.measurement_items) else f'Value{idx+1}'),
                    'unit': (step_result.measurement_units[idx]
                             if idx < len(step_result.measurement_units) else ''),
                    'value': value,
                })

    if not numeric_measurements:
        raise Exception(f"Referenced step {step_number} has no numeric measurement")
    if measurement_index is not None:
        if measurement_index < 1 or measurement_index > len(numeric_measurements):
            raise Exception(
                f"Referenced step {step_number} measurement index {measurement_index} is out of range; "
                f"found {len(numeric_measurements)} numeric measurement(s)")
        measurement = numeric_measurements[measurement_index - 1]
        return float(measurement['value']), measurement

    if len(numeric_measurements) != 1:
        raise Exception(
            f"Referenced step {step_number} must have exactly one numeric measurement; "
            f"found {len(numeric_measurements)}")

    measurement = numeric_measurements[0]
    return float(measurement['value']), measurement


def resolve_byte_payload_reference(active_run: TestRun, reference: str):
    """Resolve '[7]' to (byte values, metadata) produced by HEX2BYTE/TO_BYTE/PACK_FLOAT."""
    ref_text = (reference or "").strip()
    match = re.fullmatch(r'\[(\d+)\]', ref_text)
    if not match:
        raise Exception(f"Invalid step reference: '{reference}'")

    step_number = int(match.group(1))
    if active_run is None:
        raise Exception("No active run available for byte reference resolution")

    step_result = next((sr for sr in active_run.results if sr.step_number == step_number), None)
    if step_result is None:
        raise Exception(f"Referenced step {step_number} has no result yet")

    payload_meta = step_result.metadata.get('byte_payload') if step_result.metadata else None
    if not isinstance(payload_meta, dict):
        raise Exception(
            f"Referenced step {step_number} is not a byte-producing output "
            "(HEX2BYTE/TO_BYTE/PACK_FLOAT)")

    raw_bytes = payload_meta.get('bytes')
    if not isinstance(raw_bytes, list) or not raw_bytes:
        raise Exception(f"Referenced step {step_number} has no byte payload")

    byte_values = []
    for idx, val in enumerate(raw_bytes):
        if not isinstance(val, int):
            raise Exception(f"Referenced step {step_number} has invalid byte at index {idx}")
        if val < 0 or val > 255:
            raise Exception(
                f"Referenced step {step_number} byte out of range at index {idx}: {val}")
        byte_values.append(val)

    return byte_values, payload_meta


def resolve_calculate_reference(active_run: TestRun, reference: str):
    """Resolve a CALCULATE reference to a number, or to a byte payload."""
    match = re.fullmatch(r'\[(\d+)(?::(\d+))?\]', reference or "")
    if not match:
        raise Exception(f"Invalid CALCULATE reference: '{reference}'")
    step_number = int(match.group(1))

    try:
        value, measurement = resolve_measurement_reference(active_run, reference)
        return value, {
            'step_number': step_number,
            'item': measurement.get('item', reference),
            'unit': measurement.get('unit', ''),
            'value': value,
            'kind': 'numeric',
        }
    except Exception as numeric_exc:
        try:
            byte_values, payload_meta = resolve_byte_payload_reference(active_run, reference)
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


def substitute_measurement_references(active_run: TestRun, expression: str):
    """Replace '[n]' references in an expression with their literal values."""
    source_measurements = []

    def replace_reference(match):
        """One '[n]' reference: its literal value, recording where it came from."""
        reference = match.group(0)
        value, measurement = resolve_calculate_reference(active_run, reference)
        source_measurements.append(measurement)
        return repr(value)

    substituted_expression = re.sub(r'\[\d+(?::\d+)?\]', replace_reference, expression)
    return substituted_expression, source_measurements


def parse_pack_float_data_value(active_run: TestRun, token: str) -> float:
    """PACK_FLOAT data token as a number: a numeric literal or '[n]' from an earlier step."""
    reference_match = re.fullmatch(r'\[(\d+)\]', token or "")
    if reference_match:
        value, _ = resolve_measurement_reference(active_run, token)
        return float(value)

    try:
        return float(token)
    except ValueError:
        raise Exception(f"Invalid PACK_FLOAT data value: '{token}'. Use numeric literal or [StepNumber]")


def parse_to_byte_data_value(active_run: TestRun, token: str) -> int:
    """TO_BYTE data token as an int: an integer literal (0x.. allowed) or '[n]'."""
    reference_match = re.fullmatch(r'\[(\d+)\]', token or "")
    if reference_match:
        value, _ = resolve_measurement_reference(active_run, token)
        if not float(value).is_integer():
            raise Exception(
                f"TO_BYTE referenced step {reference_match.group(1)} value must be an integer")
        return int(value)

    try:
        return int(token, 0)
    except ValueError:
        raise Exception(f"Invalid TO_BYTE data value: '{token}'. Use integer literal or [StepNumber]")


# ----------------------------------------------------------------------
# Pure calculation helpers
# ----------------------------------------------------------------------

def normalize_calculate_expression(expression: str) -> str:
    """
    Rewrite a CALCULATE expression into Python spelling before it is parsed.

    Converts AND/OR/NOT and the shorthand IF(cond),a,b into IF(cond,a,b); everything
    else is handed to evaluate_calculate_expression() as written.
    """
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
    """Evaluate a CALCULATE expression without using eval()."""
    try:
        parsed = ast.parse(expression, mode='eval')
    except SyntaxError as exc:
        raise Exception(f"CALCULATE syntax error: {exc.msg}")

    # Unsafe syntax is refused by omission: only the node types handled below are
    # evaluated, so a program cannot reach names, attributes or calls we do not allow.
    def eval_node(node):
        """Evaluate one allowed AST node; anything else raises a CALCULATE error."""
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


def resolve_output_measurement_format(step: TestStep, default_name: str):
    """The measurement name/unit a computed step reports, from its ResponseFormat."""
    if step.response_format:
        fmt = step.response_format[0] or {}
        return fmt.get('measurement', default_name) or default_name, fmt.get('unit', '') or ''
    return default_name, ''


def parse_compare_tolerance(pass_criteria):
    """COMPARE tolerance from the step's PassCriteria: 'tol=1.5' or a bare number."""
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
    """COMPARE result: `tolerance` widens each operator's accepted range symmetrically."""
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
    """'little'/'big' from a spelling that may use the le/be/lsb/msb aliases."""
    value = (byte_order_text or "").strip().lower()
    alias_map = {"little": "little", "le": "little", "lsb": "little",
                 "big": "big", "be": "big", "msb": "big"}
    normalized = alias_map.get(value)
    if not normalized:
        raise Exception(
            f"Invalid {field_name}: '{byte_order_text}'. Supported values: little/big "
            "(or aliases le/be/lsb/msb)")
    return normalized


def normalize_byte_order_strict(byte_order_text: str, field_name: str = "byte order") -> str:
    """'little' or 'big' only - the aliases normalize_byte_order() accepts are refused."""
    value = (byte_order_text or "").strip().lower()
    if value in ("little", "big"):
        return value
    raise Exception(f"Invalid {field_name}: '{byte_order_text}'. Supported values: little or big")


def normalize_signed_flag(value: str):
    """(signed, display text) from the TO_BYTE 'signed' field: True or False."""
    text = (value or "").strip().lower()
    if text == "true":
        return True, "True"
    if text == "false":
        return False, "False"
    raise Exception(f"Invalid TO_BYTE signed value: '{value}'. Supported values: True or False")


def normalize_pack_float_format(fmt: str) -> str:
    """PACK_FLOAT format string, restricted to the struct 'f' spellings this station packs."""
    text = (fmt or "").strip()
    supported = {"f", "<f", ">f", "=f", "!f"}
    if text not in supported:
        raise Exception(f"Invalid PACK_FLOAT format: '{fmt}'. Supported values: f, <f, >f, =f, !f")
    return text


def parse_mcp_device_address(device_label: str):
    """Parse an MCP device label like 'MCP:0x08' and return the integer address."""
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
