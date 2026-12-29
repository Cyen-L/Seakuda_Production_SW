"""Tests for the serial-number rules.

Pure logic - the rules take their lengths as arguments - so they run with a bare
`python test_serial.py`.
"""
from serials import (SerialRules, SerialProblem, from_settings, line_rules,
                     KIND_PART, KIND_BATTERY, KIND_PRODUCT)

# The lengths the line uses: a part, a battery and an assembled product all read differently.
RULES = SerialRules(6, {KIND_PART: 16, KIND_BATTERY: 14, KIND_PRODUCT: 20})

KNOWN = {KIND_PART: {'410025'}, KIND_BATTERY: {'170000'}, KIND_PRODUCT: {'905051'}}

PART = '410025' + '1' * 10          # 16 digits, model 410025
BATTERY = '170000' + '2' * 8        # 14 digits, model 170000
PRODUCT = '905051' + '3' * 14       # 20 digits, model 905051


def _refused(code, kinds=None):
    """The reason `code` is refused; fails when it is accepted."""
    try:
        RULES.classify(code, KNOWN, kinds)
    except SerialProblem as problem:
        return str(problem)
    raise AssertionError(f'{code} was accepted')


def test_a_16_digit_part_serial_is_a_part():
    """The 16-digit length identifies a raw part, and the prefix its model."""
    assert RULES.classify(PART, KNOWN) == (KIND_PART, '410025')


def test_a_14_digit_battery_serial_is_a_battery():
    """The 14-digit length identifies a battery, and the prefix its model."""
    assert RULES.classify(BATTERY, KNOWN) == (KIND_BATTERY, '170000')


def test_a_20_digit_product_serial_is_a_product():
    """The 20-digit length identifies an assembled product."""
    assert RULES.classify(PRODUCT, KNOWN) == (KIND_PRODUCT, '905051')


def test_the_model_is_the_first_configured_digits():
    """model_of() slices the configured prefix length off the serial."""
    assert RULES.model_of(PRODUCT) == '905051'
    assert SerialRules(4, {KIND_PRODUCT: 20}).model_of(PRODUCT) == '9050'


def test_a_product_serial_of_the_wrong_length_is_refused():
    """A code whose prefix is a known product must also have the product's length."""
    reason = _refused('905051' + '1' * 10)          # a product, but 16 digits
    assert 'is a product' in reason and '20 digits' in reason


def test_a_part_serial_of_the_wrong_length_is_refused():
    """A code whose prefix is a known part must also have the part's length."""
    reason = _refused('410025' + '1' * 14)          # a part, but 20 digits
    assert 'is a part' in reason and '16 digits' in reason


def test_a_model_in_no_catalogue_is_refused():
    """A correctly shaped serial whose prefix names no known model is still refused."""
    reason = _refused('999999' + '1' * 8)           # 14 digits: a battery, but not a known one
    assert '999999' in reason and 'not a known battery' in reason


def test_a_code_that_is_not_digits_is_refused():
    """Serials are digits only."""
    reason = _refused('4100252610000A')
    assert 'digits only' in reason


def test_a_part_is_refused_where_a_product_is_expected():
    """Restricting the kinds a caller asks for excludes every other kind."""
    reason = _refused(PART, kinds=(KIND_PRODUCT,))
    assert 'a product serial has 20 digits' in reason


def test_a_length_of_zero_uses_the_default():
    """0 means "do not pin this kind" - the line's own shape stands in for it."""
    unset = SerialRules(0, {KIND_PART: 0, KIND_BATTERY: 0, KIND_PRODUCT: 0})
    assert unset.lengths == {KIND_PART: 16, KIND_BATTERY: 14, KIND_PRODUCT: 20}
    assert unset.prefix_length == 6
    assert unset.classify(PRODUCT, KNOWN) == (KIND_PRODUCT, '905051')
    assert unset.model_of(PRODUCT) == '905051'


def test_a_station_pins_only_the_lengths_it_sets():
    """Anything the station leaves at 0 - or leaves out - comes from the shared rule."""
    prefix, lengths = from_settings(
        {'part_length': '18', 'battery_length': '0', 'product_length': ''},
        6, {KIND_PART: 16, KIND_BATTERY: 14, KIND_PRODUCT: 20})
    assert prefix == 6
    assert lengths == {KIND_PART: 18, KIND_BATTERY: 14, KIND_PRODUCT: 20}

    prefix, lengths = from_settings({'model_prefix_length': '4'}, 6, {KIND_PART: 16})
    assert prefix == 4 and lengths == {KIND_PART: 16}

    # No section at all: the shared rule is left exactly as it was.
    assert from_settings({}, 6, {KIND_PART: 16}) == (6, {KIND_PART: 16})


def test_the_station_builds_its_rules_through_line_rules():
    """What the Run tab calls with config.serial_settings(): the station's [serial] over the line.

    This station re-exports the shared module, so the name has to be there too - it was
    missing once and only showed up as an AttributeError when the catalogues loaded.
    """
    assert line_rules({}) == (6, {KIND_PART: 16, KIND_BATTERY: 14, KIND_PRODUCT: 20})
    assert line_rules({'battery_length': '15'}) == (
        6, {KIND_PART: 16, KIND_BATTERY: 15, KIND_PRODUCT: 20})


if __name__ == '__main__':
    test_a_16_digit_part_serial_is_a_part()
    test_a_14_digit_battery_serial_is_a_battery()
    test_a_20_digit_product_serial_is_a_product()
    test_the_model_is_the_first_configured_digits()
    test_a_product_serial_of_the_wrong_length_is_refused()
    test_a_part_serial_of_the_wrong_length_is_refused()
    test_a_model_in_no_catalogue_is_refused()
    test_a_code_that_is_not_digits_is_refused()
    test_a_part_is_refused_where_a_product_is_expected()
    test_a_length_of_zero_uses_the_default()
    test_a_station_pins_only_the_lengths_it_sets()
    print('ALL TESTS PASSED')
