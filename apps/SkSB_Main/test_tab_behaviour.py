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
from PyQt5.QtWidgets import QApplication, QMessageBox, QPlainTextEdit, QWidget

import database
import logger
import main_window
import prefs
import tab_data
import tab_log
import tab_tools
import tab_trace
import tab_work_order
from trace import item_node, node_key, work_order_node

APP = QApplication.instance() or QApplication([])

CALLS = {}


def counting(name, value):
    """A stand-in query function that bumps CALLS[name] on every call and returns value.

    For the paging fetch (name 'fetch') it answers one synthetic row per requested
    offset instead, so a page turn can be observed.
    """
    def call(*args, **kwargs):
        """Count the call and return the canned value (or one page of fake rows)."""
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
    """Put back an attribute patched earlier with patch()."""
    setattr(module, name, value)


def test_page_turn_does_not_reread_the_table_shape():
    """A page turn re-reads only the row count and the page; a quiet refresh keeps the
    page; the operator's Refresh re-reads the shape and goes back to page one."""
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
        """Return the pre-set path as the operator's choice, with no filter name."""
        return StubFileDialog.path, ''


class QuietMessageBox:
    """QMessageBox stand-in: modal boxes do nothing but still answer question()."""

    Yes = QMessageBox.Yes
    No = QMessageBox.No
    question_answer = QMessageBox.Yes

    @staticmethod
    def information(*args, **kwargs):
        """Swallow the information box."""
        pass

    @staticmethod
    def critical(*args, **kwargs):
        """Swallow the critical box."""
        pass

    @staticmethod
    def warning(*args, **kwargs):
        """Swallow the warning box."""
        pass

    @staticmethod
    def question(*args, **kwargs):
        """Answer the yes/no question with whatever the test set."""
        return QuietMessageBox.question_answer


class StubInputDialog:
    """QInputDialog stand-in whose answer the test sets in `choice`."""

    choice = ('', True)

    @staticmethod
    def getItem(*args, **kwargs):
        """Return the canned (value, accepted) pair."""
        return StubInputDialog.choice


def test_the_page_filter_hides_non_matching_rows_and_the_export_follows_it():
    """The filter hides rows, the Export CSV writes only visible rows, and the details
    pane plus double-click edit follow the selected row."""
    def fetch(table_name, limit=1000, offset=0, order_by=()):
        """Three canned rows; any offset returns them (only one page is tested)."""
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

        # Selecting a row fills the read-only detail panel with the full values.
        tab.table.setCurrentCell(1, 0)
        assert 'id: 2' in tab.details.toPlainText(), tab.details.toPlainText()
        assert 'name: beta' in tab.details.toPlainText(), tab.details.toPlainText()

        # A double-click is the Edit Row button for that row.
        called = []
        original_edit = tab.edit_row
        tab.edit_row = lambda: called.append(tab.table.currentRow())
        try:
            tab._edit_from_double_click(2, 0)
        finally:
            tab.edit_row = original_edit
        assert called == [2], called
    finally:
        for module, name, original in restorers:
            restore(module, name, original)
        tab_data.QFileDialog = original_dialog
        tab_data.QMessageBox = original_box


def test_search_all_opens_the_page_holding_the_match():
    """Search all jumps to the page with the match and selects the matching row."""
    def fetch(table_name, limit=1000, offset=0, order_by=()):
        """Page 1 holds no match; the second page holds row id 1002."""
        if offset == 0:
            return ['id', 'name'], [(1, 'alpha')]
        return ['id', 'name'], [(1001, 'x'), (1002, 'needle')]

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
        (tab_data, 'fetch_table_data', patch(tab_data, 'fetch_table_data', fetch)),
        (tab_data, 'search_table_page', patch(
            tab_data, 'search_table_page',
            lambda *a, **k: {'row_number': 1002, 'key': {'id': 1002}})),
    ]
    original_box = tab_data.QMessageBox
    tab_data.QMessageBox = QuietMessageBox
    try:
        tab = tab_data.DataTab('sample')
        tab.filter_edit.setText('needle')
        tab.search_all()
        assert tab.row_offset == tab_data.PAGE_SIZE, tab.row_offset
        assert tab.table.currentRow() == 1, tab.table.currentRow()
        assert 'id: 1002' in tab.details.toPlainText(), tab.details.toPlainText()
    finally:
        for module, name, original in restorers:
            restore(module, name, original)
        tab_data.QMessageBox = original_box


