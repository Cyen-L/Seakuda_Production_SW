"""Tests for the Trace tree shape in trace.py.

They drive load_children with a stand-in for the database module, so the tests
need neither Qt nor a database. What they pin down is the shape the tab shows:
which stations a battery, a part and a product carry, that components hang under
a unit, that nothing is silently dropped, and how one row is worded.

Run with:  python test_trace.py
"""

import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from trace import (KIND_BATTERY, KIND_PART, KIND_PRODUCT, MAX_CHILDREN,
                   detail_node, group_node, item_node, load_children,
                   result_node, work_order_node)

WHEN = datetime(2026, 10, 7, 11, 21)


class Stub(object):
    """A stand-in for the database module: each read returns what a test set."""

    def __init__(self, **rows):
        """Give every query a neutral default, then overwrite what the test set."""
        self.units = []
        self.transfers = []
        self.unbuilt = []
        self.components = []
        self.bs = None
        self.pc = None
        self.wd = None
        self.ft = []
        self.hp = []
        self.cells = None
        self.welds = []
        self.ft_steps = []
        self.hp_steps = []
        for name, value in rows.items():
            setattr(self, name, value)

    def fetch_work_order_units(self, work_order_id, limit=None):
        """Unfitted items registered against the work order."""
        return self.units

    def fetch_work_order_transfers(self, work_order_id, limit=None):
        """Items of the work order fitted into units of another work order."""
        return self.transfers

    def fetch_unbuilt_items(self, limit=None):
        """Items with no work order and no live parent."""
        return self.unbuilt

    def fetch_components(self, parent_item_id):
        """Components fitted in a unit right now."""
        return self.components

    def fetch_bs_result(self, serial):
        """The BS summary row for a battery serial."""
        return self.bs

    def fetch_pc_result(self, serial):
        """The PC check row for a battery serial."""
        return self.pc

    def fetch_wd_result(self, serial):
        """The WD summary row for a battery serial."""
        return self.wd

    def fetch_ft_results(self, item_id):
        """FT runs keyed by item id."""
        return self.ft

    def fetch_hp_results(self, serial):
        """HP runs keyed by product serial."""
        return self.hp

    def fetch_bs_cells(self, result_id):
        """(voltage[], resistance[]) arrays of one BS row."""
        return self.cells

    def fetch_wd_details(self, result_id):
        """One row per weld of one WD result."""
        return self.welds

    def fetch_ft_details(self, result_id):
        """Step rows of one FT result."""
        return self.ft_steps

    def fetch_hp_details(self, result_id):
        """Step rows of one HP result."""
        return self.hp_steps


def types(children):
    """The 'Type' column of a list of child nodes, in order."""
    return [child['type'] for child in children]


# --------------------------------------------------------------------- units --

def test_a_work_order_lists_its_units():
    """An unfitted product of the work order appears as a Product row with its time."""
    stub = Stub(units=[(1, '905021021112610000101', '905021', '48V Battery',
                        KIND_PRODUCT, WHEN, 'Local')])
    children = load_children(work_order_node('260004', '905021', '48V Battery',
                                             'PROCESSING'), stub)
    assert types(children) == ['Product']
    assert children[0]['serial'] == '905021021112610000101'
    assert children[0]['model'] == '905021'
    assert children[0]['info'] == 'registered 2026-10-07 11:21 by Local'
    assert children[0]['expandable'] is True


def test_a_work_order_lists_the_batteries_registered_against_it():
    """A battery registered against the work order keeps kind Battery and expands to BS/PC/WD."""
    # BS registers a battery against the work order its unit will be built for,
    # so that work order is not empty before assembly; the row keeps its own kind
    # and therefore expands into BS/PC/WD rather than into components.
    stub = Stub(units=[(2, '17000426090001', '170004', 'BAT360-8',
                        KIND_BATTERY, WHEN, None)],
                bs=(41, 'Local', WHEN, 3.3, 3.2, 3.25, 0.01, True))
    children = load_children(work_order_node('260001', '905021', '48V Battery',
                                             'PROCESSING'), stub)
    assert types(children) == ['Battery']
    assert children[0]['item_kind'] == KIND_BATTERY
    assert types(load_children(children[0], stub)) == ['BS']


