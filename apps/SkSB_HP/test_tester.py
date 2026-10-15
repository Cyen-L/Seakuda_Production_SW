"""Tests for the error a pass reports, with the serial port stubbed out.

No instrument and no Qt event loop: the worker thread is built but never started, and
`serial` is replaced by a port that refuses to write.

    python test_tester.py
"""
import os
import sys

sys.path.insert(0, os.getcwd())

import serial

import tester
from tester import PORT_ERROR_HINT, TestThread

REFUSED = ("WriteFile failed (PermissionError(13, 'The device does not recognize the "
           "command.', None, 22))")


class _RefusingPort:
    """A port every write to which the operating system refuses."""

    is_open = True

    def write(self, data):
        raise serial.SerialException(REFUSED)

    def readline(self):
        return b''

    def close(self):
        pass


def _thread():
    thread = TestThread('COM3', 115200, 0.2, (), 1.0)
    thread.serial = _RefusingPort()
    return thread


def _wrap(thread, command):
    """What the caller would see when `command` cannot be written."""
    try:
        thread._send(command)
    except Exception as problem:
        return str(problem)
    raise AssertionError(f'writing {command!r} was not refused')


def test_a_refused_write_names_the_command_that_was_being_sent():
    # Without this the operator only sees 'WriteFile failed' and cannot tell whether the
    # pass died setting the step up, starting it, or reading the verdict back.
    message = _wrap(_thread(), 'MANU:DCW:RTIMe 1.0')
    assert 'MANU:DCW:RTIMe 1.0' in message
    assert REFUSED[:20] in message


def test_a_refused_write_stays_a_port_error():
    # run() appends PORT_ERROR_HINT to what the port refused, so what _send raises has
    # to stay recognisable as a port error for that to fire.
    thread = _thread()
    try:
        thread._send('FUNCtion:TEST ON')
    except Exception as problem:
        assert tester._port_hint(problem) == PORT_ERROR_HINT
    else:
        raise AssertionError('the write was not refused')


def test_a_query_is_counted_as_a_write_too():
    assert "'MEASure?'" in _wrap(_thread(), 'MEASure?')


def test_the_hint_is_only_for_the_port_s_own_errors():
    # A bug of ours must not be dressed up as a port problem.
    assert tester._port_hint(serial.SerialException('boom')) == PORT_ERROR_HINT
    assert tester._port_hint(OSError('boom')) == PORT_ERROR_HINT
    assert tester._port_hint(ValueError('boom')) == ''


if __name__ == '__main__':
    test_a_refused_write_names_the_command_that_was_being_sent()
    test_a_refused_write_stays_a_port_error()
    test_a_query_is_counted_as_a_write_too()
    test_the_hint_is_only_for_the_port_s_own_errors()
    print('ALL TESTS PASSED')
