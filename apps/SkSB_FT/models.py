"""Domain models for a test run: the step, its result, the run and the limits.

Ported from BTS (apps/BTS/domain) so the FT station evaluates limits and pass
criteria exactly the way the tester's step tables were written for.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional


# ----------------------------------------------------------------------
# Limits and pass criteria
# ----------------------------------------------------------------------

@dataclass
class Limit:
    """One named limit from limits.csv: an inclusive Min/Max window (either may be open)."""

    name: str
    min: Optional[float]
    max: Optional[float]

    def evaluate(self, value: float) -> bool:
        """True when `value` lies inside the bounds that are set."""
        if self.min is not None and value < self.min:
            return False
        if self.max is not None and value > self.max:
            return False
        return True


def is_expression(criteria: str) -> bool:
    """True when a PassCriteria token is an inline comparison/range, not a limit name."""
    text = (criteria or "").strip()
    if not text:
        return False

    # Comparators such as >=3, < 10, =>3, =<6, and unicode <=/>= variants.
    if re.search(r'(?:>=|<=|=>|=<|>|<|=|≥|≤)\s*-?\d', text):
        return True
    # Numeric range such as 3-6.
    if re.search(r'-?\d+(?:\.\d+)?\s*-\s*-?\d+(?:\.\d+)?', text):
        return True
    # Word form such as "3 to 6".
    if re.search(r'-?\d+(?:\.\d+)?\s+to\s+-?\d+(?:\.\d+)?', text, flags=re.IGNORECASE):
        return True
    return False


def parse_interval(expression: str):
    """(lower, upper) bounds from an inline criteria expression, either side optional."""
    lower, upper = None, None
    # Supports expressions such as ">10&<20", "=>3,=<6", "10-20", and "3 to 6".
    normalized = (expression or "").strip()
    normalized = normalized.replace("=>", ">=").replace("=<", "<=")
    normalized = normalized.replace("≥", ">=").replace("≤", "<=")
    normalized = re.sub(r'\bto\b', '-', normalized, flags=re.IGNORECASE)
    parts = re.split(r'[&,;]', normalized)
    for part in parts:
        part = part.strip()
        m = re.match(r'([><]=?)(-?\d+(?:\.\d+)?)', part)
        if m:
            op, num_str = m.groups()
            num = float(num_str)
            if op == '>=':
                lower = max(lower, num) if lower is not None else num
            elif op == '<=':
                upper = min(upper, num) if upper is not None else num
            elif op == '>':
                if lower is None or num > lower:
                    lower = num
            elif op == '<':
                if upper is None or num < upper:
                    upper = num
            continue
        range_match = re.match(r'(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)$', part)
        if not range_match:
            continue
        lower = float(range_match.group(1))
        upper = float(range_match.group(2))
    return lower, upper


def normalize_limit_key(name: str) -> str:
    """Lower-case and drop everything but letters and digits, so 'VBUS_Min' == 'vbusmin'."""
    return re.sub(r'[^a-z0-9]+', '', (name or '').strip().lower())


def resolve_limit_by_name(limits: Dict[str, Limit], criteria_name: str) -> Optional[Limit]:
    """The Limit a criteria token names: exact key first, then normalized spelling."""
    if criteria_name in limits:
        return limits[criteria_name]

    wanted = normalize_limit_key(criteria_name)
    if not wanted:
        return None

    for key, limit in limits.items():
        if normalize_limit_key(key) == wanted:
            return limit
    return None


# ----------------------------------------------------------------------
# Test step
# ----------------------------------------------------------------------

@dataclass
class TestStep:
    """One row of the step table: what to do on which device and how to judge it."""

    step_number: int
    enabled: bool
    device: str
    action: str          # READ, QUERY, WRITE, WAIT, SLEEP, MCP_READ, ...
    command: str
    response_format: List[Dict[str, str]]
    required_pass_steps: List[int]
    on_fail: str
    pass_criteria: List[str]
    delay_sec: float
    on_display: bool
    test_item: str
    test_description: str

    def evaluate(self, response: str, limits: Dict[str, Limit], criteria=None) -> dict:
        """Evaluate response and always attempt to extract measurement values.

        `criteria` overrides the step's own PassCriteria for this one call; the
        runner uses it to put the run's fields into the criteria first.
        """
        criteria = list(self.pass_criteria) if criteria is None else list(criteria)
        if self.response_format and any(not isinstance(fmt, dict) for fmt in self.response_format):
            return {
                'result': 'FAIL',
                'info': 'Invalid response format definition',
                'measurements': []
            }

        # 1) Parse response and extract numeric values when possible.
        raw_parts = [p.strip() for p in response.split(',') if p.strip()]
        numeric_values = []
        parse_success = True
        for part in raw_parts:
            try:
                numeric_values.append(float(part))
            except ValueError:
                numeric_values.append(part)   # Mark non-numeric token.
                parse_success = False

        # 2) Resolve measurement item names from response_format, or generate
        # default names when the format is empty.
        if self.response_format:
            item_defs = [
                {
                    'measurement': fmt.get('measurement', f'Value{i+1}'),
                    'unit': fmt.get('unit', '')
                }
                for i, fmt in enumerate(self.response_format)
            ]
        else:
            item_defs = [
                {'measurement': f'Value{i+1}', 'unit': ''}
                for i in range(len(raw_parts))
            ]

        item_names = [item_def['measurement'] for item_def in item_defs]
        item_units = [item_def['unit'] for item_def in item_defs]

        # Pad names when response has more values than defined labels.
        while len(item_names) < len(raw_parts):
            item_names.append(f'Value{len(item_names)+1}')
            item_units.append('')

        # Build measurement list and keep placeholders for non-numeric values.
        measurements = []
        for i, (name, val) in enumerate(zip(item_names, numeric_values)):
            measurements.append({
                'item': name,
                'unit': item_units[i] if i < len(item_units) else '',
                'value': val,          # Can be non-numeric when parsing fails.
                'lower_limit': None,
                'higher_limit': None
            })

        # 3) Apply decision logic.
        # 3.1 If pass_criteria is empty, return N/A while preserving measurements.
        if not criteria or all(not c.strip() for c in criteria):
            return {
                'result': 'N/A',
                'info': 'No pass criteria',
                'measurements': measurements
            }

        # 3.2 String comparison mode when every criterion starts with '=='
        # (the field must equal the text) or '*=' (the field must contain it).
        string_operators = ('==', '*=')
        is_string_compare = all(c.strip().startswith(string_operators) for c in criteria)
        if is_string_compare:
            if len(raw_parts) != len(criteria):
                return {
                    'result': 'FAIL',
                    'info': f"Response has {len(raw_parts)} fields, but pass_criteria has {len(criteria)}",
                    'measurements': measurements
                }
            all_pass = True
            info_parts = []
            for i, (part, crit) in enumerate(zip(raw_parts, criteria)):
                crit = crit.strip()
                operator, expected = crit[:2], crit[2:].strip()
                passed = (part == expected) if operator == '==' else (expected in part)
                if not passed:
                    all_pass = False
                relation = '==' if operator == '==' else 'contains'
                info_parts.append(f"{item_names[i]}: '{part}' {relation} '{expected}' {'OK' if passed else 'FAIL'}")
            return {
                'result': 'PASS' if all_pass else 'FAIL',
                'info': '; '.join(info_parts),
                'measurements': measurements
            }

        # 3.3 Numeric limit comparison mode.
        if not parse_success:
            return {
                'result': 'FAIL',
                'info': f"Non-numeric response: {response}",
                'measurements': measurements
            }

        if len(numeric_values) != len(criteria):
            return {
                'result': 'FAIL',
                'info': f"Response has {len(numeric_values)} values, but pass_criteria has {len(criteria)}",
                'measurements': measurements
            }

        all_pass = True
        info_parts = []
        for i, (val, crit) in enumerate(zip(numeric_values, criteria)):
            crit = crit.strip()
            # Criteria can be either a named limit or an interval expression.
            if is_expression(crit):
                lower, upper = parse_interval(crit)
            else:
                lim = resolve_limit_by_name(limits, crit)
                if lim is None:
                    return {
                        'result': 'FAIL',
                        'info': f"Unknown limit name '{crit}'",
                        'measurements': measurements
                    }
                lower, upper = lim.min, lim.max

            passed = True
            if lower is not None and val < lower:
                passed = False
            if upper is not None and val > upper:
                passed = False
            if not passed:
                all_pass = False

            measurements[i]['lower_limit'] = lower
            measurements[i]['higher_limit'] = upper

            info_parts.append(f"{item_names[i]}={val} (limit {lower}-{upper}) {'OK' if passed else 'FAIL'}")

        return {
            'result': 'PASS' if all_pass else 'FAIL',
            'info': '; '.join(info_parts),
            'measurements': measurements
        }


# ----------------------------------------------------------------------
# Step result and test run
# ----------------------------------------------------------------------

@dataclass
class StepResult:
    """Result of a single executed test step."""
    step_number: int
    device: str
    action: str
    command: str
    timestamp: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    response: Optional[str] = None            # Raw response payload.
    result: str = "N/A"                       # PASS / FAIL / SKIP / N/A
    info: str = ""                            # Detailed explanation or error message.

    measurement_items: List[str] = field(default_factory=list)
    measurement_values: List[float] = field(default_factory=list)
    measurement_units: List[str] = field(default_factory=list)
    lower_limits: List[float] = field(default_factory=list)
    upper_limits: List[float] = field(default_factory=list)

    test_item: str = ""
    test_description: str = ""

    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class TestRun:
    """One execution of a program: the steps plus the result each step produced."""

    run_id: str
    metadata: dict       # ProductSerial, EmployeeID, ...
    start_time: datetime
    steps: List[TestStep]
    results: List[StepResult] = field(default_factory=list)
    overall_result: bool = True

    @staticmethod
    def generate_run_id(now: Optional[datetime] = None) -> str:
        """A unique run id: 'Test-YYYYMMDD-HHMMSS-ffffff' from the current (or given) time."""
        timestamp = now or datetime.now()
        return f"Test-{timestamp.strftime('%Y%m%d-%H%M%S-%f')}"
