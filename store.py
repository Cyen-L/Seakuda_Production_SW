# store.py
"""Routes data access to the database, or to local CSVs when it is unreachable."""
from PyQt5.QtCore import QObject, QTimer, pyqtSignal

import config
import database
import offline
import tasks


class DataStore(QObject):
    """
    Owns the Online/Offline mode and every database call.

    A degraded network can make a query take seconds, so none of these methods
    may run on the GUI thread: the window hands them to
    `tasks.run_in_background` instead. The only state they share is `_online`, a
    flag that is safe to set from another thread. The retry timer is driven from
    the GUI thread, which is why switching mode goes through a signal.
    """

    RETRY_INTERVAL_MS = 60_000

    mode_changed = pyqtSignal(bool)       # True = online
    sync_finished = pyqtSignal(int, str)  # (uploaded count, error message or "")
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
        """Runs on the GUI thread: start or stop the retry timer, then report."""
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
        if not self._online:
            tasks.run_in_background(database.ping, self._found, parent=self)

    def _found(self, reachable):
        if reachable:
            self._set_mode(True)

    def _sync(self):
        """Upload the queued offline rows now that the database is back."""
        tasks.run_in_background(offline.sync_pc_results, self._synced, parent=self)

    def _synced(self, outcome):
        uploaded, error = outcome
        if error is None:
            if uploaded:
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

    def unit_exists(self, battery_id):
        """Offline mode cannot verify the serial number, so it is accepted."""
        if not self._online:
            return True
        try:
            return database.check_unit_exists(battery_id)
        except Exception as e:
            if not database.is_connection_error(e):
                raise
            self._set_mode(False)
            return True

    def unit_product_ok(self, battery_id):
        """True when the unit's work order belongs to the expected product.
        Offline mode cannot verify it, so it is accepted."""
        if not self._online:
            return True
        try:
            return database.fetch_unit_product_id(battery_id) == config.EXPECTED_PRODUCT_ID
        except Exception as e:
            if not database.is_connection_error(e):
                raise
            self._set_mode(False)
            return True

    def unit_has_bs_result(self, battery_id):
        """Offline mode cannot verify the BS result, so it is accepted."""
        if not self._online:
            return True
        try:
            return database.check_unit_has_bs_result(battery_id)
        except Exception as e:
            if not database.is_connection_error(e):
                raise
            self._set_mode(False)
            return True

    def unit_passed(self, battery_id):
        if not self._online:
            return offline.has_passed(battery_id)
        try:
            return database.check_unit_passed(battery_id)
        except Exception as e:
            if not database.is_connection_error(e):
                raise
            self._set_mode(False)
            return offline.has_passed(battery_id)

    def check_units(self, battery_ids):
        """
        Check every serial number before a run starts.

        Returns None when all of them may run, or (reason, battery_id) for the
        first one that may not. `reason` is one of "not_found",
        "wrong_product", "no_bs_result" or "already_passed"; the caller turns it
        into the wording shown to the operator.
        """
        for battery_id in battery_ids:
            if not self.unit_exists(battery_id):
                return "not_found", battery_id
            if not self.unit_product_ok(battery_id):
                return "wrong_product", battery_id
            if not self.unit_has_bs_result(battery_id):
                return "no_bs_result", battery_id
            if self.unit_passed(battery_id):
                return "already_passed", battery_id
        return None

    def save_result(self, employee_id, battery_id, check_time, force_pass, image_bytes):
        """Write one pc_result row, queuing it locally when the database is down."""
        if self._online:
            try:
                database.save_result(employee_id, battery_id, check_time, force_pass, image_bytes)
            except Exception as e:
                if not database.is_connection_error(e):
                    raise
                self._set_mode(False)
            else:
                return
        offline.append_pc_result(employee_id, battery_id, check_time, force_pass, image_bytes)
