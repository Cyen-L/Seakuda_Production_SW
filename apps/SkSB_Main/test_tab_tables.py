"""Tests for the table chooser in tab_tables.py.

The raw tables used to be one tab each; they now sit behind one page with a dropdown.
These cover the list it builds (grouping, labels, remembered selection) and that a table
is only read once it is chosen. They run offscreen with a stubbed DataTab and table list,
so no database is touched.

Run with:  python test_tab_tables.py
"""

import os
import sys
import tempfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt5.QtCore import QSettings, pyqtSignal
from PyQt5.QtWidgets import QApplication, QWidget

import tab_tables
from tab_tables import (LAST_TABLE_KEY, PLACEHOLDER, TablesTab, is_record_table,
                        table_groups, table_title)


class StubDataTab(QWidget):
    """Stands in for DataTab: records what it was asked to load."""

    log_signal = pyqtSignal(str, str, str)
    trace_requested = pyqtSignal(str)

    built = []
    refreshed = []

    def __init__(self, table_name, parent=None):
        """Record which table was asked for; no database read happens here."""
        super().__init__(parent)
        self.table_name = table_name
        StubDataTab.built.append(table_name)

    def refresh(self, quiet=False):
        """Record a refresh call together with its quiet flag."""
        StubDataTab.refreshed.append((self.table_name, quiet))


def test_table_title_matches_the_old_tab_names():
    """The dropdown label of a table is the title its old tab carried."""
    assert table_title('ft_result') == 'FT Result'
    assert table_title('bs_result') == 'BS Result'
    assert table_title('item') == 'Item'
    assert table_title('pc_image') == 'PC Image'
    assert table_title('work_order') == 'Work Order'


def test_record_tables_are_split_out_after_the_definition_tables():
    """table_groups lists definition tables first, station records second, and
    never emits an empty group."""
    tables = ['bs_result', 'composition', 'ft_detail', 'ft_result', 'item', 'model']
    assert is_record_table('wd_detail')
    assert not is_record_table('work_order')
    assert table_groups(tables) == [
        ('Definition tables', ['composition', 'item', 'model']),
        ('Station records', ['bs_result', 'ft_detail', 'ft_result']),
    ]
    # A table list of only one kind still yields one group, never an empty header.
    assert table_groups(['item', 'model']) == [('Definition tables', ['item', 'model'])]


def make_settings():
    """A throwaway QSettings backed by a temporary .ini file; returns (settings, path)."""
    handle = tempfile.NamedTemporaryFile(suffix='.ini', delete=False)
    handle.close()
    return QSettings(handle.name, QSettings.IniFormat), handle.name


def build(tables, settings):
    """A TablesTab wired to a stubbed table list and StubDataTab, with fresh call logs."""
    tab_tables.get_user_tables = lambda: tables
    tab_tables.DataTab = StubDataTab
    StubDataTab.built = []
    StubDataTab.refreshed = []
    return TablesTab(settings=settings)


def test_nothing_is_read_until_a_table_is_chosen():
    """Opening the page only lists tables; picking one builds its DataTab, remembers it,
    and switching tables replaces the page instead of stacking a second one."""
    settings, path = make_settings()
    try:
        tab = build(['bs_result', 'ft_result', 'item'], settings)
        assert tab.combo.itemText(0) == PLACEHOLDER
        assert tab.combo.itemData(0) is None
        assert tab.data_tab is None
        assert StubDataTab.built == []
        assert not tab.placeholder.isHidden()
        assert tab.combo.findText('BS Result') >= 0

        # Group headers are shown but cannot be chosen.
        header = tab.combo.findText('Definition tables')
        assert not tab.combo.model().item(header).isEnabled()
        assert tab.combo.model().item(tab.combo.findText('Item')).isEnabled()

        tab.combo.setCurrentIndex(tab.combo.findText('FT Result'))
        assert tab.selected_table == 'ft_result'
        assert StubDataTab.built == ['ft_result']
        assert tab.placeholder.isHidden()
        assert settings.value(LAST_TABLE_KEY) == 'ft_result'

        # Coming back to the page reloads the table on screen without a log line.
        tab.refresh()
        assert StubDataTab.refreshed == [('ft_result', True)]

        # Another table replaces the one on screen rather than adding to it.
        tab.combo.setCurrentIndex(tab.combo.findText('Item'))
        assert StubDataTab.built == ['ft_result', 'item']
        assert tab.selected_table == 'item'
        assert tabs_on_screen(tab) == 1
    finally:
        os.unlink(path)


def test_the_last_table_is_opened_again_next_time():
    """A remembered table in LAST_TABLE_KEY is selected and opened on load."""
    settings, path = make_settings()
    try:
        settings.setValue(LAST_TABLE_KEY, 'bs_result')
        tab = build(['bs_result', 'ft_result', 'item'], settings)
        assert tab.selected_table == 'bs_result'
        assert StubDataTab.built == ['bs_result']
        assert tab.combo.currentText() == 'BS Result'
    finally:
        os.unlink(path)


def test_a_forgotten_table_falls_back_to_the_placeholder():
    """A remembered table that no longer exists leaves the placeholder selected."""
    settings, path = make_settings()
    try:
        settings.setValue(LAST_TABLE_KEY, 'gone_table')
        tab = build(['item', 'model'], settings)
        assert tab.selected_table is None
        assert StubDataTab.built == []
        assert tab.combo.currentIndex() == 0
    finally:
        os.unlink(path)


def tabs_on_screen(tab):
    """How many DataTab widgets are stacked in the content layout (should be one)."""
    return tab.content.count()


if __name__ == '__main__':
    app = QApplication(sys.argv)
    test_table_title_matches_the_old_tab_names()
    test_record_tables_are_split_out_after_the_definition_tables()
    test_nothing_is_read_until_a_table_is_chosen()
    test_the_last_table_is_opened_again_next_time()
    test_a_forgotten_table_falls_back_to_the_placeholder()
    print('ALL TESTS PASSED')
