"""Serial-number rules: what a code scanned at the BC station has to look like.

An instance serial is digits only, and its length says what was scanned: a
component serial (a raw part, or a battery) is shorter than an assembled
product's. The leading digits name the model, and that model has to exist in the
matching catalogue - part, battery_model or product - before anything else looks
at the code. The lengths come from config.ini (see config.load_serial_rules).
"""
from config import load_serial_rules

KIND_PART = 'part'          # a raw component, tracked by part_unit
KIND_BATTERY = 'battery'    # a battery, whose model id names a battery_model row
KIND_PRODUCT = 'product'    # an assembled unit, whose model id names a product row

# The catalogue table each kind of model id comes from.
CATALOGUES = {
    KIND_PART: 'part',
    KIND_BATTERY: 'battery_model',
    KIND_PRODUCT: 'product',
}

# Every kind the station can scan, in the order a code is offered to them.
KINDS = (KIND_PART, KIND_BATTERY, KIND_PRODUCT)


class SerialProblem(Exception):
    """A code that is not a well-formed serial, carrying the reason to show."""


class SerialRules:
    """The configured serial lengths, and the checks that follow from them."""

    def __init__(self, prefix_length, lengths):
        """lengths: {kind: digits} for each kind in KINDS."""
        self.prefix_length = int(prefix_length)
        self.lengths = {kind: int(value) for kind, value in lengths.items()}

    @classmethod
    def from_config(cls):
        raw = load_serial_rules()
        return cls(raw['model_prefix_length'],
                   {kind: raw[f'{kind}_length'] for kind in KINDS})

    def model_of(self, code):
        """The model id a serial starts with."""
        return (code or '')[:self.prefix_length]

    def classify(self, code, known, kinds=None):
        """(kind, model) for a scanned code, or raise SerialProblem.

        ``known`` maps each kind to the set of its catalogue ids. The length
        narrows the code to the kinds that could carry it, and the leading digits
        then say which one it is, so a code that names nothing is refused here
        rather than being read as some other kind of serial. ``kinds`` restricts
        the answer, e.g. the assembled unit's serial has to be a product.
        """
        code = (code or '').strip()
        if not code.isdigit():
            raise SerialProblem(f'{code}: a serial is digits only')

        allowed = tuple(kinds) if kinds else KINDS
        expected = [kind for kind in allowed if self.lengths[kind] == len(code)]
        if not expected:
            raise SerialProblem(
                f'{code}: a {self._names(allowed)} serial has '
                f'{self._lengths(allowed)} digits, this one has {len(code)}')

        model = self.model_of(code)
        for kind in expected:
            if model in known.get(kind, ()):
                return kind, model
        for kind in allowed:
            if kind not in expected and model in known.get(kind, ()):
                raise SerialProblem(
                    f'{code}: {model} is a {kind}, whose serial has '
                    f'{self.lengths[kind]} digits')
        raise SerialProblem(f'{code}: model {model} is not a known {self._names(expected)}')

    @staticmethod
    def _names(kinds):
        return ' or '.join(kinds)

    def _lengths(self, kinds):
        return ' or '.join(sorted({str(self.lengths[kind]) for kind in kinds}))


_rules = None


def rules():
    """The rules from config.ini, read once: the file does not change while running."""
    global _rules
    if _rules is None:
        _rules = SerialRules.from_config()
    return _rules


def classify(code, known, kinds=None):
    """(kind, model) for a scanned code, or raise SerialProblem."""
    return rules().classify(code, known, kinds)
