"""Serial-number rules: what a code scanned at a station has to look like.

An instance serial is digits only, and its length says what was scanned: a
component serial (a raw part, or a battery) is shorter than an assembled
product's. The leading digits name the model, and that model has to exist in the
model catalogue before anything else looks at the code; the kind of that catalogue
row (model.kind) says which of the three it is.

The lengths are the constants below. They used to be a serial_rule table, which the
stations cached so they could check a code with the network down - one shared module
gives the same guarantee (no station can answer differently) without the cache, so
this file is now the single home of the shape. Changing a length is a code change,
hence a new build, hence a new revision; the 16 -> 14 battery change and the
23 -> 20 product change were both releases.

Pure logic, so it can be tested on its own.

A length of 0 means "do not pin this kind" and resolves to the default below. A
station's own config.ini [serial] section may pin a length it must have and inherit
the rest; resolving that here is why every station answers the same way: they all
build their rules through line_rules().

Shared by BC (every scan), BS (a scanned battery) and HP (a scanned product): all
three are asking the same question, so they ask it with the same code.
"""

KIND_PART = 'part'          # a raw component; its item is made when a unit is saved
KIND_BATTERY = 'battery'    # a battery, built and registered by an earlier station
KIND_PRODUCT = 'product'    # an assembled unit, registered by an earlier step too

# Every kind the station can scan, in the order a code is offered to them.
KINDS = (KIND_PART, KIND_BATTERY, KIND_PRODUCT)

# What a length of 0 resolves to: the line's own shape. Here rather than in each reader,
# so a station that says 0 and a station that copies the number cannot disagree.
DEFAULT_PREFIX_LENGTH = 6
DEFAULT_LENGTHS = {
    KIND_PART: 16,
    KIND_BATTERY: 14,
    KIND_PRODUCT: 20,
}


def _digits(value):
    """The number a settings field holds; 0 when it is blank or not a number at all."""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


def _resolve_length(kind, configured):
    """A configured serial length, or the kind's default when it is unset."""
    return _digits(configured) or DEFAULT_LENGTHS.get(kind, 0)


# The name each setting goes by in a station's config.ini, under [serial].
CONFIG_KEYS = {
    'prefix_length': 'model_prefix_length',
    KIND_PART: 'part_length',
    KIND_BATTERY: 'battery_length',
    KIND_PRODUCT: 'product_length',
}


def from_settings(settings, prefix_length, lengths):
    """(prefix_length, lengths) with a station's own settings laid over the shared rule.

    settings is a station's config.ini [serial] section. A key it does not carry - or a
    value of 0 - leaves the shared rule alone; that is the whole point of the 0: a station
    pins the lengths it must and inherits the rest, and pinning one to the number it
    already had changes nothing.
    """
    def pinned(name):
        """The station's own value for one setting key, or 0 when it does not set it."""
        return _digits(settings.get(name, 0)) if settings else 0

    merged = dict(lengths)
    for kind in KINDS:
        value = pinned(CONFIG_KEYS[kind])
        if value:
            merged[kind] = value
    return pinned(CONFIG_KEYS['prefix_length']) or prefix_length, merged


def line_rules(settings=None):
    """(prefix_length, {kind: length}) for the line, with this station's pins applied.

    The one entry point every station should call: the shape comes from this module,
    and a station that needs a different length says so in its own [serial] section
    rather than growing a second copy of the rule.
    """
    return from_settings(settings, DEFAULT_PREFIX_LENGTH, DEFAULT_LENGTHS)


class SerialProblem(Exception):
    """A code that is not a well-formed serial, carrying the reason to show."""


class SerialRules:
    """The configured serial lengths, and the checks that follow from them."""

    def __init__(self, prefix_length, lengths):
        """lengths: {kind: digits} for each kind in KINDS; 0 means "use the default"."""
        self.prefix_length = _digits(prefix_length) or DEFAULT_PREFIX_LENGTH
        self.lengths = {kind: _resolve_length(kind, value)
                        for kind, value in lengths.items()}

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
        """The kinds as a readable phrase for an error: 'battery or product'."""
        return ' or '.join(kinds)

    def _lengths(self, kinds):
        """The distinct expected lengths for these kinds, as a readable phrase."""
        return ' or '.join(sorted({str(self.lengths[kind]) for kind in kinds}))
