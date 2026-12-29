# store.py
"""Owns the Online/Offline mode and every database call for the BC station.

The BC station has to reach the database to resolve a scanned code and to check it
against the work order's BOM, so there is no offline queue: a scan that needs the
database waits for it. While the link is down the Run tab parks - the unit in
progress is kept exactly as it is - and a probe every RETRY_INTERVAL_MS is what
notices the link coming back and starts the screen again. Everything here runs
through ``tasks.run_in_background`` - a slow link must never block the GUI.
"""
from PyQt5.QtCore import QObject, QTimer, pyqtSignal

import database
import tasks

_TRUE_VALUES = ("TRUE", "T", "1", "YES")


def _to_bool(value):
    """Read a database boolean flag from the text form the query may return."""
    return str(value or "").strip().upper() in _TRUE_VALUES


def _active(value):
    """An unreadable active flag counts as active (only an explicit FALSE disables)."""
    if value is None or str(value).strip() == "":
        return True
    return _to_bool(value)


class DataStore(QObject):
    """Holds Online/Offline mode, the retry probe and every database call of the station."""

    RETRY_INTERVAL_MS = 60_000

    mode_changed = pyqtSignal(bool)       # True = online
    _mode_requested = pyqtSignal(bool)    # internal: hands the switch to the GUI thread

    def __init__(self, parent=None):
        """Start offline; the first probe decides the real mode."""
        super().__init__(parent)
        self._online = False
        self._timer = QTimer(self)
        self._timer.setInterval(self.RETRY_INTERVAL_MS)
        self._timer.timeout.connect(self._retry)
        self._mode_requested.connect(self._apply_mode)

    @property
    def online(self):
        """True while the database is reachable."""
        return self._online

    def start(self):
        """Probe the database in the background, so the window opens at once."""
        tasks.run_in_background(database.ping, self._probed, parent=self)

    def shutdown(self):
        """Stop the retry timer and let a call that is still running finish."""
        self._timer.stop()
        tasks.wait_for_tasks(self)

    def _probed(self, reachable):
        """First probe finished: report the mode even when it is the initial offline one."""
        self._set_mode(reachable, force=True)

    def _set_mode(self, online, force=False):
        """May be called from any thread; _apply_mode owns everything else."""
        online = bool(online)
        if online == self._online and not force:
            return
        self._online = online
        self._mode_requested.emit(online)

    def _apply_mode(self, online):
        """Runs on the GUI thread: start or stop the retry timer, then announce the mode."""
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
        """A retry probe answered: go online only when it really reached the database."""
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
        """The model ids a scanned code is checked against. The serial shape is not here:
        it is a constant in shared/serials.py, read by the tab itself."""
        return {'models': self._guarded(database.fetch_known_models)}

    def load_product_context(self, product_model_id):
        """The product's BOM lines and the component names."""
        lines, names = self._guarded(database.fetch_product_bom, product_model_id)
        return {'lines': lines, 'names': names}

    def resolve_items(self, serials):
        """{serial: item id} for the serials already registered as items."""
        return self._guarded(database.fetch_item_ids, serials)

    def find_unit(self, product_serial):
        """The components already fitted in this unit, or None when it is not one."""
        return self._guarded(database.find_unit, product_serial)

    def component_status(self, serial):
        """(is this serial an item, is it fitted in a unit right now)."""
        return self._guarded(database.component_status, serial)

    def save(self, employee_id, wo_id, product_model_id, product_serial, produced_time,
             components):
        """Write the completed unit and its components in one transaction."""
        return self._guarded(database.save_assembly, employee_id, wo_id, product_model_id,
                             product_serial, produced_time, components)
