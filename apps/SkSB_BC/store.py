# store.py
"""Owns the Online/Offline mode and every database call for the BC station.

The BC station has to reach the database to resolve a scanned code and to check
it against the work order's BOM, so there is no offline queue: while the database
is unreachable the Run tab refuses to start a unit. Everything here runs through
``tasks.run_in_background`` - a slow link must never block the GUI.
"""
from PyQt5.QtCore import QObject, QTimer, pyqtSignal

import database
import tasks

_TRUE_VALUES = ("TRUE", "T", "1", "YES")


def _to_bool(value):
    return str(value or "").strip().upper() in _TRUE_VALUES


def _active(value):
    """An unreadable active flag counts as active (only an explicit FALSE disables)."""
    if value is None or str(value).strip() == "":
        return True
    return _to_bool(value)


class DataStore(QObject):
    RETRY_INTERVAL_MS = 60_000

    mode_changed = pyqtSignal(bool)       # True = online
    _mode_requested = pyqtSignal(bool)    # internal: hands the switch to the GUI thread

    def __init__(self, parent=None):
        super().__init__(parent)
        self._online = False
        self._timer = QTimer(self)
        self._timer.setInterval(self.RETRY_INTERVAL_MS)
        self._timer.timeout.connect(self._retry)
        self._mode_requested.connect(self._apply_mode)

    @property
    def online(self):
        return self._online

    def start(self):
        """Probe the database in the background, so the window opens at once."""
        tasks.run_in_background(database.ping, self._probed, parent=self)

    def shutdown(self):
        """Stop the retry timer and let a call that is still running finish."""
        self._timer.stop()
        tasks.wait_for_tasks(self)

    def _probed(self, reachable):
        self._set_mode(reachable, force=True)

    def _set_mode(self, online, force=False):
        """May be called from any thread; _apply_mode owns everything else."""
        online = bool(online)
        if online == self._online and not force:
            return
        self._online = online
        self._mode_requested.emit(online)

    def _apply_mode(self, online):
        if online:
            self._timer.stop()
        else:
            self._timer.start()
        self.mode_changed.emit(online)

    def _retry(self):
        """Runs once a minute while offline, looking for the database."""
        if not self._online:
            tasks.run_in_background(database.ping, self._found, parent=self)

    def _found(self, reachable):
        if reachable:
            self._set_mode(True)

    def _guarded(self, call, *args):
        """Run one database call, dropping to offline when the link is the problem."""
        try:
            return call(*args)
        except Exception as e:
            if not database.is_connection_error(e):
                raise
            self._set_mode(False)
            raise

    # -------------------- data access (call off the GUI thread) --------------------

    def fetch_employees(self):
        """(id, name) of the employees allowed at this station (bc_access + active)."""
        rows = self._guarded(database.fetch_all_employees)
        return [(row[0], row[1]) for row in rows
                if _to_bool(row[2]) and _active(row[3])]

    def fetch_work_orders(self):
        """(id, product_id, product_name) of the work orders still open."""
        return self._guarded(database.fetch_open_work_orders)

    def load_catalogs(self):
        """The model ids and the raw serial-rule rows a scanned code is checked against."""
        return {'models': self._guarded(database.fetch_known_models),
                'serial_rules': self._guarded(database.fetch_serial_rules)}

    def load_product_context(self, product_model_id):
        """The product's BOM lines, the component names, and its sub-assembly tree."""
        lines, names = self._guarded(database.fetch_product_bom, product_model_id)
        tree = self._guarded(database.fetch_subassembly_products, product_model_id)
        return {'lines': lines, 'names': names, 'tree': tree}

    def resolve_items(self, serials):
        """{serial: item id} for the serials already registered as items."""
        return self._guarded(database.fetch_item_ids, serials)

    def serial_in_use(self, product_serial):
        """True when an item already carries this serial."""
        return self._guarded(database.serial_in_use, product_serial)

    def item_exists(self, serial):
        """True when this serial is already an item (a battery or a sub-assembly)."""
        return self._guarded(database.item_exists, serial)

    def part_installed(self, serial):
        """True when this part is fitted in a unit right now."""
        return self._guarded(database.part_installed, serial)

    def save(self, employee_id, wo_id, product_model_id, product_serial, produced_time,
             components):
        return self._guarded(database.save_assembly, employee_id, wo_id, product_model_id,
                             product_serial, produced_time, components)