def test_the_log_page_can_be_filtered():
    """The Log page filters by category dropdown and by a case-insensitive text match."""
    tmp = Path(tempfile.mkdtemp()) / 'activity_log.csv'
    with tmp.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(logger.HEADERS)
        writer.writerow(('2026-12-23 10:00:00', 'Info', 'Loaded', 'table item'))
        writer.writerow(('2026-12-23 10:00:01', 'Delete', 'Success', 'item 7'))
        writer.writerow(('2026-12-23 10:00:02', 'Info', 'Search all', 'item 7'))

    old_tab_file, old_logger_file = tab_log.LOG_FILE, logger.LOG_FILE
    tab_log.LOG_FILE = logger.LOG_FILE = tmp
    try:
        tab = tab_log.LogTab()
        assert 'All categories' == tab.category_combo.itemText(0)
        assert tab.category_combo.findData('Delete') >= 0

        tab.category_combo.setCurrentIndex(tab.category_combo.findData('Delete'))
        hidden = [tab.table.isRowHidden(row) for row in range(tab.table.rowCount())]
        assert hidden == [True, False, True], hidden

        tab.category_combo.setCurrentIndex(0)
        tab.filter_edit.setText('item 7')
        hidden = [tab.table.isRowHidden(row) for row in range(tab.table.rowCount())]
        assert hidden == [True, False, False], hidden
    finally:
        tab_log.LOG_FILE, logger.LOG_FILE = old_tab_file, old_logger_file


def test_the_row_form_picks_a_control_for_the_column_type():
    """Boolean/date/timestamp columns get their own widgets; an untouched timestamp
    keeps its exact stored text and an emptied date becomes NULL."""
    def column(name, data_type, nullable=True):
        """A get_column_info-shaped entry carrying the SQL data_type."""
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
    """One fake fetch_work_order_serials row with the given serial and no station data."""
    row = dict.fromkeys(database.WORK_ORDER_SERIAL_KEYS)
    row.update(serial=serial, model_id='M1', model_name='Model', kind='product',
               registered_at=None)
    return row


def test_unticking_a_station_hides_its_column_without_a_rebuild():
    """Unticking a station hides its column and the export follows the ticks, without
    re-reading the serials; closing a work order disables both status buttons."""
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

        tab.serial_filter.setText('s1')
        assert not tab.table.isRowHidden(0) and tab.table.isRowHidden(1)
        assert tab.count_label.text() == '1 of 2 serials', tab.count_label.text()
        tab.serial_filter.setText('')
        assert tab.count_label.text() == '2 serials', tab.count_label.text()

        assert tab.complete_btn.isEnabled() and tab.cancel_btn.isEnabled()
        calls = []
        original_status = patch(
            tab_work_order.database, 'set_work_order_status',
            lambda work_order, status: calls.append((work_order, status)) or 1)
        original_box = tab_work_order.QMessageBox
        QuietMessageBox.question_answer = QMessageBox.Yes
        tab_work_order.QMessageBox = QuietMessageBox
        try:
            tab._close_work_order('COMPLETED')
        finally:
            tab_work_order.QMessageBox = original_box
            restore(tab_work_order.database, 'set_work_order_status', original_status)
        assert calls == [('WO1', 'COMPLETED')], calls
        tab._statuses['WO1'] = 'COMPLETED'
        tab._update_status_buttons()
        assert not tab.complete_btn.isEnabled() and not tab.cancel_btn.isEnabled()
    finally:
        restore(tab_work_order.database, 'fetch_work_orders', original_orders)
        restore(tab_work_order.database, 'fetch_work_order_serials', original_serials)
        tab_work_order.QFileDialog = original_dialog
        tab_work_order.QMessageBox = original_box


