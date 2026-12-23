"""Offscreen tests for the behaviours the DB Manager optimisations introduced.

They cover what the pages refuse to re-read (a table's shape is read once until
Refresh), that an automatic reload keeps the page where it was, that unticking a
station hides a column instead of rebuilding the grid, that the Log page keeps a
bounded tail, that the shared connection ends its transactions instead of the
session, and that the last page and the window geometry are remembered.

Run with:  python test_tab_behaviour.py
"""
import csv
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt5.QtCore import QByteArray, QDate, QSettings, pyqtSignal
from PyQt5.QtWidgets import QApplication, QWidget

import database
import logger
import main_window
import tab_data
import tab_log
import tab_trace
import tab_work_order

APP = QApplication.instance() or QApplication([])

CALLS = {}


def counting(name, value):
    def call(*args, **kwargs):
        CALLS[name] = CALLS.get(name, 0) + 1
        if name == 'fetch':
            offset = kwargs.get('offset', 0)
            return ['id', 'name'], [(offset + 1, 'row')]
        return value
    return call


def patch(module, name, replacement):
    """Set module.name and return the value to give restore()."""
    original = getattr(module, name)
    setattr(module, name, replacement)
    return original


def restore(module, name, value):
    setattr(module, name, value)


def test_page_turn_does_not_reread_the_table_shape():
    CALLS.clear()
    restorers = [
        (tab_data, 'get_column_info', patch(tab_data, 'get_column_info', counting(
            'columns', [{'name': 'id', 'kind': 'scalar', 'nullable': False,
                         'has_default': False, 'identity': True},
                        {'name': 'name', 'kind': 'scalar', 'nullable': True,
                         'has_default': False, 'identity': False}]))),
        (tab_data, 'get_primary_keys', patch(tab_data, 'get_primary_keys', counting(
            'pks', ['id']))),
        (tab_data, 'get_foreign_keys', patch(tab_data, 'get_foreign_keys', counting(
            'fks', {}))),
        (tab_data, 'count_table_rows', patch(tab_data, 'count_table_rows', counting(
            'count', 2500))),
        (tab_data, 'fetch_table_data', patch(tab_data, 'fetch_table_data', counting(
            'fetch', None))),
    ]
    try:
        tab = tab_data.DataTab('sample')
        assert CALLS == {'columns': 1, 'pks': 1, 'fks': 1, 'count': 1, 'fetch': 1}, CALLS

        tab.next_page()
        assert tab.row_offset == tab_data.PAGE_SIZE
        assert CALLS['columns'] == 1 and CALLS['pks'] == 1 and CALLS['fks'] == 1, CALLS
        assert CALLS['count'] == 2 and CALLS['fetch'] == 2, CALLS

        # An automatic reload keeps the page on screen.
        tab.refresh(quiet=True)
        assert tab.row_offset == tab_data.PAGE_SIZE, tab.row_offset
        assert CALLS['columns'] == 1, CALLS

        # The operator's own Refresh re-reads the shape and starts at the first page.
        tab.on_refresh_clicked()
        assert tab.row_offset == 0
        assert CALLS['columns'] == 2 and CALLS['pks'] == 2 and CALLS['fks'] == 2, CALLS
    finally:
        for module, name, original in restorers:
            restore(module, name, original)


class StubFileDialog:
    """Answers the save dialog with whatever path the test chose."""
    path = ''

    @staticmethod
    def getSaveFileName(*args, **kwargs):
        return StubFileDialog.path, ''


class QuietMessageBox:
    @staticmethod
    def information(*args, **kwargs):
        pass

    @staticmethod
    def critical(*args, **kwargs):
        pass

    @staticmethod
    def warning(*args, **kwargs):
        pass


