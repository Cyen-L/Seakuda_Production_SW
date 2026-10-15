"""Runs a station's HiPot program (its MANU steps) over the tester's serial link.

A run is programmed by the station, not read off the instrument: this module
switches the tester to MANU, writes the run's step, function and parameters into it
(hipot.manu_commands), starts it, reads the verdict and stops it. The sequence is
I/O bound and runs on a QThread, reporting through signals, so the GUI never
blocks. hipot.py owns the command vocabulary and the reply parser; this module
owns the port.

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
# 'The device does not recognize the command' (error 22) - is either a second program
# holding the port (the tester's own software, a terminal, another copy of this app) or
# the tester's own link giving up. The message says which command was being sent, so
# the phase it died in is visible, and what to try first.
PORT_ERROR_HINT = (' - the port refused a write; close any other program using it, then'
                   ' press Start again')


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

    # The tester's own terminal waits half a second between the MANU commands;
    # then how often the wait loops look at the stop flag and poll for a result.
    COMMAND_GAP_S = 0.5
    WAIT_TICK_S = 0.1
    POLL_INTERVAL_S = 0.5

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
        try:
            self.serial = serial.Serial(
                port=self.port, baudrate=self.baudrate, bytesize=8,
                parity=serial.PARITY_NONE, stopbits=1, timeout=self.timeout)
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

    # ------------------------------ the pass ------------------------------
    def _run_steps(self):
        """Run each step, stopping at the first failure."""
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
            for line in hipot.manu_commands(run):
                self._send(line)
                time.sleep(self.COMMAND_GAP_S)
            self._send(hipot.TEST_ON_COMMAND)
            time.sleep(self.COMMAND_GAP_S)
            measurement = self._await_result()
            self._safe_stop_command()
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

    def _wait_for_operator(self):
        """Block until the operator confirms (resume) or the pass is stopped."""
        while not self._stop and not self._resume.wait(self.WAIT_TICK_S):
            pass
        self._resume.clear()

    def _await_result(self):
        """Poll MEASure? until the tester reports a verdict, or the timeout runs out.

        The station does not know a run's duration - it is part of the program on the
        tester - so it asks repeatedly and stops at the first reply whose status is
        PASS/FAIL, which the tester gives once the run has finished. The last reply
        that carried a value or a verdict is kept, so a tester that never prints PASS
        still records a reading (which then counts as a fail - see verdict).

        A refused write here is not fatal. The timer is running on the tester either
        way - it started when TEST ON went out - so the pass waits for the verdict and
        asks again, which is what recovers a pass when the port only sulks while the
        tester is busy. A pass that never hears anything still fails, and says why.
        """
        deadline = time.monotonic() + self.result_timeout
        last = hipot.Measurement(None, None, None, None, None)
        refusal = None
        heard = False
        self._last_reply = ''
        while not self._stop and time.monotonic() < deadline:
            try:
                reply = self._ask(hipot.MEASURE_COMMAND)
            except Exception as e:
                if refusal is None:
                    refusal = e
                time.sleep(self.POLL_INTERVAL_S)
                continue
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
            # Nothing came back and the port was the reason: say so rather than
            # reporting a plain fail with no reading. (A pass that did hear a reading
            # keeps it, as ever: it is recorded, and fails on the missing verdict.)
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
        if self.serial and self.serial.is_open:
            try:
                self.serial.write(hipot.encode(hipot.STOP_COMMAND))
            except Exception:
                pass

    def _close(self):
        if self.serial and self.serial.is_open:
            try:
                self.serial.close()
            except Exception:
                pass
