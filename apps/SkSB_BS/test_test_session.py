"""Tests for the cell-by-cell test state machine in test_session.py.

They run without Qt and without a database: feed a reading in, inspect the actions.

Run with:  python test_test_session.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_session import (TestSession, Status, Progress, CellPassed, TestFinished,
                          PLACE_BATTERY, WAIT_BATTERY, HOLDING, REMOVE_BATTERY,
                          OUT_OF_RANGE, RANGE_OVER, BAR_WAITING, BAR_TESTING, BAR_PASS,
                          dispersion)


def product(cell_count=2, duration=1.0, **overrides):
    """Return a product row shaped like the dict OfflineStore.load_product builds."""
    row = {
        'cell_count': cell_count,
        'duration': duration,
        'voltage_lower': 3.25, 'voltage_upper': 3.35,
        'resistance_lower': 0.014, 'resistance_upper': 0.016,
        'voltage_range_threshold': 0.05, 'resistance_range_threshold': 0.02,
    }
    row.update(overrides)
    return row


def statuses(actions):
    """Return the phases reported by a batch of actions."""
    return [action.phase for action in actions if isinstance(action, Status)]


def only(actions, kind):
    """Return the single action of the given type."""
    found = [action for action in actions if isinstance(action, kind)]
    assert len(found) == 1, 'expected one %s, got %s' % (kind.__name__, found)
    return found[0]


def hold(session, voltage, resistance):
    """Feed a whole in-range hold; at 0.5 s per sample a 1.0 s duration takes two."""
    actions = []
    for _ in range(2):
        actions.extend(session.feed(voltage, resistance))
    return actions


def test_start_cell_asks_for_the_battery():
    """A new cell opens with its bar waiting and the operator asked to place the battery."""
    session = TestSession(product())
    actions = session.start_cell()
    assert statuses(actions) == [PLACE_BATTERY]
    status = only(actions, Status)
    assert status.cell_number == 1 and status.total_cells == 2
    assert only(actions, Progress) == Progress(0, BAR_WAITING, 0)


def test_a_missing_battery_just_waits():
    """Readings with no battery connected keep the session waiting and accumulate nothing."""
    session = TestSession(product())
    session.start_cell()
    actions = session.feed(0.0, 0.0)
    assert statuses(actions) == [WAIT_BATTERY]
    assert session.held_seconds == 0.0
    assert session.voltage_within_duration == []


def test_the_hold_runs_then_passes():
    """In-range readings fill the hold timer, then pass the cell with the samples' average."""
    session = TestSession(product())
    session.start_cell()

    first = session.feed(3.30, 0.0150)
    assert statuses(first) == [HOLDING]
    assert only(first, Status).held_seconds == 0.5
    assert only(first, Progress) == Progress(0, BAR_TESTING, 50)

    second = session.feed(3.30, 0.0150)
    passed = only(second, CellPassed)
    assert passed.cell_number == 1 and passed.total_cells == 2
    assert abs(passed.avg_voltage - 3.30) < 1e-9
    assert abs(passed.avg_resistance - 0.0150) < 1e-9
    assert Progress(0, BAR_PASS, 100) in second
    assert statuses(second) == [REMOVE_BATTERY]
    assert session.cell_index == 1
    assert len(session.voltage) == 1 and abs(session.voltage[0] - 3.30) < 1e-9


def test_the_battery_must_come_off_before_the_next_cell():
    """A passed cell keeps asking for removal until the leads see no battery."""
    session = TestSession(product())
    session.start_cell()
    hold(session, 3.30, 0.0150)

    # Still connected, so the session keeps asking for it to be removed.
    assert statuses(session.feed(3.30, 0.0150)) == [REMOVE_BATTERY]

    actions = session.feed(0.0, 0.0)
    assert statuses(actions) == [PLACE_BATTERY]
    assert only(actions, Status).cell_number == 2


def test_the_last_cell_finishes_the_test():
    """Removing the battery after the last cell ends the test and freezes the session."""
    session = TestSession(product())
    session.start_cell()
    hold(session, 3.30, 0.0150)
    session.feed(0.0, 0.0)
    hold(session, 3.32, 0.0150)

    finished = only(session.feed(0.0, 0.0), TestFinished)
    assert len(finished.voltage) == 2 and len(finished.resistance) == 2
    assert session.finished is True
    # Nothing left to decide once the test is over.
    assert session.feed(3.30, 0.0150) == []


