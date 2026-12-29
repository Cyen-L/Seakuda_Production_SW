# domain/limit.py
'''Limit target object and review logic'''

from dataclasses import dataclass

@dataclass
class Limit:
    """A named limit entry with optional lower and upper bounds."""
    name: str
    min: float | None
    max: float | None

    def evaluate(self, value: float) -> bool:
        """Return True when value falls inside [min, max]; a missing bound is unbounded."""
        if self.min is not None and value < self.min: return False
        if self.max is not None and value > self.max: return False
        return True