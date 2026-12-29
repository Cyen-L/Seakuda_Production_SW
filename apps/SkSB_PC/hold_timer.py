# hold_timer.py
"""Tracks how long a signal has stayed continuously true."""
import time


class HoldTimer:
    """Counts continuous OK time; any not-OK sample resets the count."""

    def __init__(self, hold_seconds, clock=time.monotonic):
        """`clock` is injectable so tests can drive the timer without sleeping."""
        self._hold_seconds = float(hold_seconds)
        self._clock = clock
        self._since = None

    @property
    def hold_seconds(self):
        """The configured continuous-OK duration in seconds."""
        return self._hold_seconds

    @property
    def elapsed(self):
        """Seconds the signal has been continuously OK (0 when it is not)."""
        if self._since is None:
            return 0.0
        return self._clock() - self._since

    def reset(self):
        """Forget the current hold so counting starts over."""
        self._since = None

    def update(self, is_ok):
        """Feed one sample. Returns True once the hold time has been reached."""
        if not is_ok:
            self._since = None
            return False
        now = self._clock()
        if self._since is None:
            self._since = now
        return (now - self._since) >= self._hold_seconds