def test_a_work_order_shows_where_its_fitted_items_went():
    """Items fitted into units of another work order become 'Assembled in ...' rows,
    one per destination, the no-work-order bucket last."""
    # 260002's ten products were built into 260005's units; the work order keeps
    # one row per destination so it does not read as empty.
    stub = Stub(transfers=[
        (11, '905051011612609000101', '905051', 'BUB', KIND_PRODUCT, WHEN,
         'Local', '901050021102610000101', '260005'),
        (12, '905051011612609000201', '905051', 'BUB', KIND_PRODUCT, WHEN,
         'Local', '901050021102610000201', '260005'),
        (13, '905051011612609000301', '905051', 'BUB', KIND_PRODUCT, WHEN,
         'Local', '901050021102610000301', None)])
    children = load_children(work_order_node('260002', '905051', 'BUB',
                                             'PROCESSING'), stub)
    assert types(children) == ['Assembled in 260005',
                               'Assembled in (no work order)']
    assert children[0]['info'] == '2 items fitted into units of that work order'
    assert children[1]['expandable'] is True

    moved = load_children(children[0], stub)
    assert types(moved) == ['Product', 'Product']
    assert moved[0]['serial'] == '905051011612609000101'
    assert moved[0]['info'] == ('registered 2026-10-07 11:21 by Local, '
                                'inside 901050021102610000101')


def test_the_not_built_group_keeps_each_item_kind():
    """The '(not built into a unit)' group labels each item by its own kind and keeps
    every row expandable."""
    stub = Stub(unbuilt=[(2, '17000099990008', '170000', 'BUB40-30', KIND_BATTERY,
                          WHEN, 'Local'),
                         (3, '4100229999990010', '410022', 'PCBA', KIND_PART,
                          WHEN, None)])
    children = load_children(group_node(), stub)
    assert types(children) == ['Battery', 'Part']
    # A part can carry FT runs (a PCBA is tested before it is fitted), so its row
    # offers to expand just like a battery's.
    assert children[0]['expandable'] is True
    assert children[1]['expandable'] is True


def test_a_long_list_is_cut_off_with_a_note():
    """More than MAX_CHILDREN rows are cut and a '(showing first N)' note is appended."""
    rows = [(i, str(i), '905021', '48V Battery', KIND_PRODUCT, WHEN, 'Local')
            for i in range(MAX_CHILDREN + 1)]
    children = load_children(work_order_node('260004', '905021', None, None),
                             Stub(units=rows))
    assert len(children) == MAX_CHILDREN + 1
    assert children[-1]['type'] == f'(showing first {MAX_CHILDREN})'


# -------------------------------------------------------------------- battery --

def test_a_battery_carries_its_three_stations_in_order():
    """A battery expands to BS, PC then WD, each summarised and carrying its own data."""
    stub = Stub(bs=(41, 'Local', WHEN, 3.2987, 3.2978, 3.2983, 0.0152, True),
                pc=(24, 'Local', WHEN, True, 53222),
                wd=(27, 'Local', WHEN, True, 112))
    children = load_children(item_node(2, '17000426100009', '170004', 'BAT360-8',
                                       KIND_BATTERY, ''), stub)
    assert types(children) == ['BS', 'PC', 'WD']
    assert [child['expandable'] for child in children] == [True, True, True]
    assert 'voltage mean 3.2983' in children[0]['info']
    assert 'min 3.2978' in children[0]['info']
    assert '112 welds' in children[2]['info']
    # The PC node keeps the image size so its row can offer to open the picture.
    assert children[1]['image_size'] == 53222


def test_a_battery_without_per_cell_values_says_so_and_does_not_expand():
    """A historical BS row with no cell arrays says so and is not expandable."""
    stub = Stub(bs=(9, 'Local', WHEN, None, None, None, None, False))
    children = load_children(item_node(2, '17000099990008', '170000', 'BUB40-30',
                                       KIND_BATTERY, ''), stub)
    assert types(children) == ['BS']
    assert 'no per-cell values' in children[0]['info']
    assert children[0]['expandable'] is False


def test_a_battery_that_has_not_run_a_station_simply_omits_it():
    """Stations with no result row produce no node at all."""
    stub = Stub(bs=(9, 'Local', WHEN, 3.3, 3.2, 3.25, 0.01, True))
    children = load_children(item_node(2, '17000099990008', '170000', 'BUB40-30',
                                       KIND_BATTERY, ''), stub)
    assert types(children) == ['BS']


# -------------------------------------------------------------------- product --

def test_a_product_lists_components_then_its_own_tests():
    """A product's children are its fitted components first, then its FT and HP runs."""
    stub = Stub(components=[
                    (7, KIND_BATTERY, '170004', 'BAT360-8', '17000426100009',
                     WHEN, 'Local'),
                    (8, KIND_PART, '410022', 'PCBA', '4100229999990010',
                     WHEN, 'Local')],
                ft=[(1, 'Local', WHEN, True, 'Functional')],
                hp=[(2, 'Local', WHEN, False)])
    children = load_children(item_node(1, '905021021112610000101', '905021',
                                       '48V Battery', KIND_PRODUCT, ''), stub)
    assert types(children) == ['Battery', 'Part', 'FT - Functional', 'HP']
    assert children[0]['info'] == 'installed 2026-10-07 11:21 by Local'
    assert children[2]['info'] == 'PASS (2026-10-07 11:21 by Local)'
    assert children[3]['info'] == 'FAIL (2026-10-07 11:21 by Local)'