def test_the_trace_page_does_not_read_at_startup():
    """Building the Trace page runs no query; the work orders are read on refresh()."""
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
    """Only the last MAX_ENTRIES rows are loaded, and adding one drops the oldest."""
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
        """Fake the info.transaction_status attribute and counters for closed/rollback."""
        self.info = type('Info', (), {'transaction_status': status})()
        self.closed = 0
        self.rolled_back = 0

    def rollback(self):
        """Count how often the wrapper rolled back."""
        self.rolled_back += 1


class FakeExtensions:
    """The transaction-status constants psycopg2.extensions would expose."""

    TRANSACTION_STATUS_IDLE = 0
    TRANSACTION_STATUS_INTRANS = 2


def test_tools_write_whole_table_writes_every_page():
    """_write_whole_table pages until a short/empty page and writes one header."""
    pages = {
        0: (['id', 'name'], [(1, 'a'), (2, 'b')]),
        2: (['id', 'name'], [(3, 'c')]),
    }

    def fetch(table_name, limit=1000, offset=0, order_by=()):
        """Serve the canned page for the offset, empty afterwards."""
        return pages.get(offset, (['id', 'name'], []))

    restorers = [
        (tab_tools, 'get_column_info', patch(tab_tools, 'get_column_info', lambda t: [
            {'name': 'id', 'kind': 'scalar'}, {'name': 'name', 'kind': 'scalar'}])),
        (tab_tools, 'get_primary_keys', patch(tab_tools, 'get_primary_keys',
                                             lambda t: ['id'])),
        (tab_tools, 'fetch_table_data', patch(tab_tools, 'fetch_table_data', fetch)),
    ]
    tmp = Path(tempfile.mkdtemp()) / 'whole.csv'
    try:
        written = tab_tools.ToolsTab._write_whole_table('sample', str(tmp), page_size=2)
        assert written == 3, written
        with tmp.open(encoding='utf-8-sig', newline='') as handle:
            rows = list(csv.reader(handle))
        assert rows == [['id', 'name'], ['1', 'a'], ['2', 'b'], ['3', 'c']], rows
    finally:
        for module, name, original in restorers:
            restore(module, name, original)


def test_search_table_page_builds_the_query_and_returns_the_row():
    """search_table_page escapes LIKE wildcards, ignores binary columns and returns the row number."""
    class FakeCursor:
        """Captures the SQL and params and answers with one (pk, rn) row."""

        def __init__(self):
            """Start with no statement captured."""
            self.sql = ''
            self.params = None

        def execute(self, sql, params=None):
            """Remember the statement and keep this cursor as the last instance."""
            self.sql = sql
            self.params = params
            FakeCursor.instance = self

        def fetchone(self):
            """The canned (id, row_number) result."""
            return (7, 42)

        def close(self):
            """No-op: the fake cursor/connection holds no resource to release."""
            pass

    class FakeConn:
        """Minimal connection handing out a FakeCursor."""

        def cursor(self):
            """A fresh FakeCursor."""
            return FakeCursor()

        def close(self):
            """No-op: the fake cursor/connection holds no resource to release."""
            pass

    original = patch(database, 'get_connection', lambda: FakeConn())
    try:
        columns = [{'name': 'id', 'kind': 'scalar'}, {'name': 'serial', 'kind': 'scalar'},
                   {'name': 'image_bytes', 'kind': 'binary'}]
        found = database.search_table_page('item', columns, ['id'], '50%_')
        assert found == {'row_number': 42, 'key': {'id': 7}}, found
        query = FakeCursor.instance
        assert query.params == ('%50\\%\\_%',), query.params
        assert 'ILIKE' in query.sql and 'row_number()' in query.sql, query.sql
        assert 'serial' in query.sql and 'image_bytes' not in query.sql, query.sql
    finally:
        restore(database, 'get_connection', original)


