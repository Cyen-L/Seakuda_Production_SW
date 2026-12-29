"""Runs a station's HiPot program (its MANU steps) over the tester's serial link.

A run is programmed by the station, not read off the instrument: this module
switches the tester to MANU, writes the run's step, function and parameters into it
(hipot.manu_commands), starts it, reads the verdict and stops it. The sequence is
I/O bound and runs on a QThread, reporting through signals, so the GUI never
blocks. hipot.py owns the command vocabulary and the reply parser; this module
owns the port.

**The station lets the port go while a test is running.** Talking to the tester once
the high voltage is up is what breaks the link - writes come back refused (Windows
error 22, 'the device does not recognize the command') and the tester's answers go
missing - so a run is: take the port, programme the step, TEST ON, let the port go,
wait out the run (its programme says how long: hipot.test_seconds), take the port
again, ask MEASure?, stop the tester, let the port go. Confirmed by hand on
2026-10-15, and it is why the poll in tab_run must stand aside for a whole pass.

The tester's port is not configured either: `probe` (and, under it, `detect`) asks
every COM port for its identity (*IDN?) and the one that names the instrument is the
one used. The station runs that every few seconds while it is idle, so a tester that
is plugged in is picked up on its own, and one that is unplugged is noticed.

A run may ask for a setup change before it (the ground test measures the earth
path a second time through new leads). The thread then pauses and waits for the
operator to confirm: it emits `awaiting_setup_change` and blocks until the GUI
calls `resume` (or the pass is stopped).

A failing run stops the pass.
"""
import threading
import time
from collections import namedtuple

import serial
import serial.tools.list_ports
from PyQt5.QtCore import QThread, pyqtSignal

import hipot

# One finished run, ready to display and to store in hp_detail.
# kind: 'ACW'/'DCW'/'GB' as the tester reported it (falling back to the configured kind);
# step: the MANU step on the tester that ran; set_value: the applied voltage (kV) or
# current (A); high_limit: the limit the run was programmed with (mA or mΩ), from the
# programme - the tester does not echo it; measured: the leakage current (mA) or ground
# resistance (mΩ); test_time: the test/ramp time in seconds; passed: the tester's verdict.
StepOutcome = namedtuple('StepOutcome',
                         'kind step set_value high_limit measured test_time passed')


class InstrumentNotFound(Exception):
    """No COM port answered *IDN? with the instrument's identity."""


# A read or write the operating system refuses mid-pass - Windows answers that with
# 'The device does not recognize the command' (error 22), and a fresh open with
# 'Access is denied' (error 5) when the port is already held - means the link or the
# port is not usable right now. The listing says which command was being sent when a
# write died, so the phase is visible; the hint is the one thing always worth trying.
# (A write refused mid-pass is the high voltage upsetting the link - see _run_steps -
# while an open refused outright is another program holding the port.)
PORT_ERROR_HINT = (' - close any other program using the port, then press Start again')


def _port_hint(error):
    """The hint above, for the errors that came from the port rather than from us."""
    return PORT_ERROR_HINT if isinstance(error, (serial.SerialException, OSError)) else ''


def _identify(port, baudrate, timeout):
    """The *IDN? reply from one port, or '' when it stays silent or cannot open."""
    try:
        with serial.Serial(port=port, baudrate=baudrate, bytesize=8,
                           parity=serial.PARITY_NONE, stopbits=1,
                           timeout=timeout) as conn:
            conn.write(hipot.encode(hipot.IDENTITY_COMMAND))
            time.sleep(0.2)
            return conn.readline().decode('ascii', errors='replace').strip()
    except Exception:
        return ''


def _matches(reply, cfg):
    """True when an *IDN? reply names the instrument config.ini asks for."""
    return hipot.identity_matches(reply, cfg.get('idn_match') or hipot.DEFAULT_IDN_MATCH)


