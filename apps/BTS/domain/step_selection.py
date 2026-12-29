"""Printer-style step selection for Selective Run (for example "4-8,11-12")."""

from __future__ import annotations


def parse_step_selection(expression: str) -> set[int]:
    """Return the step numbers named by a printer-style expression.

    The expression is a comma-separated list of single step numbers and closed
    ranges, for example "4-8,11-12" selects 4, 5, 6, 7, 8, 11 and 12. Whitespace
    is ignored. A malformed expression raises ValueError.
    """
    selected: set[int] = set()
    for token in (expression or "").split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            start_text, _, end_text = token.partition("-")
            start = _parse_step_number(token, start_text)
            end = _parse_step_number(token, end_text)
            if start > end:
                raise ValueError(f"Invalid step range '{token}': {start} is greater than {end}")
            selected.update(range(start, end + 1))
        else:
            selected.add(_parse_step_number(token, token))

    if not selected:
        raise ValueError("No steps selected")
    return selected


def select_steps(steps, expression: str) -> list:
    """Return the steps selected by a printer-style expression, in their given order."""
    wanted = parse_step_selection(expression)
    return [step for step in steps if step.step_number in wanted]


def _parse_step_number(token: str, text: str) -> int:
    """Parse one positive step number from a selection token, raising ValueError if invalid."""
    text = text.strip()
    if not text.isdigit():
        raise ValueError(f"Invalid step selection '{token}': '{text}' is not a step number")
    value = int(text)
    if value < 1:
        raise ValueError(f"Invalid step selection '{token}': step numbers start at 1")
    return value
