"""Tracks one assembly: the expected BOM and the codes scanned so far.

Pure logic - no Qt and no database - so it can be tested on its own. The caller
resolves each scanned code to (kind, model) with ``serials.classify`` and feeds
it here; this decides whether it belongs to the work order's product and whether
the unit is complete.
"""
from serials import KIND_BATTERY, KIND_PART, KIND_PRODUCT


class ScanProblem(Exception):
    """A scanned code that cannot be accepted, carrying the reason to show."""


class AssemblySession:
    """The expected component lines of one unit and what has been scanned."""

    def __init__(self, product_id, parts, subassemblies, battery_model=None):
        """parts / subassemblies: {model_id: quantity} from the product's BOM.

        battery_model is the battery model the product uses (product.battery_model_id,
        None when it holds none). The battery is not a BOM line, but it is one more
        line to scan: exactly one battery of that model belongs to the unit.
        """
        self.product_id = product_id
        self.expected = {}
        for model, qty in (parts or {}).items():
            self.expected[(KIND_PART, model)] = int(qty)
        for model, qty in (subassemblies or {}).items():
            self.expected[(KIND_PRODUCT, model)] = int(qty)
        if battery_model:
            self.expected[(KIND_BATTERY, battery_model)] = 1
        self._codes = {}    # (kind, model) -> [codes]
        self._refs = {}     # (kind, model) -> [ref]  (child unit id for sub-assemblies)

    def accept(self, kind, model, code, ref=None):
        """Record one code against its BOM line, or raise ScanProblem."""
        key = (kind, model)
        if key not in self.expected:
            raise ScanProblem(f'{code} is not part of product {self.product_id}')
        codes = self._codes.setdefault(key, [])
        if code in codes:
            raise ScanProblem(f'{code} was scanned already')
        if len(codes) >= self.expected[key]:
            raise ScanProblem(f'model {model} needs {self.expected[key]} '
                              f'and {code} is one too many')
        codes.append(code)
        self._refs.setdefault(key, []).append(ref if ref is not None else code)

    def complete(self):
        """True when every expected line has all its units."""
        return all(len(self._codes.get(key, [])) >= qty
                   for key, qty in self.expected.items())

    def components(self):
        """The scanned components as (kind, model, ref) triples, for the database write."""
        rows = []
        for key in self.expected:
            for ref in self._refs.get(key, []):
                rows.append((key[0], key[1], ref))
        return rows

    def summary(self):
        """(kind, model, scanned, expected) per line, for the operator display."""
        return [(kind, model, len(self._codes.get((kind, model), [])), qty)
                for (kind, model), qty in sorted(self.expected.items())]
