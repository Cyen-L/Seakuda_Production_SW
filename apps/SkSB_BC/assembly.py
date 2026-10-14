"""Tracks one assembly: the expected BOM and the codes scanned so far.

Pure logic - no Qt and no database - so it can be tested on its own. The caller
resolves each scanned code to (kind, model) with ``serials.classify`` and feeds it
here; this decides whether it belongs to the work order's product and whether the
unit is complete.

A line is keyed by (kind, model), which is how the BOM describes a product:
bom_line rows joined to model.kind, the battery included - it is an ordinary line
now, not the special case it used to be.
"""


class ScanProblem(Exception):
    """A scanned code that cannot be accepted, carrying the reason to show."""


class AssemblySession:
    """The expected component lines of one unit and what has been scanned."""

    def __init__(self, product_id, lines):
        """lines: {(kind, model_id): quantity} from the product's BOM."""
        self.product_id = product_id
        self.expected = {(kind, model): int(qty)
                         for (kind, model), qty in (lines or {}).items()}
        self._codes = {}    # (kind, model) -> [codes]
        self._refs = {}     # (kind, model) -> [ref]  (item id for a component that has one)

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
        """(kind, model, [codes], expected) per line, for the operator display.

        The codes travel with the line so the station can show which physical part went on
        it; the count the display needs is ``len(codes)``.
        """
        return [(kind, model, list(self._codes.get((kind, model), [])), qty)
                for (kind, model), qty in sorted(self.expected.items())]

    def slots(self):
        """Every instance the unit needs, one entry each: (kind, model, position, code).

        A line needing three is three entries, because each one takes its own serial; a
        position that has not been scanned yet carries an empty code. Lines come in the
        same order as summary(), so the two agree on which entry is which. This is the list
        the one-box-per-component screen builds its boxes from, and the classic screen
        builds its table rows from.
        """
        return [(kind, model, position,
                 codes[position] if position < len(codes) else '')
                for kind, model, codes, expected in self.summary()
                for position in range(expected)]
