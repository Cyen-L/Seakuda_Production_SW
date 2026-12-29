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


class _FakeSerialModule:
    """Stands in for pyserial: ports record what is done to them, replies come from a
    script, and a second handle on the same port is refused.

    The refusal is the point: a real COM port is exclusive, so a pass that opens
    without letting go first fails with 'Access is denied' - which is exactly how the
    station found that out (2026-10-15). Keeping the stand-in strict means the tests
    catch that mistake instead of the shop floor.
    """

    PARITY_NONE = 'N'
    SerialException = serial.SerialException

    def __init__(self, replies):
        self.events = []                      # ('open', port) / ('send', cmd) / ('close',)
        self.replies = list(replies)
        self.handles = 0                      # how many are open right now

    def Serial(self, **kwargs):
        events, replies = self.events, self.replies
        port = kwargs.get('port')
        if self.handles:
            raise serial.SerialException(
                f"could not open port '{port}': "
                "PermissionError(13, 'Access is denied.', None, 5)")
        self.handles += 1
        events.append(('open', port))
        module = self

        class _Port:
            is_open = True

            def write(self, data):
                events.append(('send', data.decode('ascii').strip()))

            def readline(self):
                return replies.pop(0) if replies else b''

            def close(self):
                self.is_open = False
                module.handles -= 1
                events.append(('close',))

        return _Port()


def _with_fake_serial(fake, work):
    """Run `work()` with pyserial replaced, so no real port is ever opened."""
    real = tester.serial
    tester.serial = fake
    try:
        return work()
    finally:
        tester.serial = real


def _sends(fake):
    """The commands the fake port recorded as sent, in order (queries included)."""
    return [event[1] for event in fake.events if event[0] == 'send']


def _thread(serial_port, timeout=5.0, runs=()):
    """A TestThread wired to the given port stand-in; never started as a real thread."""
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
    """Queries go through _send as well, so a refused query names the command too."""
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
                    program=('MANU:DCW:VOLTage 2.200', 'MANU:DCW:TTIMe 0.1'))
    fake = _FakeSerialModule([b'DCW,RUNNING,2.200kV,0.019 mA,T=000.0S\n'])
    seen = []

    def work():
        thread = TestThread('COM3', 115200, 0.2, (run,), 0.6)
        thread.no_verdict.connect(lambda step, reply: seen.append((step, reply)))
        return thread._run_steps()

    results = _with_fake_serial(fake, work)

    assert seen == [(1, 'DCW,RUNNING,2.200kV,0.019 mA,T=000.0S')]
    assert results[0].passed is False and results[0].measured == 0.019


def test_the_port_is_let_go_while_the_test_runs_and_taken_again_for_the_verdict():
    # The heart of it: talking to the tester while the high voltage is up is what
    # breaks the link, so nothing may be sent between TEST ON and the test being over.
    run = hipot.Run(step=2, kind='GB', setup_change=False,
                    program=('MANU:GB:CURRent 30.00', 'MANU:GB:TTIMe 0.1',
                             'MANU:GB:RTIMe 0.1'))
    fake = _FakeSerialModule([b'GB,PASS,30.00A,050.2m ohm,T=001.0S\n'])

    results = _with_fake_serial(
        fake, lambda: TestThread('COM3', 115200, 0.2, (run,), 2.0)._run_steps())

    events = fake.events
    assert results[0].passed is True
    assert _sends(fake) == ['MAIN:FUNCtion MANU', 'MANU:STEP 2', 'MANU:EDIT:MODE GB',
                            'MANU:GB:CURRent 30.00', 'MANU:GB:TTIMe 0.1',
                            'MANU:GB:RTIMe 0.1', 'FUNCtion:TEST ON', 'MEASure?',
                            'FUNCtion:TEST OFF']
    assert _quiet_while_the_test_ran(events), 'the tester was asked while the test ran'
    assert events[-1] == ('close',), 'the port was not let go at the end'


def _quiet_while_the_test_ran(events):
    """True when the port was let go after TEST ON and taken again before MEASure?."""
    started = events.index(('send', 'FUNCtion:TEST ON'))
    let_go = next(i for i in range(started, len(events)) if events[i][0] == 'close')
    asks = [i for i, event in enumerate(events) if event == ('send', 'MEASure?')]
    return bool(asks) and min(asks) > let_go


def test_the_tester_is_stopped_before_the_port_is_let_go():
    run = hipot.Run(step=1, kind='ACW', setup_change=False,
                    program=('MANU:ACW:TTIMe 0.1',))
    fake = _FakeSerialModule([b'ACW,PASS,1.500kV,0.005 mA ,T=002.0S\n'])
    _with_fake_serial(
        fake, lambda: TestThread('COM3', 115200, 0.2, (run,), 2.0)._run_steps())
    assert _sends(fake)[-1] == 'FUNCtion:TEST OFF'


def test_each_run_takes_the_port_afresh():
    # The ground station runs the same step twice: each run programmes, tests and reads
    # on its own handle, which is what letting the port go during a test needs.
    # (Both runs here are without the setup change: that one waits for the operator.)
    runs = (hipot.Run(step=2, kind='GB', setup_change=False,
                      program=('MANU:GB:TTIMe 0.1',)),
            hipot.Run(step=2, kind='GB', setup_change=False,
                      program=('MANU:GB:TTIMe 0.1',)))
    fake = _FakeSerialModule([b'GB,PASS,30.00A,050.2m ohm,T=001.0S\n',
                              b'GB,PASS,30.00A,050.2m ohm,T=001.0S\n'])
    results = _with_fake_serial(
        fake, lambda: TestThread('COM3', 115200, 0.2, runs, 2.0)._run_steps())
    opens = [i for i, event in enumerate(fake.events) if event[0] == 'open']
    assert len(results) == 2 and len(opens) == 4      # two runs: programme, read
    assert _sends(fake).count('FUNCtion:TEST ON') == 2


def test_a_whole_pass_never_holds_two_handles_on_the_port():
    # A pass identifies the tester and then takes the port again for each run. Opening
    # without letting go in between is what 'Access is denied' was telling us, so this
    # runs the whole worker body - the stand-in refuses a second handle outright.
    run = hipot.Run(step=1, kind='ACW', setup_change=False,
                    program=('MANU:ACW:TTIMe 0.1',))
    fake = _FakeSerialModule([b'GW INSTEK,GPT-9804,GEV926305,V3.07\n',
                              b'ACW,PASS,1.500kV,0.005 mA ,T=002.0S\n'])
    connected = []
    finished = []

    def work():
        thread = TestThread('COM3', 115200, 0.2, (run,), 2.0)
        thread.connection_status.connect(lambda ok, message: connected.append(message))
        thread.test_finished.connect(finished.append)
        thread.run()                          # the whole worker body, in this thread

    _with_fake_serial(fake, work)

    assert finished and [step.passed for step in finished[0]] == [True]
    assert 'GPT-9804' in ' '.join(connected)
    opens = [event for event in fake.events if event[0] == 'open']
    assert len(opens) == 3, 'identify, the run, the read-back'     # never two at once
    assert fake.handles == 0, 'the port was left open'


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
    test_the_port_is_let_go_while_the_test_runs_and_taken_again_for_the_verdict()
    test_the_tester_is_stopped_before_the_port_is_let_go()
    test_each_run_takes_the_port_afresh()
    test_a_whole_pass_never_holds_two_handles_on_the_port()
    test_the_hint_is_only_for_the_port_s_own_errors()
    print('ALL TESTS PASSED')
