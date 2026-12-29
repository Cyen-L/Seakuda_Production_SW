"""Tests for AssemblySession's BOM matching and completeness.

Pure logic - no Qt and no database - so they run with a bare `python test_assembly.py`.
"""
from assembly import AssemblySession, ScanProblem
from serials import KIND_BATTERY, KIND_PART, KIND_PRODUCT


def _session():
    """A two-line BOM session: one raw part (410025) plus one sub-assembly (905051)."""
    # product 901050 = one raw part (410025) + one sub-assembly (905051)
    return AssemblySession('901050', {(KIND_PART, '410025'): 1, (KIND_PRODUCT, '905051'): 1})


def test_a_component_in_the_bom_is_accepted():
    """An accepted code fills its own BOM line; the other line stays empty."""
    s = _session()
    s.accept(KIND_PART, '410025', '41002526100001')
    assert s.summary() == [(KIND_PART, '410025', ['41002526100001'], 1),
                           (KIND_PRODUCT, '905051', [], 1)]


def test_summary_carries_the_codes_of_a_line_needing_more_than_one():
    """The BOM table shows which serials went on a line, so they travel with it."""
    s = AssemblySession('901050', {(KIND_PART, '410025'): 2})
    s.accept(KIND_PART, '410025', '41002500000001')
    assert s.summary() == [(KIND_PART, '410025', ['41002500000001'], 2)]
    s.accept(KIND_PART, '410025', '41002500000002')
    assert s.summary() == [(KIND_PART, '410025',
                            ['41002500000001', '41002500000002'], 2)]


def test_a_component_outside_the_bom_is_refused():
    """A model the product's BOM does not list cannot be accepted."""
    s = _session()
    try:
        s.accept(KIND_PART, '999999', '99999926100001')
    except ScanProblem:
        pass
    else:
        raise AssertionError('a model outside the BOM was accepted')


def test_the_same_code_twice_is_refused():
    """One barcode cannot fill two slots of the same line."""
    s = _session()
    s.accept(KIND_PART, '410025', '41002526100001')
    try:
        s.accept(KIND_PART, '410025', '41002526100001')
    except ScanProblem:
        pass
    else:
        raise AssertionError('a repeated code was accepted')


def test_more_than_the_quantity_is_refused():
    """A line accepts no more codes than its BOM quantity."""
    s = AssemblySession('901050', {(KIND_PART, '410025'): 1})
    s.accept(KIND_PART, '410025', '41002526100001')
    try:
        s.accept(KIND_PART, '410025', '41002526100002')
    except ScanProblem:
        pass
    else:
        raise AssertionError('a component past the BOM quantity was accepted')


def test_complete_only_when_every_line_is_satisfied():
    """The unit is complete only once every BOM line has all its units."""
    s = _session()
    assert not s.complete()
    s.accept(KIND_PART, '410025', '41002526100001')
    assert not s.complete()
    s.accept(KIND_PRODUCT, '905051', '90505126100001')
    assert s.complete()


def test_components_returns_the_refs_for_the_write():
    """components() yields (kind, model, ref) per scan, in BOM line order."""
    s = _session()
    s.accept(KIND_PART, '410025', '41002526100001')
    s.accept(KIND_PRODUCT, '905051', '90505126100001', ref=7)
    assert s.components() == [(KIND_PART, '410025', '41002526100001'),
                              (KIND_PRODUCT, '905051', 7)]


def test_a_battery_is_a_bom_line_like_any_other():
    """A battery is matched, counted and completed exactly like any other BOM line."""
    # product 905051 = one battery (170000) + one raw part (410067). Nothing about the
    # battery is special any more: it is a line in the same BOM.
    s = AssemblySession('905051', {(KIND_BATTERY, '170000'): 1, (KIND_PART, '410067'): 1})
    assert s.summary() == [(KIND_BATTERY, '170000', [], 1), (KIND_PART, '410067', [], 1)]
    s.accept(KIND_PART, '410067', '41006726100001')
    assert not s.complete()
    s.accept(KIND_BATTERY, '170000', '17000026100001')
    assert s.complete()
    assert s.components() == [(KIND_BATTERY, '170000', '17000026100001'),
                              (KIND_PART, '410067', '41006726100001')]


def test_a_battery_of_another_model_is_refused():
    """A battery whose model the BOM does not ask for is refused."""
    s = AssemblySession('905051', {(KIND_BATTERY, '170000'): 1})
    try:
        s.accept(KIND_BATTERY, '170004', '17000426100001')
    except ScanProblem:
        pass
    else:
        raise AssertionError('a battery the product does not use was accepted')


def test_slots_lists_every_instance_with_its_code():
    """One entry per instance - a line of 2 is two entries - so the screen can give each
    its own box, and each entry carries the code that filled it, or '' while it waits."""
    s = AssemblySession('901050', {(KIND_PART, '410025'): 2, (KIND_PRODUCT, '905051'): 1})
    assert s.slots() == [(KIND_PART, '410025', 0, ''),
                         (KIND_PART, '410025', 1, ''),
                         (KIND_PRODUCT, '905051', 0, '')]
    s.accept(KIND_PART, '410025', '41002500000001')
    assert s.slots() == [(KIND_PART, '410025', 0, '41002500000001'),
                         (KIND_PART, '410025', 1, ''),
                         (KIND_PRODUCT, '905051', 0, '')]
    s.accept(KIND_PART, '410025', '41002500000002')
    s.accept(KIND_PRODUCT, '905051', '90505126100001')
    assert s.slots() == [(KIND_PART, '410025', 0, '41002500000001'),
                         (KIND_PART, '410025', 1, '41002500000002'),
                         (KIND_PRODUCT, '905051', 0, '90505126100001')]


def test_slots_of_a_product_with_no_lines_is_empty():
    """A product with an empty BOM needs no component boxes."""
    assert AssemblySession('901050', {}).slots() == []


if __name__ == '__main__':
    test_a_component_in_the_bom_is_accepted()
    test_summary_carries_the_codes_of_a_line_needing_more_than_one()
    test_a_component_outside_the_bom_is_refused()
    test_the_same_code_twice_is_refused()
    test_more_than_the_quantity_is_refused()
    test_complete_only_when_every_line_is_satisfied()
    test_components_returns_the_refs_for_the_write()
    test_a_battery_is_a_bom_line_like_any_other()
    test_a_battery_of_another_model_is_refused()
    test_slots_lists_every_instance_with_its_code()
    test_slots_of_a_product_with_no_lines_is_empty()
    print('ALL TESTS PASSED')