def probe(cfg, known_port=None):
    """Where the instrument is now and what it says it is, as (port, identity).

    The station calls this every few seconds, so it takes the cheap path first: when
    it already knows the port, that one port alone is asked *IDN? again and is kept if
    it still answers. Anything else - no port known yet, or a known port that stayed
    silent (unplugged, or moved to another port) - falls back to a full scan, `detect`.
    Raises InstrumentNotFound when nothing answers.
    """
    if known_port:
        reply = _identify(known_port, cfg['baudrate'], cfg['timeout'])
        if _matches(reply, cfg):
            return known_port, reply
    return detect(cfg)


def detect(cfg):
    """Find the instrument and return (port, identity).

    Every COM port is asked *IDN?; the first reply that names the instrument
    (hipot.identity_matches, over cfg['idn_match']) wins. cfg['port'] is only a
    hint - when set, that port is tried first so a station that knows it answers
    faster. Raises InstrumentNotFound, carrying a short report of each port.
    """
    preferred = (cfg.get('port') or '').strip()
    ports = [p.device for p in serial.tools.list_ports.comports()]
    if preferred in ports:
        ports.sort(key=lambda device: device != preferred)
    if not ports:
        raise InstrumentNotFound('no COM port found')

    tried = []
    for port in ports:
        reply = _identify(port, cfg['baudrate'], cfg['timeout'])
        if _matches(reply, cfg):
            return port, reply
        tried.append(f'{port}: {reply or "no reply"}')
    marker = cfg.get('idn_match') or hipot.DEFAULT_IDN_MATCH
    raise InstrumentNotFound(f'no instrument ({marker}) on: ' + '; '.join(tried))