def test_prefs_remember_the_last_directory():
    """last_dir is empty until remember_dir has stored a path for that key."""
    handle = tempfile.NamedTemporaryFile(suffix='.ini', delete=False)
    handle.close()
    original = prefs.settings
    prefs.settings = lambda: QSettings(handle.name, QSettings.IniFormat)
    try:
        assert prefs.last_dir('export_csv') == ''
        prefs.remember_dir('export_csv', 'C:/some/dir')
        assert Path(prefs.last_dir('export_csv')) == Path('C:/some/dir')
    finally:
        prefs.settings = original
        os.unlink(handle.name)


def test_node_key_identifies_each_tree_row():
    """Every node kind yields a hashable key that survives a tree refresh."""
    assert node_key(work_order_node('WO1', 'M1', 'Model', 'PROCESSING')) == (
        'work_order', 'WO1')
    assert node_key(item_node(5, 'S1', 'M1', 'Model', 'product', '')) == ('item', 5)
    assert node_key({'kind': 'result', 'station': 'FT', 'result_id': 9}) == (
        'result', 'FT', 9)
    assert node_key({'kind': 'group'}) == ('group',)
    assert node_key({'kind': 'transfer', 'work_order_id': 'WO1',
                     'destination': None}) == ('transfer', 'WO1', None)


def test_closing_a_shared_connection_rolls_back_the_transaction_not_the_session():
    """close() on the reused connection rolls back only when a transaction is open."""
    idle = FakeConnection(FakeExtensions.TRANSACTION_STATUS_IDLE)
    database._ReusedConnection(idle).close()
    assert idle.rolled_back == 0 and idle.closed == 0

    reading = FakeConnection(FakeExtensions.TRANSACTION_STATUS_INTRANS)
    database._ReusedConnection(reading).close()
    assert reading.rolled_back == 1 and reading.closed == 0


def test_the_last_page_and_the_geometry_are_remembered():
    """The window opens on the remembered tab (which refreshes), tabs sit in the fixed
    order, errors reach the status bar, and closeEvent saves the current tab."""
    handle = tempfile.NamedTemporaryFile(suffix='.ini', delete=False)
    handle.close()
    settings = QSettings(handle.name, QSettings.IniFormat)
    settings.setValue(main_window.LAST_TAB_KEY, 'Work Order')
    settings.setValue(main_window.GEOMETRY_KEY, QByteArray(b'geometry'))

    class Stub(QWidget):
        """Stand-in for every tab page: tracks refreshes and stubs the geometry calls."""

        log_signal = pyqtSignal(str, str, str)
        trace_requested = pyqtSignal(str)

        def __init__(self, *args, **kwargs):
            """A fresh page with a zero refresh count."""
            super().__init__()
            self.refreshed = 0

        def add_entry(self, *args):
            """Swallow a Log tab entry."""
            pass

        def refresh(self, *args, **kwargs):
            """Count one reload of the page."""
            self.refreshed += 1

        def saveGeometry(self):
            """The canned geometry the window would persist."""
            return QByteArray(b'geometry')

        def restoreGeometry(self, geometry):
            """Pretend to apply a saved geometry."""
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
        assert 'Database:' in window.status_label.text(), window.status_label.text()
        window._on_log('Error', 'boom', '')
        assert 'Error: boom' in window.message_label.text(), window.message_label.text()

        window.tab_widget.setCurrentIndex(3)
        window.closeEvent(type('Event', (), {'accept': lambda self: None})())
        assert settings.value(main_window.LAST_TAB_KEY) == 'Tables'
    finally:
        for name, value in originals.items():
            setattr(main_window, name, value)
        os.unlink(handle.name)


