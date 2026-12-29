"""Cell-by-cell test state machine.

Keeps the whole pass/fail decision free of Qt and of database access so it can be tested
on its own: feed a reading in, get back the actions the user interface has to carry out.
The operator-facing wording and colours live in tab_record.
"""

# Import libraries
from collections import namedtuple

import numpy as np

# Import local modules
from utils import MEASURE_INTERVAL

# The phase a reading can end in. tab_record turns each one into text and a colour.
PLACE_BATTERY = 'place_battery'
WAIT_BATTERY = 'wait_battery'
HOLDING = 'holding'
REMOVE_BATTERY = 'remove_battery'
OUT_OF_RANGE = 'out_of_range'
RANGE_OVER = 'range_over'

# Progress-bar states, matching the names tab_record maps to colours.
BAR_WAITING = 'waiting'
BAR_TESTING = 'testing'
BAR_PASS = 'pass'

# Actions returned by TestSession, applied by the caller in order:
#   Status        show this phase on the big status label
#   Progress      repaint one cell's progress bar
#   CellPassed    log that a cell was accepted, with its averages
#   TestFinished  every cell is done; the caller persists the result
Status = namedtuple('Status', 'phase cell_number total_cells held_seconds detail')
Progress = namedtuple('Progress', 'index state value')
CellPassed = namedtuple('CellPassed', 'cell_number total_cells avg_voltage avg_resistance')
TestFinished = namedtuple('TestFinished', 'voltage resistance')

# Which quantity went over its range limit, and by how much.
RangeOver = namedtuple('RangeOver', 'quantity spread limit')


def dispersion(values):
    """Return (max, min, mean, range) for one series of cell averages."""
    v_max = max(values)
    v_min = min(values)
    v_mean = np.mean(values).item()
    return v_max, v_min, v_mean, v_max - v_min


class TestSession:
    """
    Track one battery unit through its cells, one reading at a time.

    feed() is the only entry point while a test is running. start_cell() begins a cell and
    is used both when the test starts and after the operator removes a battery.
    """

    def __init__(self, product):
        """Start a session before its first cell, reading the limits from the product row."""

        # The product row loaded from the database: limits, duration, range thresholds.
        self.product = product
        self.total_cells = product['cell_count']

        # A zero duration would divide by zero in the progress calculation.
        self.duration = max(0.01, product['duration'])

        self.cell_index = 0
        self.held_seconds = 0.0
        self.waiting_for_removal = False
        self.finished = False

        # One average per completed cell. The range gate and the final statistics are both
        # computed from these, which is why they are kept as plain lists.
        self.voltage = []
        self.resistance = []

        # Samples of the hold in progress.
        self.voltage_within_duration = []
        self.resistance_within_duration = []

    # ------------------------------- decisions ------------------------------
    @staticmethod
    def is_no_battery(voltage, resistance):
        """
        True when the leads are reading an absent cell rather than a real one.
        """

        # Overflow values mean the instrument reports no connection at all.
        if abs(voltage) > 1e10 or abs(resistance) > 1e10:
            return True
        return abs(voltage) < 0.5 and abs(resistance) < 0.05

    def is_in_range(self, voltage, resistance):
        """
        True when both readings sit inside the product's per-cell limits.
        """

        limits = self.product
        return (limits['voltage_lower'] <= voltage <= limits['voltage_upper']
                and limits['resistance_lower'] <= resistance <= limits['resistance_upper'])

    def range_violation(self, avg_voltage, avg_resistance):
        """
        Return the RangeOver detail when the spread of the cell averages exceeds the
        product's range limits, or None while it is still acceptable.

        The cell in progress counts as one more data point, using its average over the
        samples held so far, so this runs on every reading. The first cell has no other
        point to spread against, and a limit of 0 means the limit is not configured.
        """
        if not self.voltage:
            return None

        v_values = self.voltage + [avg_voltage]
        r_values = self.resistance + [avg_resistance]
        checks = (
            ('Voltage', max(v_values) - min(v_values),
             self.product['voltage_range_threshold']),
            ('Resistance', max(r_values) - min(r_values),
             self.product['resistance_range_threshold']),
        )
        for quantity, spread, limit in checks:
            if limit and spread > limit:
                return RangeOver(quantity, spread, limit)
        return None

    # --------------------------------- input --------------------------------
    def start_cell(self):
        """
        Begin the next cell, or report the test as finished when they all are.
        """
        if self.cell_index >= self.total_cells:
            self.finished = True
            return [TestFinished(list(self.voltage), list(self.resistance))]

        self._reset_hold()
        return [
            Progress(self.cell_index, BAR_WAITING, 0),
            Status(PLACE_BATTERY, self.cell_index + 1, self.total_cells, 0.0, None),
        ]

    def feed(self, voltage, resistance):
        """
        Consume one reading and return the actions the user interface has to carry out.
        """
        if self.finished:
            return []

        # The cell just accepted is still connected; wait for the operator to take it off.
        if self.waiting_for_removal:
            if not self.is_no_battery(voltage, resistance):
                return [Status(REMOVE_BATTERY, self.cell_index, self.total_cells, 0.0, None)]
            self.waiting_for_removal = False
            return self.start_cell()

        if self.is_no_battery(voltage, resistance):
            self._reset_hold()
            return [Status(WAIT_BATTERY, self.cell_index + 1, self.total_cells, 0.0, None)]

        if not self.is_in_range(voltage, resistance):
            self._reset_hold()
            return [Status(OUT_OF_RANGE, self.cell_index + 1, self.total_cells, 0.0, None)]

        self.voltage_within_duration.append(voltage)
        self.resistance_within_duration.append(resistance)
        avg_voltage = np.mean(self.voltage_within_duration).item()
        avg_resistance = np.mean(self.resistance_within_duration).item()

        over = self.range_violation(avg_voltage, avg_resistance)
        if over is not None:
            self._reset_hold()
            return [Status(RANGE_OVER, self.cell_index + 1, self.total_cells, 0.0, over)]

        self.held_seconds += MEASURE_INTERVAL
        progress = min(100, int((self.held_seconds / self.duration) * 100))

        if self.held_seconds < self.duration:
            return [
                Progress(self.cell_index, BAR_TESTING, progress),
                Status(HOLDING, self.cell_index + 1, self.total_cells, self.held_seconds, None),
            ]

        # Held long enough: the average of the samples becomes this cell's result.
        cell_number = self.cell_index + 1
        self.voltage.append(avg_voltage)
        self.resistance.append(avg_resistance)
        self._reset_hold()
        self.cell_index += 1
        self.waiting_for_removal = True
        return [
            Progress(cell_number - 1, BAR_PASS, 100),
            CellPassed(cell_number, self.total_cells, avg_voltage, avg_resistance),
            Status(REMOVE_BATTERY, cell_number, self.total_cells, 0.0, None),
        ]

    # -------------------------------- internal ------------------------------
    def _reset_hold(self):
        """
        Drop the hold in progress: the timer and every sample accumulated for it.

        The samples have to go with the timer, otherwise a reading that interrupted the
        hold would stay in the average of the cell that eventually passes.
        """
        self.held_seconds = 0.0
        self.voltage_within_duration = []
        self.resistance_within_duration = []