def test_the_page_filter_hides_non_matching_rows_and_the_export_follows_it():
    def fetch(table_name, limit=1000, offset=0, order_by=()):
        CALLS['fetch'] = CALLS.get('fetch', 0) + 1
        return ['id', 'name'], [('1', 'alpha'), ('2', 'beta'), ('3', 'ALPHA')]

    restorers = [
        (tab_data, 'get_column_info', patch(tab_data, 'get_column_info', counting(
            'columns', [{'name': 'id', 'kind': 'scalar', 'nullable': False,
                         'has_default': False, 'identity': True},
                        {'name': 'name', 'kind': 'scalar', 'nullable': True,
                         'has_default': False, 'identity': False}]))),
        (tab_data, 'get_primary_keys', patch(tab_data, 'get_primary_keys', counting(
            'pks', ['id']))),
        (tab_data, 'get_foreign_keys', patch(tab_data, 'get_foreign_keys', counting(
            'fks', {}))),
        (tab_data, 'count_table_rows', patch(tab_data, 'count_table_rows', counting(
            'count', 3))),
        (tab_data, 'fetch_table_data', patch(tab_data, 'fetch_table_data', fetch)),
    ]
    original_dialog = tab_data.QFileDialog
    original_box = tab_data.QMessageBox
    tmp = Path(tempfile.mkdtemp()) / 'export.csv'
    StubFileDialog.path = str(tmp)
    tab_data.QFileDialog = StubFileDialog
    tab_data.QMessageBox = QuietMessageBox
    try:
        tab = tab_data.DataTab('sample')
        tab.filter_edit.setText('alpha')
        assert not tab.table.isRowHidden(0)
        assert tab.table.isRowHidden(1)
        assert not tab.table.isRowHidden(2)
        assert 'Matched 2 of 3' in tab.page_label.text(), tab.page_label.text()

        tab.filter_edit.setText('beta')
        assert tab.table.isRowHidden(0) and tab.table.isRowHidden(2)
        assert 'Matched 1 of 3' in tab.page_label.text(), tab.page_label.text()

        tab.export_csv()
        with tmp.open(encoding='utf-8-sig', newline='') as handle:
            rows = list(csv.reader(handle))
        assert rows == [['id', 'name'], ['2', 'beta']], rows

        tab.filter_edit.setText('')
        assert 'Showing 1-3 of 3' == tab.page_label.text(), tab.page_label.text()
    finally:
        for module, name, original in restorers:
            restore(module, name, original)
        tab_data.QFileDialog = original_dialog
        tab_data.QMessageBox = original_box


def test_the_row_form_picks_a_control_for_the_column_type():
    def column(name, data_type, nullable=True):
        return {'name': name, 'kind': 'scalar', 'data_type': data_type,
                'nullable': nullable, 'has_default': False, 'identity': False}

    columns = [column('flag', 'boolean'), column('made_on', 'date'),
               column('produced_time', 'timestamp with time zone'),
               column('count', 'integer'), column('note', 'text')]
    row = ['True', '2026-12-20', '2026-12-23 10:22:33.123456+08:00', '5', 'x']
    dialog = tab_data.InsertEditDialog('sample', columns, row)
    values = dialog.get_values()
    assert values == ['true', '2026-12-20',
                      '2026-12-23 10:22:33.123456+08:00', '5', 'x'], values

    # A field left alone keeps its exact stored timestamp; a changed one is written
    # back in the display format, and an emptied date is NULL.
    dialog.inputs[1].setDate(QDate(2026, 12, 21))
    dialog.inputs[0].setCurrentIndex(0)
    values = dialog.get_values()
    assert values[0] == ''
    assert values[1] == '2026-12-21'
    assert values[2] == '2026-12-23 10:22:33.123456+08:00'

    empty = tab_data.InsertEditDialog('sample', columns, None)
    assert empty.get_values()[:3] == ['', '', '']


def station_row(serial):
    row = dict.fromkeys(database.WORK_ORDER_SERIAL_KEYS)
    row.update(serial=serial, model_id='M1', model_name='Model', kind='product',
               registered_at=None)
    return row


