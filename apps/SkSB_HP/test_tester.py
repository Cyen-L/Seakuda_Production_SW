"""Tests for the error a pass reports, with the serial port stubbed out.

No instrument and no Qt event loop: the worker thread is built but never started, and
`serial` is replaced by a port that refuses to write.

    python test_tester.py
"""
import os
import sys

sys.path.insert(0, os.getcwd())

import serial

import hipot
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


class _FlakyPort:
    """Refuses the first `refusals` writes, then answers with `reply`."""

    is_open = True

    def __init__(self, refusals, reply):
        self.refusals = refusals
        self.reply = reply
        self.writes = 0

    def write(self, data):
        self.writes += 1
        if self.writes <= self.refusals:
            raise serial.SerialException(REFUSED)

    def readline(self):
        return self.reply

    def close(self):
        pass


class _AnsweringPort:
    """Records the commands it is sent and answers every read with the same line."""

    is_open = True

    def __init__(self, reply):
        self.reply = reply
        self.sent = []

    def write(self, data):
        self.sent.append(data.decode('ascii').strip())

    def readline(self):
        return self.reply

    def close(self):
        pass


def _thread(serial_port, timeout=5.0, runs=()):
    thread = TestThread('COM3', 115200, 0.2, runs, timeout)
    thread.serial = serial_port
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
    message = _wrap(_thread(_RefusingPort()), 'MANU:DCW:RTIMe 1.0')
    assert 'MANU:DCW:RTIMe 1.0' in message
    assert REFUSED[:20] in message


def test_a_refused_write_stays_a_port_error():
    # run() appends PORT_ERROR_HINT to what the port refused, so what _send raises has
    # to stay recognisable as a port error for that to fire.
    thread = _thread(_RefusingPort())
    try:
        thread._send('FUNCtion:TEST ON')
    except Exception as problem:
        assert tester._port_hint(problem) == PORT_ERROR_HINT
    else:
        raise AssertionError('the write was not refused')


def test_a_query_is_counted_as_a_write_too():
    assert "'MEASure?'" in _wrap(_thread(_RefusingPort()), 'MEASure?')


# --- the result wait, where a refusal is survivable --------------------------

def test_a_port_that_sulks_then_answers_still_reads_the_verdict():
    # The tester's timer started when TEST ON went out, so a refused poll means the
    # question was lost, not the pass: keep asking and the verdict comes back.
    port = _FlakyPort(refusals=2, reply=b'ACW,PASS,1.500kV,0.005 mA ,T=002.0S\n')
    measurement = _thread(port, timeout=5.0)._await_result()
    assert measurement.passed is True and measurement.measured == 0.005


def test_a_port_that_never_answers_is_reported_as_the_reason():
    thread = _thread(_RefusingPort(), timeout=0.6)
    try:
        thread._await_result()
    except Exception as problem:
        assert "'MEASure?'" in str(problem)
    else:
        raise AssertionError('a dead port was reported as a verdict')


def test_a_reading_that_arrived_before_the_port_died_is_kept():
    # It has no verdict, so the step fails - but the reading is what gets recorded,
    # and losing it because the port died afterwards would lose the evidence.
    port = _FlakyPort(refusals=1, reply=b'ACW,RUNNING,1.500kV,0.017 mA,T=000.0S\n')
    measurement = _thread(port, timeout=1.2)._await_result()
    assert measurement.measured == 0.017 and measurement.passed is None


# --- a whole run, with a tester that answers but never judges ------------------

def test_a_run_the_tester_never_judged_is_recorded_with_its_last_reply():
    run = hipot.Run(step=1, kind='DCW', setup_change=False,
                    program=('MANU:DCW:VOLTage 2.200',))
    port = _AnsweringPort(b'DCW,RUNNING,2.200kV,0.019 mA,T=000.0S\n')
    thread = _thread(port, timeout=0.6, runs=(run,))
    seen = []
    thread.no_verdict.connect(lambda step, reply: seen.append((step, reply)))

    results = thread._run_steps()

    assert seen == [(1, 'DCW,RUNNING,2.200kV,0.019 mA,T=000.0S')]
    assert results[0].passed is False and results[0].measured == 0.019


def test_the_step_is_programmed_and_stopped_around_the_polling():
    run = hipot.Run(step=2, kind='GB', setup_change=False,
                    program=('MANU:GB:CURRent 30.00',))
    port = _AnsweringPort(b'GB,RUNNING,30.00A,050.2m ohm,T=000.0S\n')
    _thread(port, timeout=0.6, runs=(run,))._run_steps()

    assert port.sent[:3] == ['MAIN:FUNCtion MANU', 'MANU:STEP 2', 'MANU:EDIT:MODE GB']
    assert port.sent[3] == 'MANU:GB:CURRent 30.00'
    assert port.sent[4] == 'FUNCtion:TEST ON'
    assert set(port.sent[5:-1]) == {'MEASure?'}
    assert port.sent[-1] == 'FUNCtion:TEST OFF'      # the tester is always stopped


def test_the_hint_is_only_for_the_port_s_own_errors():
    # A bug of ours must not be dressed up as a port problem.
    assert tester._port_hint(serial.SerialException('boom')) == PORT_ERROR_HINT
    assert tester._port_hint(OSError('boom')) == PORT_ERROR_HINT
    assert tester._port_hint(ValueError('boom')) == ''


if __name__ == '__main__':
    test_a_refused_write_names_the_command_that_was_being_sent()
    test_a_refused_write_stays_a_port_error()
    test_a_query_is_counted_as_a_write_too()
    test_a_port_that_sulks_then_answers_still_reads_the_verdict()
    test_a_port_that_never_answers_is_reported_as_the_reason()
    test_a_reading_that_arrived_before_the_port_died_is_kept()
    test_a_run_the_tester_never_judged_is_recorded_with_its_last_reply()
    test_the_step_is_programmed_and_stopped_around_the_polling()
    test_the_hint_is_only_for_the_port_s_own_errors()
    print('ALL TESTS PASSED')
