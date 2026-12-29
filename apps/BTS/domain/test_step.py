# ./domain/test_step.py
'''Define the structure of test step and the possible actions to be performed in each step.'''

# Import libraries
from dataclasses import dataclass
from typing import List, Dict

from domain.criteria import is_expression, parse_interval, resolve_limit_by_name
from domain.limit import Limit

@dataclass
class TestStep:
    """Single configurable step of a test plan (action, command, criteria and flow control)."""
    step_number: int
    enabled: bool
    device: str
    action: str          # READ, QUERY, WRITE, WAIT(query,timeoutSec; uses PassCriteria), SLEEP, MCP_READ, ...
    command: str
    response_format: List[Dict[str, str]]
    required_pass_steps: List[int]
    on_fail: str
    pass_criteria: List[str] 
    delay_sec: float
    on_display: bool
    test_item: str
    test_description: str
    
    def evaluate(self, response: str, limits: Dict[str, Limit]) -> dict:
        """Evaluate response and always attempt to extract measurement values."""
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

            # 2) Resolve measurement item names from response_format.
            # If response_format is empty, generate default names.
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
        if not self.pass_criteria or all(not c.strip() for c in self.pass_criteria):
            return {
                'result': 'N/A',
                'info': 'No pass criteria',
                'measurements': measurements
            }

        # 3.2 String comparison mode when all criteria use '=='.
        is_string_compare = all(c.strip().startswith('==') for c in self.pass_criteria)
        if is_string_compare:
            # String mode requires identical field count.
            if len(raw_parts) != len(self.pass_criteria):
                return {
                    'result': 'FAIL',
                    'info': f"Response has {len(raw_parts)} fields, but pass_criteria has {len(self.pass_criteria)}",
                    'measurements': measurements
                }
            all_pass = True
            info_parts = []
            for i, (part, crit) in enumerate(zip(raw_parts, self.pass_criteria)):
                expected = crit[2:].strip()
                passed = (part == expected)
                if not passed:
                    all_pass = False
                info_parts.append(f"{item_names[i]}: '{part}' == '{expected}' {'OK' if passed else 'FAIL'}")
            return {
                'result': 'PASS' if all_pass else 'FAIL',
                'info': '; '.join(info_parts),
                'measurements': measurements
            }

        # 3.3 Numeric limit comparison mode.
        # Ensure all response values are numeric.
        if not parse_success:
            # Numeric criteria with non-numeric response should fail.
            return {
                'result': 'FAIL',
                'info': f"Non-numeric response: {response}",
                'measurements': measurements
            }

        # Validate value/criteria count match.
        if len(numeric_values) != len(self.pass_criteria):
            return {
                'result': 'FAIL',
                'info': f"Response has {len(numeric_values)} values, but pass_criteria has {len(self.pass_criteria)}",
                'measurements': measurements
            }

        # Compare each value against its criterion.
        all_pass = True
        info_parts = []
        for i, (val, crit) in enumerate(zip(numeric_values, self.pass_criteria)):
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

            # Attach resolved limits to measurement payload.
            measurements[i]['lower_limit'] = lower
            measurements[i]['higher_limit'] = upper

            info_parts.append(f"{item_names[i]}={val} (limit {lower}-{upper}) {'OK' if passed else 'FAIL'}")

        return {
            'result': 'PASS' if all_pass else 'FAIL',
            'info': '; '.join(info_parts),
            'measurements': measurements
        }