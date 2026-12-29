"""Owns the Online/Offline mode and every database call for the HiPot station.

Offline-first (see offline_store): reads fall back to the local cache, and a finished
pass is queued locally when the database is unreachable, then uploaded when it comes
back. The cache is refreshed and the queue drained on timers. Everything here runs
through ``tasks.run_in_background`` - a slow link must never block the GUI.
"""
from PyQt5.QtCore import QObject, QTimer, pyqtSignal

import tasks
from config import load_config
from offline_store import OfflineStore


class DataStore(QObject):
    """Qt-facing data layer: tracks Online/Offline mode, drives the cache refresh and
    queue flush timers, and runs every OfflineStore call on a background thread."""

    mode_changed = pyqtSignal(bool)          # True = online
    alert = pyqtSignal(str, str, str)        # category, event, details (permanent failures)

    # How often the reference cache is refreshed, and the upload queue drained.
    CACHE_REFRESH_MS = 5 * 60_000
    QUEUE_FLUSH_MS = 60_000

    def __init__(self, parent=None):
        """Create the offline store and the cache/queue timers (started by start())."""
        super().__init__(parent)
        self.store = OfflineStore(load_config())
        self._online = None
        self._cache_timer = QTimer(self)
        self._cache_timer.setInterval(self.CACHE_REFRESH_MS)
        self._cache_timer.timeout.connect(self.sync_cache)
        self._queue_timer = QTimer(self)
        self._queue_timer.setInterval(self.QUEUE_FLUSH_MS)
        self._queue_timer.timeout.connect(self.flush_queue)

    @property
    def online(self):
        """True once the last background database call reached the server."""
        return bool(self._online)

    def start(self):
        """Prime the cache and probe the database, so the window opens at once."""
        self._cache_timer.start()
        self._queue_timer.start()
        tasks.run_in_background(self.store.sync_cache, self._reported, parent=self)

    def shutdown(self):
        """Stop the timers and let a call that is still running finish."""
        self._cache_timer.stop()
        self._queue_timer.stop()
        tasks.wait_for_tasks(self)

    def sync_cache(self):
        """Refresh the offline cache from the database (background)."""
        tasks.run_in_background(self.store.sync_cache, self._reported, parent=self)

    def flush_queue(self):
        """Upload any locally buffered results (background)."""
        tasks.run_in_background(self.store.flush_queue, self._reported, parent=self)

    def _reported(self, reachable):
        """A background call returned: update the mode and surface permanent failures."""
        self._set_mode(bool(reachable))
        for detail in self.store.pop_alerts():
            self.alert.emit("Database", "Upload rejected", detail)

    def _set_mode(self, online):
        """Emit mode_changed only when the reachability state actually flipped."""
        if online != self._online:
            self._online = online
            self.mode_changed.emit(online)

    # -------------------- data access (call off the GUI thread) --------------------

    def fetch_employees(self):
        """(id, name) of the employees allowed at this station (hp_access + active)."""
        return self.store.load_employees()

    def load_catalogs(self):
        """The model ids and the serial rule a scanned code is checked against."""
        return {'models': self.store.known_models(),
                'serial_rules': self.store.serial_rules()}

    def product_exists(self, product_serial):
        """True/False, or None when offline and the product cache has not been filled."""
        return self.store.product_exists(product_serial)

    def save(self, employee_id, product_serial, produced_time, passed, steps):
        """Returns (mode, detail): mode is 'db' when saved, 'queue' when buffered locally."""
        return self.store.save_result(employee_id, product_serial, produced_time,
                                      passed, steps)