def test_unticking_a_station_hides_its_column_without_a_rebuild():
    CALLS.clear()
    original_orders = patch(tab_work_order.database, 'fetch_work_orders',
                            counting('orders', [('WO1', 'M1', 'Model', 'PROCESSING')]))
    original_serials = patch(
        tab_work_order.database, 'fetch_work_order_serials',
        counting('serials', [station_row('S1'), station_row('S2')]))
    original_dialog = tab_work_order.QFileDialog
    original_box = tab_work_order.QMessageBox
    tmp = Path(tempfile.mkdtemp()) / 'work_order.csv'
    StubFileDialog.path = str(tmp)
    tab_work_order.QFileDialog = StubFileDialog
    tab_work_order.QMessageBox = QuietMessageBox
    try:
        tab = tab_work_order.WorkOrderTab()
        # The page loads when it is opened, not when the window is built.
        assert CALLS == {}, CALLS

        tab.refresh()
        assert CALLS.get('orders') == 1, CALLS
        assert tab.work_order_combo.currentData() is None

        tab.work_order_combo.setCurrentIndex(tab.work_order_combo.findData('WO1'))
        assert CALLS['serials'] == 1, CALLS
        assert tab.table.columnCount() == len(tab_work_order.STATIONS) + 1
        assert tab.table.rowCount() == 2

        tab.station_ticks['wd'].setChecked(False)
        assert CALLS['serials'] == 1, CALLS
        hidden_column = [key for key, _ in tab_work_order.STATIONS].index('wd') + 1
        assert tab.table.isColumnHidden(hidden_column)
        assert not tab.table.isColumnHidden(1)
        assert tab.table.item(0, 0).text() == 'S1'

        # The export writes the grid as shown: the ticked stations only.
        tab.export_csv()
        with tmp.open(encoding='utf-8-sig', newline='') as handle:
            rows = list(csv.reader(handle))
        expected_header = ['Serial Number'] + [
            label for key, label in tab_work_order.STATIONS if key != 'wd']
        assert rows[0] == expected_header, rows[0]
        assert rows[1][0] == 'S1' and rows[2][0] == 'S2'
    finally:
        restore(tab_work_order.database, 'fetch_work_orders', original_orders)
        restore(tab_work_order.database, 'fetch_work_order_serials', original_serials)
        tab_work_order.QFileDialog = original_dialog
        tab_work_order.QMessageBox = original_box


def test_the_trace_page_does_not_read_at_startup():
    CALLS.clear()
    original = patch(tab_trace.database, 'fetch_work_orders',
                     counting('orders', [('WO1', 'M1', 'Model', 'PROCESSING')]))
    try:
        tab = tab_trace.TraceTab()
        assert CALLS == {}, CALLS
        tab.refresh()
        assert CALLS['orders'] == 1
    finally:
        restore(tab_trace.database, 'fetch_work_orders', original)


def test_the_log_page_starts_in_one_batch_and_keeps_the_last_rows():
    tmp = Path(tempfile.mkdtemp()) / 'activity_log.csv'
    with tmp.open('w', newline='', encoding='utf-8') as f:
        writer = __import__('csv').writer(f)
        writer.writerow(logger.HEADERS)
        for index in range(5):
            writer.writerow((f'2026-12-23 10:00:0{index}', 'Info', 'Event', f'row {index}'))

    old_tab_file, old_logger_file = tab_log.LOG_FILE, logger.LOG_FILE
    old_max = tab_log.LogTab.MAX_ENTRIES
    tab_log.LOG_FILE = logger.LOG_FILE = tmp
    tab_log.LogTab.MAX_ENTRIES = 3
    try:
        tab = tab_log.LogTab()
        assert tab.table.rowCount() == 3
        assert tab.table.item(0, 3).text() == 'row 2'

        tab.add_entry('Info', 'Event', 'row 5')
        assert tab.table.rowCount() == 3
        assert tab.table.item(0, 3).text() == 'row 3'
        assert tab.table.item(2, 3).text() == 'row 5'
    finally:
        tab_log.LOG_FILE, logger.LOG_FILE = old_tab_file, old_logger_file
        tab_log.LogTab.MAX_ENTRIES = old_max


