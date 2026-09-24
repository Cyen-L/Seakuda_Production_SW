# store.py
"""Routes data access to the database, or to local CSVs when it is unreachable."""
from PyQt5.QtCore import QObject, QTimer, pyqtSignal

import config
import database
import offline


class DataStore(QObject):
    """
    Owns the Online/Offline mode. While offline it retries the database every
    minute and, once it is reachable again, uploads the queued pc_result rows.
    """

    RETRY_INTERVAL_MS = 60_000

    mode_changed = pyqtSignal(bool)      # True = online
    sync_finished = pyqtSignal(int, str)  # (uploaded count, error message or "")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._online = False
        self._timer = QTimer(self)
        self._timer.setInterval(self.RETRY_INTERVAL_MS)
        self._timer.timeout.connect(self._retry)

    @property
    def online(self):
        return self._online

    def start(self):
        """Probe the database once and set the initial mode."""
        self._set_mode(database.ping(), force=True)

    def shutdown(self):
        self._timer.stop()

    def _set_mode(self, online, force=False):
        online = bool(online)
        if online == self._online and not force:
            return
        self._online = online
        if online:
            self._timer.stop()
        else:
            self._timer.start()
        self.mode_changed.emit(online)
        # A handler may have flipped the mode back (e.g. a failed query).
        if online and self._online:
            self._sync()

    def _retry(self):
        """Runs once a minute while offline, looking for the database."""
        if not self._online and database.ping():
            self._set_mode(True)

    def _sync(self):
        """Upload queued offline rows after regaining the database."""
        if not offline.has_pending_pc_results():
            return
        uploaded, error = offline.sync_pc_results()
        if error is None:
            self.sync_finished.emit(uploaded, "")
            return
        self.sync_finished.emit(uploaded, str(error))
        if database.is_connection_error(error):
            self._set_mode(False)

    # -------------------- data access --------------------

    def fetch_employees(self):
        """
        (id, name) list for the dropdown. Online the full employee table is read
        and cached to employee.csv; offline the cache is used.
        """
        if self._online:
            try:
                rows = database.fetch_all_employees()
            except Exception as e:
                if not database.is_connection_error(e):
                    raise
                self._set_mode(False)
            else:
                offline.save_employees(rows)
                return [(row[0], row[1]) for row in rows if offline.is_true(row[3])]
        return offline.active_employees()

    def unit_exists(self, unit_id):
        """Offline mode cannot verify the serial number, so it is accepted."""
        if not self._online:
            return True
        try:
            return database.check_unit_exists(unit_id)
        except Exception as e:
            if not database.is_connection_error(e):
                raise
            self._set_mode(False)
            return True

    def unit_product_ok(self, unit_id):
        """True when the unit's work order belongs to the expected product.
        Offline mode cannot verify it, so it is accepted."""
        if not self._online:
            return True
        try:
            return database.fetch_unit_product_id(unit_id) == config.EXPECTED_PRODUCT_ID
        except Exception as e:
            if not database.is_connection_error(e):
                raise
            self._set_mode(False)
            return True

    def unit_has_bs_result(self, unit_id):
        """Offline mode cannot verify the BS result, so it is accepted."""
        if not self._online:
            return True
        try:
            return database.check_unit_has_bs_result(unit_id)
        except Exception as e:
            if not database.is_connection_error(e):
                raise
            self._set_mode(False)
            return True

    def unit_passed(self, unit_id):
        if not self._online:
            return offline.has_passed(unit_id)
        try:
            return database.check_unit_passed(unit_id)
        except Exception as e:
            if not database.is_connection_error(e):
                raise
            self._set_mode(False)
            return offline.has_passed(unit_id)

    def save_result(self, employee_id, unit_id, check_time, force_pass, image_bytes):
        """Write one pc_result row, queuing it locally when the database is down."""
        if self._online:
            try:
                database.save_result(employee_id, unit_id, check_time, force_pass, image_bytes)
            except Exception as e:
                if not database.is_connection_error(e):
                    raise
                self._set_mode(False)
            else:
                return
        offline.append_pc_result(employee_id, unit_id, check_time, force_pass, image_bytes)
