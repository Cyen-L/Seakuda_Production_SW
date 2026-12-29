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
        """True while the database is treated as reachable."""
        return self._online

    def start(self):
        """Probe the database in the background, so the window opens at once."""
        tasks.run_in_background(database.ping, self._probed, parent=self)

    def shutdown(self):
        """Stop the retry timer and let a call that is still running finish."""
        self._timer.stop()
        tasks.wait_for_tasks(self)

    def _probed(self, reachable):
        """Initial database probe result: always report it, even if offline was the default."""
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
        """Retry probe result: switch back to online as soon as the database answers."""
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
        and cached to employee.csv; offline the cache is used. Only employees
        with pc_access and active set may run the polarity check.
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
                return [(row[0], row[1]) for row in rows if self._allowed(row)]
        return offline.active_employees()

    @staticmethod
    def _allowed(row):
        """True when an employee row from the database may run the check."""
        return offline.is_true(row[3]) and offline.is_active(row[5])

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

    def unit_work_order_problem(self, battery_id):
        """
        None when the unit's work order may run the polarity check, else the
        reason why it may not: "wrong_product", "no_battery_product",
        "wrong_status" or "wrong_cell_count".

        The product's battery model has to be the expected one, the work order's product
        has to be built from a battery at all, that work order has to be in the expected
        state, and the cell count has to match the pattern the detector checks against.
        Offline mode cannot verify any of it, so it accepts.
        """
        if not self._online:
            return None
        try:
            row = database.fetch_unit_work_order(battery_id)
        except Exception as e:
            if not database.is_connection_error(e):
                raise
            self._set_mode(False)
            return None

        if row is None:
            model_id, status, cell_count, has_battery = None, None, None, False
        else:
            model_id, _name, status, cell_count, has_battery = row
        # Compared by id: the catalogue's name for this battery could be edited without
        # anyone realising this station keys on it.
        if model_id != config.EXPECTED_BATTERY_MODEL_ID:
            return "wrong_product"
        if not has_battery:
            return "no_battery_product"
        if status != config.EXPECTED_WORK_ORDER_STATUS:
            return "wrong_status"
        if cell_count != config.EXPECTED_CELL_COUNT:
            return "wrong_cell_count"
        return None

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
        """True when the serial already has a pc_result row (online) or a queued one (offline)."""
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
        "wrong_product", "no_battery_product", "wrong_status", "wrong_cell_count",
        "no_bs_result" or "already_passed"; the caller turns it into the wording shown
        to the operator.
        """
        for battery_id in battery_ids:
            if not self.unit_exists(battery_id):
                return "not_found", battery_id
            problem = self.unit_work_order_problem(battery_id)
            if problem is not None:
                return problem, battery_id
            if not self.unit_has_bs_result(battery_id):
                return "no_bs_result", battery_id
            if self.unit_passed(battery_id):
                return "already_passed", battery_id
        return None

    def save_result(self, employee_id, battery_id, check_time, force_pass, image_bytes):
        """Write one pc_result row, queuing it locally when the database is down."""
        # Read once, so the row and its queued copy name the same revision.
        revision_ver = config.revision()
        if self._online:
            try:
                database.save_result(employee_id, battery_id, check_time, force_pass,
                                     image_bytes, revision_ver)
            except Exception as e:
                if not database.is_connection_error(e):
                    raise
                self._set_mode(False)
            else:
                return
        offline.append_pc_result(employee_id, battery_id, check_time, force_pass,
                                 image_bytes, revision_ver)
