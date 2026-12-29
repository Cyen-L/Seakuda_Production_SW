"""The export dialog's filter cascade, checked offscreen without a database.

Work order decides which models can be picked, the model decides which test types can be
picked, and a level only becomes usable once the level above it names something. The two
fetch helpers are stand-ins, so what is asserted here is the wiring and the enabled
state, not the SQL.

Run with:  python test_ft_export_dialog.py
"""
import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt5.QtCore import QDate
from PyQt5.QtWidgets import QApplication

import tab_tools

APP = QApplication.instance() or QApplication([])

WORK_ORDERS = [('MRF-26-11-002', '905021', '48V Battery', 'PROCESSING'),
               ('MRF-26-12-001', '410141', 'PCBA (LCD)', 'COMPLETED')]
# Canned answers keyed the way the dialog asks: MODELS by work order id (None = all),
# TEST_TYPES by (work order id, model id) with None standing for "(all ...)".
MODELS = {
    'MRF-26-11-002': [('905021', '48V Battery', 'product')],
    'MRF-26-12-001': [('410141', 'PCBA (LCD)', 'part')],
    None: [('410141', 'PCBA (LCD)', 'part'), ('905021', '48V Battery', 'product')],
}
TEST_TYPES = {
    ('MRF-26-11-002', None): ['Functional', 'PCBA'],
    ('MRF-26-11-002', '905021'): ['Functional'],
    ('MRF-26-12-001', None): ['PCBA'],
    ('MRF-26-12-001', '410141'): ['PCBA'],
    (None, None): ['Functional', 'PCBA'],
}

CALLS = []
ALL_STATIONS = ('BS', 'WD', 'PC', 'FT', 'HP')


def fake_models(work_order_id=None, stations=ALL_STATIONS):
    """Stand-in for fetch_result_models: records the call and answers from MODELS."""
    CALLS.append(('models', work_order_id, tuple(stations)))
    return MODELS[work_order_id]


def fake_test_types(work_order_id=None, model_id=None):
    """Stand-in for fetch_ft_test_types: records the call and answers from TEST_TYPES."""
    CALLS.append(('types', work_order_id, model_id))
    return TEST_TYPES[(work_order_id, model_id)]


# Patch the database lookups the dialog makes, before any dialog is built.
tab_tools.fetch_result_models = fake_models
tab_tools.fetch_ft_test_types = fake_test_types


def dialog():
    """A fresh export dialog with the call log cleared."""
    CALLS.clear()
    return tab_tools.ExportResultDialog(WORK_ORDERS)


def texts(combo):
    """The item labels of a combo box, in order."""
    return [combo.itemText(index) for index in range(combo.count())]


def test_only_the_work_order_is_usable_at_first_and_nothing_is_chosen():
    """On opening: only work order is enabled, nothing chosen, no query made, all stations ticked."""
    d = dialog()

    assert d.work_order_combo.isEnabled()
    assert d.work_order_combo.currentIndex() == -1
    assert not d.product_combo.isEnabled()
    assert not d.test_type_combo.isEnabled()
    assert d.product_combo.count() == 0
    assert d.test_type_combo.count() == 0
    assert d.collect() == (None, None, None, None, None, ALL_STATIONS)
    # Every station starts ticked so one OK exports them all; unticking narrows it.
    assert d._selected_stations() == ALL_STATIONS
    # Opening the dialog asks the database nothing: nothing is being narrowed yet.
    assert CALLS == [], CALLS


def test_picking_a_work_order_offers_its_models_then_its_test_types():
    """Choosing a work order fills the product list (with "(all products)") and widens
    test types to every type FT recorded for the order."""
    d = dialog()
    d.work_order_combo.setCurrentIndex(1)

    assert d.product_combo.isEnabled()
    assert d.product_combo.currentIndex() == 0
    assert texts(d.product_combo) == ['(all products)', '905021  48V Battery  [product]']
    assert ('models', 'MRF-26-11-002', ALL_STATIONS) in CALLS, CALLS

    assert d.test_type_combo.isEnabled()
    assert texts(d.test_type_combo) == ['(all test types)', 'Functional', 'PCBA']
    assert ('types', 'MRF-26-11-002', None) in CALLS, CALLS
    assert d.collect() == (None, None, 'MRF-26-11-002', None, None, ALL_STATIONS)