def test_a_product_inside_another_product_reads_as_a_sub_product():
    """A nested product component is labelled Sub-product instead of Product."""
    stub = Stub(components=[(5, KIND_PRODUCT, '905051', 'BUB',
                             '905051021112610000101', WHEN, 'Local')])
    children = load_children(item_node(1, '901050021112610000101', '901050', 'UPS',
                                       KIND_PRODUCT, ''), stub)
    assert types(children) == ['Sub-product']


def test_a_part_lists_its_own_ft_runs():
    """A part's children are its FT runs, labelled with the test type."""
    stub = Stub(ft=[(5, 'Local', WHEN, True, 'PCBA')])
    children = load_children(item_node(8, '4100289999990010', '410028',
                                       'PCBA (48V Battery)', KIND_PART, ''), stub)
    assert types(children) == ['FT - PCBA']
    assert children[0]['info'] == 'PASS (2026-10-07 11:21 by Local)'


def test_the_ft_row_names_its_test_type():
    """Tagged FT runs read 'FT - <type>'; an untagged one stays plain 'FT'."""
    stub = Stub(ft=[(5, 'Local', WHEN, True, 'Functional'),
                    (6, 'Local', WHEN, True, 'Final_First'),
                    (7, 'Local', WHEN, False, 'Final_Second'),
                    (8, 'Local', WHEN, True, None)])
    children = load_children(item_node(1, '905021031112612000101', '905021',
                                       '48V Battery', KIND_PRODUCT, ''), stub)
    assert types(children) == ['FT - Functional', 'FT - Final_First',
                               'FT - Final_Second', 'FT']
    # The station stays FT so every row still expands into its steps.
    assert [child['station'] for child in children] == ['FT'] * 4
    assert [child['expandable'] for child in children] == [True] * 4


def test_a_part_that_has_not_run_ft_holds_nothing():
    """A part with no FT run has no children."""
    stub = Stub()
    assert load_children(item_node(8, '4100229999990010', '410022', 'SOC Board',
                                   KIND_PART, ''), stub) == []


# --------------------------------------------------------------------- leaves --

def test_a_bs_result_expands_to_one_row_per_cell():
    """Each BS cell becomes a numbered detail row with its voltage and resistance."""
    stub = Stub(cells=([3.2987, 3.2985], [0.0154, 0.0150]))
    children = load_children(result_node('BS', 41, '17000426100009', '', True), stub)
    assert types(children) == ['BS cell', 'BS cell']
    assert children[1]['serial'] == '2'
    assert children[1]['info'] == 'voltage 3.2985, resistance 0.015'


def test_a_wd_result_expands_to_one_row_per_weld():
    """Each weld detail row is serialed by wd_num and summarises current, resistance
    and coordinates."""
    stub = Stub(welds=[('01L1', 'L001', 'OK', 2.04, 1.35, 89.6, 123.8, 5.9, -0.1)])
    children = load_children(result_node('WD', 27, '17000426100009', '', True), stub)
    assert types(children) == ['Weld']
    assert children[0]['serial'] == '01L1'
    assert children[0]['info'] == ('L001 OK peak 2.04 kA, 1.35 mohm '
                                   'at (89.6, 123.8, 5.9, -0.1)')


def test_a_pc_result_expands_to_the_image_row_it_can_open():
    """A PC result with an image gets one Image row carrying the pc_result id."""
    stub = Stub()
    node = result_node('PC', 24, '17000426100009', '', True, image_size=53222)
    children = load_children(node, stub)
    assert types(children) == ['Image']
    assert children[0]['image_result_id'] == 24
    assert '53222 bytes' in children[0]['info']


def test_ft_and_hp_result_steps_carry_their_readings():
    """FT steps show device/action/result; HP steps show kind, set/measured, time, pass."""
    ft_stub = Stub(ft_steps=[(1, 'DMM', 'measure', 'OK')])
    ft = load_children(result_node('FT', 1, 'S', '', True), ft_stub)
    assert ft[0]['info'] == 'DMM measure OK'

    hp_stub = Stub(hp_steps=[(1, 'ACW', 1.5, 0.005, 2.0, True),
                             (2, 'GB', 30.0, 50.2, 1.0, None)])
    hp = load_children(result_node('HP', 2, 'S', '', True), hp_stub)
    assert hp[0]['info'] == 'ACW: set 1.5, measured 0.005, 2 s, PASS'
    # A step the tester gave no verdict on shows a blank, not FAIL.
    assert hp[1]['info'].endswith(', ')


def test_a_detail_row_has_no_children():
    """A leaf detail node always yields an empty child list."""
    assert load_children(detail_node('Weld', '01L1', ''), Stub()) == []


if __name__ == '__main__':
    for name, function in sorted(globals().items()):
        if name.startswith('test_') and callable(function):
            function()
    print('ALL TESTS PASSED')