def test_out_of_range_drops_the_samples_of_the_interrupted_hold():
    """A reading outside the limits restarts the hold and discards its earlier samples."""
    session = TestSession(product(cell_count=1))
    session.start_cell()
    session.feed(3.30, 0.0150)                       # half a hold
    assert statuses(session.feed(3.40, 0.0150)) == [OUT_OF_RANGE]
    assert session.held_seconds == 0.0
    assert session.voltage_within_duration == []

    session.feed(3.31, 0.0150)
    passed = only(session.feed(3.31, 0.0150), CellPassed)
    # The 3.30 sample from before the interruption must not be in the average.
    assert abs(passed.avg_voltage - 3.31) < 1e-9


def test_the_range_gate_blocks_a_cell_that_breaks_the_spread():
    """A cell whose average widens the pack spread past the limit is refused."""
    session = TestSession(product())
    session.start_cell()
    hold(session, 3.26, 0.0150)
    session.feed(0.0, 0.0)                           # start cell 2

    actions = session.feed(3.33, 0.0150)             # 3.33 - 3.26 = 0.07 > 0.05
    assert statuses(actions) == [RANGE_OVER]
    detail = only(actions, Status).detail
    assert detail.quantity == 'Voltage'
    assert abs(detail.spread - 0.07) < 1e-9 and abs(detail.limit - 0.05) < 1e-9
    assert session.held_seconds == 0.0

    # The spread is set by the cells already accepted, so re-measuring cannot clear it.
    for _ in range(6):
        assert statuses(session.feed(3.33, 0.0150)) == [RANGE_OVER]
    assert session.cell_index == 1
    assert len(session.voltage) == 1


def test_the_range_gate_has_nothing_to_compare_on_the_first_cell():
    """The spread gate is skipped while there is only the cell in progress."""
    session = TestSession(product())
    session.start_cell()
    # One point has no spread, however close to the limit it reads.
    assert statuses(session.feed(3.3499, 0.0150)) == [HOLDING]


def test_the_resistance_spread_is_gated_as_well():
    """The spread gate covers resistance, not just voltage."""
    session = TestSession(product(resistance_range_threshold=0.001))
    session.start_cell()
    hold(session, 3.30, 0.0140)
    session.feed(0.0, 0.0)
    detail = only(session.feed(3.30, 0.0160), Status).detail   # 0.002 > 0.001
    assert detail.quantity == 'Resistance'


def test_a_zero_range_limit_means_not_configured():
    """A threshold of 0 disables its spread check."""
    session = TestSession(product(voltage_range_threshold=0, resistance_range_threshold=0))
    session.start_cell()
    hold(session, 3.26, 0.0150)
    session.feed(0.0, 0.0)
    assert only(hold(session, 3.33, 0.0150), CellPassed).cell_number == 2


def test_detecting_an_absent_battery():
    """Open leads read as overflow or near-zero on both channels."""
    assert TestSession.is_no_battery(0.0, 0.0) is True
    assert TestSession.is_no_battery(1e11, 0.0) is True
    assert TestSession.is_no_battery(0.0, 1e11) is True
    assert TestSession.is_no_battery(3.30, 0.0150) is False


def test_a_zero_duration_cannot_divide_by_zero():
    """A configured duration of 0 is clamped so the progress ratio stays valid."""
    session = TestSession(product(duration=0.0))
    session.start_cell()
    # A zero duration is clamped to 0.01 s, so the first sample already completes the hold.
    assert only(session.feed(3.30, 0.0150), CellPassed).cell_number == 1


def test_dispersion():
    """dispersion() returns max, min, mean and the max-min range; one value has range 0."""
    v_max, v_min, v_mean, v_range = dispersion([3.70, 3.70, 3.75])
    assert v_max == 3.75 and v_min == 3.70
    assert abs(v_mean - 3.7166666666666667) < 1e-9
    assert abs(v_range - 0.05) < 1e-9
    assert dispersion([3.7])[3] == 0


if __name__ == '__main__':
    test_start_cell_asks_for_the_battery()
    test_a_missing_battery_just_waits()
    test_the_hold_runs_then_passes()
    test_the_battery_must_come_off_before_the_next_cell()
    test_the_last_cell_finishes_the_test()
    test_out_of_range_drops_the_samples_of_the_interrupted_hold()
    test_the_range_gate_blocks_a_cell_that_breaks_the_spread()
    test_the_range_gate_has_nothing_to_compare_on_the_first_cell()
    test_the_resistance_spread_is_gated_as_well()
    test_a_zero_range_limit_means_not_configured()
    test_detecting_an_absent_battery()
    test_a_zero_duration_cannot_divide_by_zero()
    test_dispersion()
    print('ALL TESTS PASSED')
