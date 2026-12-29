# tab_trace.py
"""The Trace tab: the whole database as one expandable table.

The roots are the work orders, plus a group for the items that carry no work
order. A node reads its children the first time it is expanded, so opening the tab
costs one query per work order rather than a walk over everything. The search box
takes any serial - a unit, a part or a battery - expands the path down to it and
selects it.
"""
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QPixmap
from PyQt5.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
                             QPushButton, QTreeWidget, QTreeWidgetItem,
                             QHeaderView, QAbstractItemView, QMessageBox,
                             QDialog, QScrollArea, QMenu, QApplication)

import database
from trace import load_children, work_order_node, group_node, node_key

COLUMNS = ['Type', 'Model', 'Name', 'Serial', 'Details']


class TraceTab(QWidget):
    """Trace page: work orders -> items -> components -> test results as a lazy tree."""

    log_signal = pyqtSignal(str, str, str)

    def __init__(self, parent=None):
        """Build the page; the roots are not read until refresh() is called on opening."""
        super().__init__(parent)
        self.work_order_items = {}      # work order id -> its root item
        self.unbuilt_item = None
        self.init_ui()
        # The roots are read when the page is first opened, not when the window starts:
        # only one page is on screen at a time and the Create page is the first one.

    # ----------------------------------------------------------------- layout --

    def init_ui(self):
        """Lay out the search/refresh bar and the tree."""
        layout = QVBoxLayout()

        bar = QHBoxLayout()
        bar.addWidget(QLabel("Find:"))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "Serial number (unit / part / battery), or a work order id")
        self.search_edit.returnPressed.connect(self.search)
        bar.addWidget(self.search_edit, 1)
        self.search_btn = QPushButton("Search")
        self.search_btn.clicked.connect(self.search)
        bar.addWidget(self.search_btn)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh)
        bar.addWidget(self.refresh_btn)
        layout.addLayout(bar)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(COLUMNS)
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.setAlternatingRowColors(True)
        self.tree.itemExpanded.connect(self.on_expanded)
        self.tree.itemDoubleClicked.connect(self.on_double_clicked)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        header = self.tree.header()
        for column in range(len(COLUMNS) - 1):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.Stretch)
        layout.addWidget(self.tree)

        self.setLayout(layout)

    # ------------------------------------------------------------------ tree --

    def refresh(self):
        """Rebuild the roots: every work order, then the not-built group.

        Paths that were open before the rebuild are opened again, so a reload (a page
        switch, a Refresh) does not fold the branch being read.
        """
        try:
            rows = database.fetch_work_orders()
        except Exception as e:
            self.report_error("Load failed", str(e))
            return

        expanded = self._snapshot_expanded()
        self.tree.clear()
        self.work_order_items = {}
        self.unbuilt_item = None
        for work_order_id, model_id, name, status in rows:
            item = self._new_item(work_order_node(work_order_id, model_id, name,
                                                  status))
            self.tree.addTopLevelItem(item)
            self.work_order_items[work_order_id] = item
        self.unbuilt_item = self._new_item(group_node())
        self.tree.addTopLevelItem(self.unbuilt_item)
        self._restore_expanded(expanded)
        self.log_signal.emit("Info", "Trace loaded",
                             f"{len(rows)} work orders")

    def _snapshot_expanded(self):
        """Keys of the nodes that are open now, read before the tree is cleared."""
        keys = set()

        def walk(item):
            """Collect the key of every expanded row below `item`."""
            node = item.data(0, Qt.UserRole) or {}
            if item.isExpanded():
                keys.add(node_key(node))
            for index in range(item.childCount()):
                walk(item.child(index))

        for index in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(index))
        return keys

    def _restore_expanded(self, keys):
        """Open the nodes recorded in `keys`, loading children on the way down."""
        if not keys:
            return

        def walk(item):
            """Re-open the rows whose key was recorded, loading children as it goes."""
            node = item.data(0, Qt.UserRole) or {}
            if node_key(node) in keys:
                item.setExpanded(True)
                self.ensure_children(item)
            for index in range(item.childCount()):
                walk(item.child(index))

        for index in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(index))

    def _show_context_menu(self, pos):
        """Right-click on a row: offer to copy its serial to the clipboard."""
        item = self.tree.itemAt(pos)
        if item is None:
            return
        node = item.data(0, Qt.UserRole) or {}
        serial = node.get('serial') or ''
        menu = QMenu(self)
        copy_action = menu.addAction("Copy serial")
        copy_action.setEnabled(bool(serial))
        chosen = menu.exec_(self.tree.viewport().mapToGlobal(pos))
        if chosen is copy_action and serial:
            QApplication.clipboard().setText(str(serial))

    def _new_item(self, node):
        """A tree row for a node; expandable rows carry a placeholder so the
        arrow shows before the children are read."""
        item = QTreeWidgetItem([node['type'], node['model'], node['name'],
                                node['serial'], node['info']])
        item.setData(0, Qt.UserRole, node)
        if node.get('expandable'):
            item.addChild(QTreeWidgetItem(['...', '', '', '', '']))
        return item

    def on_expanded(self, item):
        """Tree slot for itemExpanded: read the children (reporting failures, not raising)."""
        try:
            self.ensure_children(item)
        except Exception as e:
            self.report_error("Expand failed", str(e))

    def ensure_children(self, item):
        """Read a node's children the first time it is opened.

        The node dict lives on the row, so a loaded node stays loaded until the
        tab is refreshed.
        """
        node = item.data(0, Qt.UserRole)
        if node is None or not node.get('expandable') or node.get('loaded'):
            return
        children = load_children(node, database)
        item.takeChildren()
        for child in children:
            item.addChild(self._new_item(child))
        node['loaded'] = True

    def on_double_clicked(self, item, column):
        """Double-click on a PC result row opens its stored image."""
        node = item.data(0, Qt.UserRole)
        if node is None:
            return
        if node.get('image_result_id') is not None:
            self.show_image(node['image_result_id'])

    def show_image(self, pc_result_id):
        """Open the picture a PC result stored (pc_image.image_bytes)."""
        try:
            data = database.fetch_pc_image(pc_result_id)
        except Exception as e:
            self.report_error("Image load failed", str(e))
            return
        if not data:
            QMessageBox.information(self, "Image", "No image is stored for this result.")
            return
        pixmap = QPixmap()
        if not pixmap.loadFromData(bytes(data)):
            QMessageBox.warning(self, "Image",
                                "The stored bytes are not an image Qt can read.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"PC image (pc_result_id {pc_result_id})")
        layout = QVBoxLayout(dialog)
        area = QScrollArea()
        label = QLabel()
        label.setPixmap(pixmap)
        area.setWidget(label)
        layout.addWidget(area)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.resize(min(pixmap.width() + 60, 1200), min(pixmap.height() + 100, 900))
        dialog.exec_()

    # ---------------------------------------------------------------- search --

    def search(self):
        """Search box / Search button: select a work order, or open the path to a serial.

        A number that is a known work order id selects that root; otherwise the text
        is resolved to one serial (exactly or as the only partial match) and the tree
        is expanded down to it.
        """
        text = self.search_edit.text().strip()
        if not text:
            return
        try:
            if text in self.work_order_items:
                self._select(self.work_order_items[text])
                self.log_signal.emit("Info", "Trace search", f"work order {text}")
                return
            serial = self._resolve_serial(text)
            if serial is None:
                return
            target = self._reveal(serial)
            if target is None:
                QMessageBox.information(
                    self, "Search",
                    f"{serial} was found but its path could not be opened.")
                return
            self._select(target)
            self.log_signal.emit("Info", "Trace search", serial)
        except Exception as e:
            self.report_error("Search failed", str(e))

    def _resolve_serial(self, text):
        """The serial to show: the exact match, or the only one containing the
        text. Several partial matches are reported rather than guessed at."""
        if database.fetch_item(text) is not None:
            return text
        matches = database.search_item_serials(text, limit=2)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            QMessageBox.information(self, "Search",
                                    f'"{text}" matches more than one serial; '
                                    'type more of it.')
        else:
            QMessageBox.information(self, "Search", f'Nothing matches "{text}".')
        return None

    def _reveal(self, serial):
        """Open the tree down to one serial and return its row.

        The item is placed under the outermost thing that holds it, so the path
        is the same one the tree builds when browsed by hand: the work order the
        outermost item belongs to (any kind - a battery BS registered against a
        work order lives there too), or the not-built group when it has none.
        Each level is expanded before its children are searched: loading a level
        replaces the rows beneath it, so a row must not be held across that.
        """
        row = database.fetch_item(serial)
        if row is None:
            return None
        chain = database.fetch_item_ancestors(row[0])
        if not chain:
            return None
        top = chain[0]
        if top[5] in self.work_order_items:
            current = self.work_order_items[top[5]]
        else:
            current = self.unbuilt_item
        for step in chain:
            current.setExpanded(True)
            self.ensure_children(current)
            child = self._find_child(current, step[0])
            if child is None:
                return None
            current = child
        current.setExpanded(True)
        return current

    @staticmethod
    def _find_child(parent_item, item_id):
        """The child row whose node is the item with this id."""
        for index in range(parent_item.childCount()):
            child = parent_item.child(index)
            node = child.data(0, Qt.UserRole)
            if node is not None and node.get('item_id') == item_id:
                return child
        return None

    def _select(self, item):
        """Make a row the current one, scroll it into view and expand it."""
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)
        item.setExpanded(True)

    # ----------------------------------------------------------------- errors --

    def report_error(self, category, message):
        """Surface a failure in the log and the dialog.

        A slot that raises would abort the process under PyQt, so every slot
        routes its failures here instead.
        """
        self.log_signal.emit("Error", category, message)
        QMessageBox.critical(self, "Trace", f"{category}: {message}")
