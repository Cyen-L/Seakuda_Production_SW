"""Tests for the serial-number rules.

Pure logic - the rules take their lengths as arguments - so they run with a bare
`python test_serial.py`.
"""
from serials import (SerialRules, SerialProblem,
                     KIND_PART, KIND_BATTERY, KIND_PRODUCT)

# The lengths the station is configured with: a component (part or battery) is
# shorter than an assembled product.
RULES = SerialRules(6, {KIND_PART: 16, KIND_BATTERY: 16, KIND_PRODUCT: 23})

KNOWN = {KIND_PART: {'410025'}, KIND_BATTERY: {'170000'}, KIND_PRODUCT: {'905051'}}

PART = '410025' + '1' * 10          # 16 digits, model 410025
BATTERY = '170000' + '2' * 10       # 16 digits, model 170000
PRODUCT = '905051' + '3' * 17       # 23 digits, model 905051


def _refused(code, kinds=None):
    """The reason `code` is refused; fails when it is accepted."""
    try:
        RULES.classify(code, KNOWN, kinds)
    except SerialProblem as problem:
        return str(problem)
    raise AssertionError(f'{code} was accepted')


def test_a_16_digit_part_serial_is_a_part():
    assert RULES.classify(PART, KNOWN) == (KIND_PART, '410025')


def test_a_16_digit_battery_serial_is_a_battery():
    assert RULES.classify(BATTERY, KNOWN) == (KIND_BATTERY, '170000')


def test_a_23_digit_product_serial_is_a_product():
    assert RULES.classify(PRODUCT, KNOWN) == (KIND_PRODUCT, '905051')


def test_the_model_is_the_first_configured_digits():
    assert RULES.model_of(PRODUCT) == '905051'
    assert SerialRules(4, {KIND_PRODUCT: 23}).model_of(PRODUCT) == '9050'


def test_a_product_serial_of_the_wrong_length_is_refused():
    reason = _refused('905051' + '1' * 10)          # a product, but 16 digits
    assert 'is a product' in reason and '23 digits' in reason


def test_a_part_serial_of_the_wrong_length_is_refused():
    reason = _refused('410025' + '1' * 17)          # a part, but 23 digits
    assert 'is a part' in reason and '16 digits' in reason


def test_a_model_in_no_catalogue_is_refused():
    reason = _refused('999999' + '1' * 10)
    assert '999999' in reason and 'part or battery' in reason


def test_a_code_that_is_not_digits_is_refused():
    reason = _refused('4100252610000A')
    assert 'digits only' in reason


def test_a_part_is_refused_where_a_product_is_expected():
    reason = _refused(PART, kinds=(KIND_PRODUCT,))
    assert 'a product serial has 23 digits' in reason


if __name__ == '__main__':
    test_a_16_digit_part_serial_is_a_part()
    test_a_16_digit_battery_serial_is_a_battery()
    test_a_23_digit_product_serial_is_a_product()
    test_the_model_is_the_first_configured_digits()
    test_a_product_serial_of_the_wrong_length_is_refused()
    test_a_part_serial_of_the_wrong_length_is_refused()
    test_a_model_in_no_catalogue_is_refused()
    test_a_code_that_is_not_digits_is_refused()
    test_a_part_is_refused_where_a_product_is_expected()
    print('ALL TESTS PASSED')
