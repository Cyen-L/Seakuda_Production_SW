"""Tests for AssemblySession's BOM matching and completeness.

Pure logic - no Qt and no database - so they run with a bare `python test_assembly.py`.
"""
from assembly import (AssemblySession, ScanProblem,
                      KIND_BATTERY, KIND_PART, KIND_PRODUCT)


def _session():
    # product 901050 = one raw part (410025) + one sub-assembly (905051)
    return AssemblySession('901050', {'410025': 1}, {'905051': 1})


def test_a_component_in_the_bom_is_accepted():
    s = _session()
    s.accept(KIND_PART, '410025', '41002526100001')
    assert s.summary() == [(KIND_PART, '410025', 1, 1), (KIND_PRODUCT, '905051', 0, 1)]


def test_a_component_outside_the_bom_is_refused():
    s = _session()
    try:
        s.accept(KIND_PART, '999999', '99999926100001')
    except ScanProblem:
        pass
    else:
        raise AssertionError('a model outside the BOM was accepted')


def test_the_same_code_twice_is_refused():
    s = _session()
    s.accept(KIND_PART, '410025', '41002526100001')
    try:
        s.accept(KIND_PART, '410025', '41002526100001')
    except ScanProblem:
        pass
    else:
        raise AssertionError('a repeated code was accepted')


def test_more_than_the_quantity_is_refused():
    s = AssemblySession('901050', {'410025': 1}, {})
    s.accept(KIND_PART, '410025', '41002526100001')
    try:
        s.accept(KIND_PART, '410025', '41002526100002')
    except ScanProblem:
        pass
    else:
        raise AssertionError('a component past the BOM quantity was accepted')


def test_complete_only_when_every_line_is_satisfied():
    s = _session()
    assert not s.complete()
    s.accept(KIND_PART, '410025', '41002526100001')
    assert not s.complete()
    s.accept(KIND_PRODUCT, '905051', '90505126100001')
    assert s.complete()


def test_components_returns_the_refs_for_the_write():
    s = _session()
    s.accept(KIND_PART, '410025', '41002526100001')
    s.accept(KIND_PRODUCT, '905051', '90505126100001', ref=7)
    assert s.components() == [(KIND_PART, '410025', '41002526100001'),
                              (KIND_PRODUCT, '905051', 7)]


def test_a_product_that_uses_a_battery_expects_that_one_battery():
    # product 905051 uses a battery model, so one battery of that model is a line
    # of its own, even though it is not in the BOM.
    s = AssemblySession('905051', {'410067': 1}, {}, battery_model='170000')
    assert s.summary() == [(KIND_BATTERY, '170000', 0, 1), (KIND_PART, '410067', 0, 1)]


def test_a_battery_of_another_model_is_refused():
    s = AssemblySession('905051', {}, {}, battery_model='170000')
    try:
        s.accept(KIND_BATTERY, '170004', '17000426100001')
    except ScanProblem:
        pass
    else:
        raise AssertionError('a battery the product does not use was accepted')


def test_a_product_that_uses_a_battery_is_complete_only_with_it():
    s = AssemblySession('905051', {'410067': 1}, {}, battery_model='170000')
    s.accept(KIND_PART, '410067', '41006726100001')
    assert not s.complete()
    s.accept(KIND_BATTERY, '170000', '17000026100001')
    assert s.complete()
    assert s.components() == [(KIND_PART, '410067', '41006726100001'),
                              (KIND_BATTERY, '170000', '17000026100001')]


if __name__ == '__main__':
    test_a_component_in_the_bom_is_accepted()
    test_a_component_outside_the_bom_is_refused()
    test_the_same_code_twice_is_refused()
    test_more_than_the_quantity_is_refused()
    test_complete_only_when_every_line_is_satisfied()
    test_components_returns_the_refs_for_the_write()
    test_a_product_that_uses_a_battery_expects_that_one_battery()
    test_a_battery_of_another_model_is_refused()
    test_a_product_that_uses_a_battery_is_complete_only_with_it()
    print('ALL TESTS PASSED')