def test_change_work_order_dialog_lists_only_other_work_orders():
    """The dialog hides the current work order from the target list, starts unselected,
    and previews the rows that would move."""
    from change_work_order import ChangeWorkOrderDialog

    plan = {
        'item': {'id': 1, 'serial': 'UNIT-1', 'model_id': 'M1', 'model_name': 'Unit',
                 'kind': 'product', 'work_order_id': 'WO1'},
        'targets': [
            {'id': 1, 'serial': 'UNIT-1', 'model_id': 'M1', 'model_name': 'Unit',
             'kind': 'product', 'work_order_id': 'WO1'},
            {'id': 2, 'serial': 'BAT-1', 'model_id': 'B1', 'model_name': 'Battery',
             'kind': 'battery', 'work_order_id': 'WO1'}],
        'parts_untouched': 1,
    }
    work_orders = [('WO1', 'M1', 'Unit', 'PROCESSING'),
                   ('WO2', 'M1', 'Unit', 'PROCESSING')]
    dialog = ChangeWorkOrderDialog(plan, work_orders)
    texts = [dialog.work_order_combo.itemText(i)
             for i in range(dialog.work_order_combo.count())]
    assert texts == ['WO2  Unit'], texts
    assert dialog.work_order_combo.currentIndex() == -1
    preview = dialog.findChildren(QPlainTextEdit)[0].toPlainText()
    assert 'UNIT-1' in preview and 'BAT-1' in preview, preview
    assert 'Parts (1)' in preview, preview


def test_delete_linked_unit_dialog_shows_components_and_test_counts():
    """The preview lists the components, history rows and only the non-zero station counts."""
    from delete_linked_unit import DeleteLinkedUnitDialog
    from PyQt5.QtWidgets import QLabel

    plan = {
        'item': {'id': 1, 'serial': 'Z-UNIT', 'model_id': 'M1', 'model_name': 'Unit',
                 'kind': 'product', 'work_order_id': 'WO1',
                 'work_order_status': 'PROCESSING'},
        'components': [
            {'id': 2, 'serial': 'PART-A', 'model_id': '410141', 'model_name': 'PCBA',
             'kind': 'part'},
            {'id': 3, 'serial': 'BAT-B', 'model_id': '170004', 'model_name': 'Battery',
             'kind': 'battery'}],
        'history_rows': 1,
        'tests': {'FT': 2, 'HP': 1, 'BI': 0, 'BS': 0, 'PC': 0, 'WD': 0},
    }
    dialog = DeleteLinkedUnitDialog(plan)
    preview = dialog.findChildren(QPlainTextEdit)[0].toPlainText()
    assert 'Components to unlink (2)' in preview, preview
    assert 'PART-A' in preview and 'BAT-B' in preview, preview
    assert 'Composition history rows under this unit to delete: 1' in preview, preview
    assert 'FT: 2' in preview and 'HP: 1' in preview, preview
    assert 'WD' not in preview, preview
    labels = ' '.join(label.text() for label in dialog.findChildren(QLabel))
    assert 'cannot be undone' in labels, labels


if __name__ == '__main__':
    test_page_turn_does_not_reread_the_table_shape()
    test_the_page_filter_hides_non_matching_rows_and_the_export_follows_it()
    test_search_all_opens_the_page_holding_the_match()
    test_the_log_page_can_be_filtered()
    test_the_row_form_picks_a_control_for_the_column_type()
    test_unticking_a_station_hides_its_column_without_a_rebuild()
    test_the_trace_page_does_not_read_at_startup()
    test_the_log_page_starts_in_one_batch_and_keeps_the_last_rows()
    test_tools_write_whole_table_writes_every_page()
    test_search_table_page_builds_the_query_and_returns_the_row()
    test_prefs_remember_the_last_directory()
    test_node_key_identifies_each_tree_row()
    test_closing_a_shared_connection_rolls_back_the_transaction_not_the_session()
    test_the_last_page_and_the_geometry_are_remembered()
    test_delete_linked_unit_dialog_shows_components_and_test_counts()
    print('ALL TESTS PASSED')