class FakeConnection:
    """Enough of a psycopg2 connection to see what close() does to it."""

    def __init__(self, status):
        self.info = type('Info', (), {'transaction_status': status})()
        self.closed = 0
        self.rolled_back = 0

    def rollback(self):
        self.rolled_back += 1


class FakeExtensions:
    TRANSACTION_STATUS_IDLE = 0
    TRANSACTION_STATUS_INTRANS = 2


def test_closing_a_shared_connection_rolls_back_the_transaction_not_the_session():
    idle = FakeConnection(FakeExtensions.TRANSACTION_STATUS_IDLE)
    database._ReusedConnection(idle).close()
    assert idle.rolled_back == 0 and idle.closed == 0

    reading = FakeConnection(FakeExtensions.TRANSACTION_STATUS_INTRANS)
    database._ReusedConnection(reading).close()
    assert reading.rolled_back == 1 and reading.closed == 0


def test_the_last_page_and_the_geometry_are_remembered():
    handle = tempfile.NamedTemporaryFile(suffix='.ini', delete=False)
    handle.close()
    settings = QSettings(handle.name, QSettings.IniFormat)
    settings.setValue(main_window.LAST_TAB_KEY, 'Work Order')
    settings.setValue(main_window.GEOMETRY_KEY, QByteArray(b'geometry'))

    class Stub(QWidget):
        log_signal = pyqtSignal(str, str, str)

        def __init__(self, *args, **kwargs):
            super().__init__()
            self.refreshed = 0

        def add_entry(self, *args):
            pass

        def refresh(self, *args, **kwargs):
            self.refreshed += 1

        def saveGeometry(self):
            return QByteArray(b'geometry')

        def restoreGeometry(self, geometry):
            return True

    originals = {name: getattr(main_window, name) for name in (
        'LogTab', 'WizardsTab', 'TraceTab', 'WorkOrderTab', 'TablesTab', 'ToolsTab',
        'QSettings')}
    main_window.LogTab = Stub
    main_window.WizardsTab = Stub
    main_window.TraceTab = Stub
    main_window.WorkOrderTab = Stub
    main_window.TablesTab = lambda: Stub()
    main_window.ToolsTab = lambda: Stub()
    main_window.QSettings = lambda org, app: settings
    try:
        window = main_window.MainWindow()
        names = [window.tab_widget.tabText(i) for i in range(window.tab_widget.count())]
        assert names == ['Create', 'Trace', 'Work Order', 'Tables', 'Tools', 'Log'], names
        assert window.tab_widget.currentIndex() == 2, window.tab_widget.currentIndex()
        assert window.work_order_tab.refreshed == 1

        window.tab_widget.setCurrentIndex(3)
        window.closeEvent(type('Event', (), {'accept': lambda self: None})())
        assert settings.value(main_window.LAST_TAB_KEY) == 'Tables'
    finally:
        for name, value in originals.items():
            setattr(main_window, name, value)
        os.unlink(handle.name)


if __name__ == '__main__':
    test_page_turn_does_not_reread_the_table_shape()
    test_the_page_filter_hides_non_matching_rows_and_the_export_follows_it()
    test_the_row_form_picks_a_control_for_the_column_type()
    test_unticking_a_station_hides_its_column_without_a_rebuild()
    test_the_trace_page_does_not_read_at_startup()
    test_the_log_page_starts_in_one_batch_and_keeps_the_last_rows()
    test_closing_a_shared_connection_rolls_back_the_transaction_not_the_session()
    test_the_last_page_and_the_geometry_are_remembered()
    print('ALL TESTS PASSED')