class TestThread(QThread):
    """Runs a station's runs, in order, over the tester's serial port."""

    # (connected, message) - the port opened, then the tester's identity if it answers.
    connection_status = pyqtSignal(bool, str)
    # the pass paused for the operator to change the physical setup before this MANU step
    awaiting_setup_change = pyqtSignal(int)
    # a run began (its kind)
    step_started = pyqtSignal(str)
    # a run ended without the tester ever judging it (step, the last raw reply it sent).
    # Normally only the parsed values are kept, so a tester that never says PASS/FAIL
    # would otherwise be a wait and a quiet fail with nothing to look at.
    no_verdict = pyqtSignal(int, str)
    # a run finished (its StepOutcome)
    step_finished = pyqtSignal(object)
    # the pass ended: the list of StepOutcome it produced (shorter than wanted when one failed).
    # Named test_finished, not finished: QThread already has a `finished` signal.
    test_finished = pyqtSignal(object)
    error_occurred = pyqtSignal(str)

    # The gap between the commands that programme a step, then how often the wait loops
    # look at the stop flag, and how far apart the verdict polls are. Nothing is sent
    # while a test runs, so there is no poll interval for that.
    #
    # The gap is the bulk of a pass's own overhead (a run programmes eight or so
    # commands), and the tester takes 0.1 s happily - written back to back at that pace
    # by hand on 2026-10-15, repeatedly - so it is kept short.
    COMMAND_GAP_S = 0.1
    WAIT_TICK_S = 0.1
    POLL_INTERVAL_S = 0.5
    # Refused writes to put up with in a row while reading a verdict before giving up on
    # the link, then the cushion added to a run's own length (and the length used when
    # its programme does not say how long it takes). The cushion is deliberate: asking
    # while the test still has a moment to run would be writing during the high voltage,
    # which is the thing being avoided here.
    MAX_REFUSALS = 3
    TEST_MARGIN_S = 1.0
    DEFAULT_TEST_SECONDS = 5.0

    def __init__(self, port, baudrate, timeout, runs, result_timeout, parent=None):
        """runs: the station's Run(step, kind, setup_change) list, in order.
        result_timeout: seconds to wait for a run's result before giving up."""
        super().__init__(parent)
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.runs = list(runs)
        self.result_timeout = float(result_timeout)
        self.serial = None
        self._stop = False
        self._resume = threading.Event()
        self._last_reply = ''            # the tester's last answer, for a run it never judged

    # ------------------------------ lifecycle ------------------------------
    def run(self):
        """Worker thread body: open the port, identify the tester, run the pass, then
        stop the tester, close the port and report the outcomes (or the error)."""
        try:
            self._open()
        except Exception as e:
            self.connection_status.emit(False, str(e))
            self.error_occurred.emit(f'could not open {self.port}: {e}')
            return

        self.connection_status.emit(True, self.port)
        try:
            device = self._identify()
            if device:
                self.connection_status.emit(True, device)
            results = self._run_steps()
        except Exception as e:
            self.error_occurred.emit(f'{self.port}: {e}{_port_hint(e)}')
            self._safe_stop_command()
            self._close()
            return

        self._safe_stop_command()
        self._close()
        self.test_finished.emit(results)

    def stop(self):
        """Ask the pass to end. Only sets a flag - the worker thread is the one
        that touches the port, so nothing here may write to it."""
        self._stop = True

    def resume(self):
        """Let the pass continue past a setup-change pause (called by the GUI)."""
        self._resume.set()

    def _open(self):
        """Take the port. The pass takes it afresh for each run, and lets it go again.

        Any handle still held is let go first: the port is exclusive, so opening over
        an open handle fails with 'Access is denied' - and that is the station's own
        handle, not somebody else's.
        """
        self._close()
        self.serial = serial.Serial(
            port=self.port, baudrate=self.baudrate, bytesize=8,
            parity=serial.PARITY_NONE, stopbits=1, timeout=self.timeout)

    def _close(self):
        """Let the port go, if it is still held."""
        if self.serial is not None and self.serial.is_open:
            try:
                self.serial.close()
            except Exception:
                pass
        self.serial = None

    # ------------------------------ the pass ------------------------------
    def _run_steps(self):
        """Run each step, stopping at the first failure.

        Per run the station programmes the step, starts it, and then LETS THE PORT GO
        while the tester runs the test - taking it again only to read the verdict. The
        link does not survive being talked to while the high voltage is up: writes are
        refused from the moment the test starts (Windows error 22, 'the device does not
        recognize the command') and the tester's answers go missing. Confirmed by hand
        on 2026-10-15: programme - TEST ON - close the port - wait the test out -
        reopen - MEASure? reads the verdict every time.
        """
        results = []
        for run in self.runs:
            if self._stop:
                break
            if run.setup_change:
                self.awaiting_setup_change.emit(run.step)
                self._wait_for_operator()
                if self._stop:
                    break
            self.step_started.emit(run.kind)
            self._open()
            for line in hipot.manu_commands(run):
                self._send(line)
                time.sleep(self.COMMAND_GAP_S)
            self._send(hipot.TEST_ON_COMMAND)
            time.sleep(self.COMMAND_GAP_S)
            self._close()
            if not self._wait_out_the_test(run):
                # Stopped mid-test: come back long enough to stop the tester too.
                self._open()
                self._safe_stop_command()
                self._close()
                break
            self._open()
            measurement = self._await_result()
            self._safe_stop_command()
            self._close()
            if measurement.passed is None:
                self.no_verdict.emit(run.step, self._last_reply)
            # The reply names the function the tester ran; trust it over the config.
            kind = measurement.kind or run.kind
            outcome = StepOutcome(kind=kind,
                                  step=run.step,
                                  set_value=measurement.set_value,
                                  high_limit=hipot.high_limit(run.program),
                                  measured=measurement.measured,
                                  test_time=measurement.duration,
                                  passed=hipot.verdict(measurement.passed))
            results.append(outcome)
            self.step_finished.emit(outcome)
            if not outcome.passed:
                break
        return results

    def _wait_out_the_test(self, run):
        """Stay off the port while the tester runs this run's test. False when stopped.

        The length comes from the programme's own test time (hipot.test_seconds), which
        is why the station can leave the port alone and still know when to come back,
        plus TEST_MARGIN_S so the ask never lands while the test still has a moment to
        run. A programme that sets no test time gets DEFAULT_TEST_SECONDS and then
        relies on the verdict wait, the only thing left to go on.

        Stop is honoured here: the operator pressing it wakes this up rather than
        leaving them watching a test they wanted to abort.
        """
        seconds = hipot.test_seconds(run.program)
        seconds = (self.DEFAULT_TEST_SECONDS if seconds is None
                   else seconds + self.TEST_MARGIN_S)
        deadline = time.monotonic() + seconds
        while not self._stop and time.monotonic() < deadline:
            time.sleep(self.WAIT_TICK_S)
        return not self._stop

    def _wait_for_operator(self):
        """Block until the operator confirms (resume) or the pass is stopped."""
        while not self._stop and not self._resume.wait(self.WAIT_TICK_S):
            pass
        self._resume.clear()

    def _await_result(self):
        """Poll MEASure? for the verdict of a run that has just finished.

        This is asked after the test has been waited out (see _wait_out_the_test), on a
        port taken afresh, because the tester's answers do not survive being asked while
        the test runs. The tester keeps its verdict, so the first ask usually has it; the
        timeout is there for a run whose programme did not say how long it takes, and the
        last reply carrying a value is kept, so a tester that never prints PASS still
        records a reading (which then counts as a fail - see verdict).

        A refused write is put up with a few times - the link may still be settling -
        and a run that never hears anything at all fails saying the port was the reason,
        rather than reporting a plain fail with no reading.
        """
        deadline = time.monotonic() + self.result_timeout
        last = hipot.Measurement(None, None, None, None, None)
        refusal = None
        heard = False
        refusals = 0
        self._last_reply = ''
        while not self._stop and time.monotonic() < deadline:
            try:
                reply = self._ask(hipot.MEASURE_COMMAND)
            except Exception as e:
                refusals += 1
                if refusal is None:
                    refusal = e
                if refusals >= self.MAX_REFUSALS:
                    break
                time.sleep(self.POLL_INTERVAL_S)
                continue
            refusals = 0
            if reply:
                self._last_reply = reply
                measurement = hipot.parse_measure(reply)
                if measurement.measured is not None or measurement.passed is not None:
                    last = measurement
                    heard = True
                if measurement.passed is not None:
                    return measurement
            time.sleep(self.POLL_INTERVAL_S)
        if refusal is not None and not heard:
            raise refusal
        return last

    # ------------------------------ the port ------------------------------
    def _send(self, command):
        """Write one command, naming it if the operating system refuses the write.

        A refused write says nothing about where the pass had got to - 'WriteFile
        failed' could be any of a dozen lines - so the command goes into the message.
        """
        try:
            self.serial.write(hipot.encode(command))
        except Exception as e:
            raise serial.SerialException(f'{e} (while sending {command!r})') from None

    def _ask(self, command):
        """Write a query and read one line back; '' when the tester stays silent."""
        self._send(command)
        return self.serial.readline().decode('ascii', errors='replace').strip()

    def _identify(self):
        """The tester's identity string, best effort - a silent tester is not fatal."""
        for _ in range(3):
            try:
                reply = self._ask(hipot.IDENTITY_COMMAND)
            except Exception:
                return ''
            if reply:
                return reply
            time.sleep(self.WAIT_TICK_S)
        return ''

    def _safe_stop_command(self):
        """Send FUNCtion:TEST OFF if the port is open, swallowing any write failure."""
        if self.serial and self.serial.is_open:
            try:
                self.serial.write(hipot.encode(hipot.STOP_COMMAND))
            except Exception:
                pass

    def _close(self):
        """Let the port go if it is still held (the later definition in this class wins)."""
        if self.serial and self.serial.is_open:
            try:
                self.serial.close()
            except Exception:
                pass