def test_picking_a_model_narrows_the_test_types_to_that_model():
    """Choosing a model re-queries the test types for that (work order, model) pair."""
    d = dialog()
    d.work_order_combo.setCurrentIndex(1)
    d.product_combo.setCurrentIndex(1)

    assert texts(d.test_type_combo) == ['(all test types)', 'Functional']
    assert ('types', 'MRF-26-11-002', '905021') in CALLS, CALLS
    assert d.collect() == (None, None, 'MRF-26-11-002', '905021', None, ALL_STATIONS)


def test_the_narrowest_choice_is_what_collect_returns():
    """With every level set, collect() returns the full filter tuple."""
    d = dialog()
    d.work_order_combo.setCurrentIndex(1)
    d.product_combo.setCurrentIndex(1)
    d.test_type_combo.setCurrentIndex(1)

    assert d.collect() == (None, None, 'MRF-26-11-002', '905021', 'Functional',
                           ALL_STATIONS)


def test_another_work_order_rebuilds_both_lists():
    """Changing work order resets product to "(all products)" and refills test types."""
    d = dialog()
    d.work_order_combo.setCurrentIndex(1)
    d.product_combo.setCurrentIndex(1)
    d.test_type_combo.setCurrentIndex(1)

    d.work_order_combo.setCurrentIndex(2)

    assert texts(d.product_combo) == ['(all products)', '410141  PCBA (LCD)  [part]']
    assert d.product_combo.currentIndex() == 0
    assert texts(d.test_type_combo) == ['(all test types)', 'PCBA']
    assert d.collect() == (None, None, 'MRF-26-12-001', None, None, ALL_STATIONS)


def test_all_work_orders_offers_every_model_including_the_boards():
    """Picking '(all work orders)' widens products to every model and test types to all."""
    # A board's PCBA run has no work order of its own, so "(all work orders)" is the only
    # way to reach those runs - the model list has to widen to the whole catalogue.
    d = dialog()
    d.work_order_combo.setCurrentIndex(1)
    d.work_order_combo.setCurrentIndex(0)

    assert texts(d.product_combo) == ['(all products)', '410141  PCBA (LCD)  [part]',
                                      '905021  48V Battery  [product]']
    assert texts(d.test_type_combo) == ['(all test types)', 'Functional', 'PCBA']
    assert d.collect() == (None, None, None, None, None, ALL_STATIONS)


def test_unticking_stations_narrows_the_export_and_hides_test_type():
    """Unticking FT disables the test-type box and re-queries models for the remaining stations."""
    d = dialog()
    d.work_order_combo.setCurrentIndex(1)
    d.product_combo.setCurrentIndex(1)
    assert d.test_type_combo.isEnabled()

    d.station_ticks['FT'].setChecked(False)
    assert not d.test_type_combo.isEnabled()
    assert d.collect()[4] is None
    assert d.collect()[5] == ('BS', 'WD', 'PC', 'HP')
    assert ('models', 'MRF-26-11-002', ('BS', 'WD', 'PC', 'HP')) in CALLS, CALLS

    d.station_ticks['BS'].setChecked(False)
    assert d._selected_stations() == ('WD', 'PC', 'HP')


def test_the_date_range_is_optional_and_still_checked():
    """Dates start disabled and unset; ticking enables them and a reversed range is refused."""
    d = dialog()
    assert d.collect()[:2] == (None, None)
    assert not d.start_edit.isEnabled()

    d.date_tick.setChecked(True)
    assert d.start_edit.isEnabled() and d.end_edit.isEnabled()

    # A start after the end (today by default), expressed against today so the test
    # does not rot on a calendar date.
    d.start_edit.setDate(QDate.currentDate().addDays(1))
    try:
        d.collect()
    except ValueError as exc:
        assert 'before the start date' in str(exc), exc
    else:
        raise AssertionError('a reversed range must be refused')


if __name__ == '__main__':
    test_only_the_work_order_is_usable_at_first_and_nothing_is_chosen()
    test_picking_a_work_order_offers_its_models_then_its_test_types()
    test_picking_a_model_narrows_the_test_types_to_that_model()
    test_the_narrowest_choice_is_what_collect_returns()
    test_another_work_order_rebuilds_both_lists()
    test_all_work_orders_offers_every_model_including_the_boards()
    test_unticking_stations_narrows_the_export_and_hides_test_type()
    test_the_date_range_is_optional_and_still_checked()
    print('ALL TESTS PASSED')
