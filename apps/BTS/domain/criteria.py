"""Pass-criteria parsing and named-limit resolution helpers.

Extracted from TestStep so the criteria grammar lives in one place and can be
unit-tested independently of the step model.
"""

from __future__ import annotations

import re
from typing import Dict, Optional

from domain.limit import Limit


def is_expression(criteria: str) -> bool:
    """Return True when the criteria text is an inline interval expression.

    Anything that looks like a comparator ("<=5"), a numeric range ("3-6") or
    the word form ("3 to 6") is treated as an expression rather than a named
    limit lookup.
    """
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
    """Parse a criteria expression into (lower, upper); a missing side is None."""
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
        else:
            range_match = re.match(r'(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)$', part)
            if not range_match:
                continue
            lo = float(range_match.group(1))
            hi = float(range_match.group(2))
            lower = lo
            upper = hi
    return lower, upper


def normalize_limit_key(name: str) -> str:
    """Lowercase a limit name and drop everything that is not alphanumeric."""
    return re.sub(r'[^a-z0-9]+', '', (name or '').strip().lower())


def resolve_limit_by_name(limits: Dict[str, Limit], criteria_name: str) -> Optional[Limit]:
    """Look up a named limit, matching on the exact key first and then on the normalized key."""
    if criteria_name in limits:
        return limits[criteria_name]

    wanted = normalize_limit_key(criteria_name)
    if not wanted:
        return None

    for key, limit in limits.items():
        if normalize_limit_key(key) == wanted:
            return limit
    return None
