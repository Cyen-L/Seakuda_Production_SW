"""The HiPot tester's command vocabulary, the station programs and the reply parser.

Pure logic - no Qt and no serial port - so the command sequence and the reply
parser can be tested on their own (see test_hipot.py). tester.py does the I/O and
calls in here.

The tester is a GPT-9800-series safety analyser (or a clone of it) driven over
SCPI. The station programmes each step itself: it switches the tester to MANU,
selects the step, writes that step's function, applied voltage/current, high limit
and test time into it (STEP_SETTINGS), then starts it and reads the verdict. It
does not rely on what happens to be stored on the instrument.

This one application is used at two stations; config.ini picks which:

  hipot   one MANU step: AC withstand, 1.500 kV for 2.0 s
  ground  the same MANU step twice (ground bond, 30.00 A for 1.0 s), with the
          operator changing the physical setup (the leads) in between - hence the
          setup_change flag.

Two kinds of step are recorded, so a result can be labelled:

  ACW  AC withstand - a high AC voltage across the insulation; leakage current.
  GB   ground bond  - a high current through the earth path; ground resistance.
"""
import re
from collections import namedtuple

# How a command line ends. The tester's terminal uses LF; keeping it in one place
# makes a tester that wants CRLF a one-line change.
LINE_TERMINATOR = '\n'

# The two kinds of step, exactly as hp_detail.test_kind stores them.
ACW = 'ACW'
GB = 'GB'
KINDS = (ACW, GB)

# The SCPI lines this station sends. It programmes the parameters itself, so what a
# pass applies is written down here rather than left to the instrument's memory.
IDENTITY_COMMAND = '*IDN?'
MANU_MODE_COMMAND = 'MAIN:FUNCtion MANU'
MANU_EDIT_COMMAND = 'MANU:EDIT:MODE'
TEST_ON_COMMAND = 'FUNCtion:TEST ON'
MEASURE_COMMAND = 'MEASure?'
STOP_COMMAND = 'FUNCtion:TEST OFF'

# What each kind of step is programmed with, in the order it is sent, after the mode
# line (MANU:EDIT:MODE <kind>). The values are the test's own parameters, and the
# station owns them:
#
#   ACW  1.500 kV applied, leakage current limited to 9.00 mA, for 2.0 s
#   GB   30.00 A through the earth path, resistance limited to 100.0 mΩ, for 1.0 s
STEP_SETTINGS = {
    ACW: ('MANU:ACW:VOLTage 1.500', 'MANU:ACW:CHISet 9.00', 'MANU:ACW:TTIMe 2.0'),
    GB: ('MANU:GB:CURRent 30.00', 'MANU:GB:RHISet 100.0', 'MANU:GB:TTIMe 1.0'),
}

# The identity substring that names the instrument this station drives: *IDN? on
# a GW Instek GPT-9804 answers something like 'GW INSTEK,GPT-9804,XXXX,V1.00', so
# the model tag is what the port scan looks for. config.ini may override it.
DEFAULT_IDN_MATCH = 'GPT-9804'


def identity_matches(reply, marker=DEFAULT_IDN_MATCH):
    """True when an *IDN? reply names the instrument we drive.

    Case-insensitive substring test, so a reply that carries extra fields
    ('GW INSTEK,GPT-9804,...') still matches on the model tag alone.
    """
    return bool(reply) and marker.lower() in reply.lower()


# --- the station programs --------------------------------------------------

# One run at a station: select MANU step `step`, programme it as `kind` with
# STEP_SETTINGS, start it, read its verdict. setup_change=True asks the operator to
# change the physical setup before this run (the ground test measures the earth path
# a second time through new leads).
Run = namedtuple('Run', 'step kind setup_change')

STATIONS = ('hipot', 'ground')

STATION_PROGRAMS = {
    'hipot': (Run(step=1, kind=ACW, setup_change=False),),
    'ground': (Run(step=2, kind=GB, setup_change=False),
               Run(step=2, kind=GB, setup_change=True)),
}


def station_program(station):
    """The runs a station makes, in order. Raises ValueError for an unknown name.

    The runs are what STATION_PROGRAMS holds: which MANU step to use, what it is
    programmed as, and whether it waits for a setup change. config.ini's [test]
    station picks one.
    """
    name = (station or '').strip().lower()
    if name not in STATION_PROGRAMS:
        raise ValueError(f'unknown station {station!r}; use one of {", ".join(STATIONS)}')
    return STATION_PROGRAMS[name]


def manu_commands(run):
    """The SCPI lines that select one MANU step, and programme it.

    Switch to MANU, select the step, then write the function and its parameters into
    it, so the pass applies what STEP_SETTINGS says instead of whatever the
    instrument happens to hold. The mode line carries the run's kind, so the tester
    runs the function the result will be labelled with. Starting the test is a
    separate command (TEST_ON_COMMAND).
    """
    return [MANU_MODE_COMMAND,
            f'MANU:STEP {int(run.step)}',
            f'{MANU_EDIT_COMMAND} {run.kind}',
            *STEP_SETTINGS[run.kind]]


def encode(line):
    """One SCPI line as the bytes to write, terminator included."""
    return (line + LINE_TERMINATOR).encode('ascii')


# --- reading the answer ----------------------------------------------------

# Any number, including scientific notation (the tester prints small currents as
# e.g. 1.234E-03).
_NUMBER = re.compile(r'[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?')

# The verdict words, matched as whole fields - never as substrings: 'RUNNING' must
# not read as NG, and 'T=002.0S' must not read as anything at all.
_PASS_WORDS = ('PASS', 'OK')
_FAIL_WORDS = ('FAIL', 'NG', 'ERROR')

# One MEASure? reply. `kind` is the function the tester ran (ACW/GB), `passed` its
# judgement, `set_value` the applied test voltage (kV) or current (A), `measured`
# the leakage current (mA) or ground resistance (mΩ), `duration` the test (T=) or
# ramp (R=) time in seconds. A field the reply did not carry is None.
Measurement = namedtuple('Measurement', 'kind passed set_value measured duration')


def _number(field):
    """The first number in a field ('1.500kV', '050.2m ohm', 'T=002.0S'), or None."""
    match = _NUMBER.search(field or '')
    return float(match.group()) if match else None


def parse_measure(reply):
    """A Measurement from one MEASure? reply.

    The tester's format (GPT-9800 manual) is five comma-separated fields:

        <function>, <judgment/status>, <test voltage/current>, <measured>, <time>

        'ACW,PASS,1.500kV,0.005 mA ,T=002.0S'  -> ACW, pass, 1.500 kV, 0.005 mA, 2.0 s
        'GB,PASS,30.00A,050.2m ohm,T=001.0S'   -> GB,  pass, 30.00 A,  50.2 mΩ,  1.0 s
        'ACW,FAIL,1.500kV,0.010 mA ,R=000.5S'  -> ACW, fail, 1.500 kV, 0.010 mA, 0.5 s

    The measured value is the FOURTH field - the third is the setpoint the tester
    applied - so this reads by position, not by "the first number", which would
    mistake the voltage for the reading. The status is matched as a whole field, so
    an in-progress word a firmware might print ('RUNNING') is not read as NG.

    A reply shorter than four fields is still read: the loose '<value>,<status>'
    form falls back to the first number as the measurement, so a firmware that
    omits the trailing fields works too.
    """
    text = (reply or '').strip()
    if not text:
        return Measurement(None, None, None, None, None)

    fields = [field.strip() for field in text.split(',')]

    first = fields[0].upper()
    kind = first if first in KINDS else None

    passed = None
    for field in fields:
        word = field.upper()
        if word in _PASS_WORDS:
            passed = True
            break
        if word in _FAIL_WORDS:
            passed = False
            break

    set_value = measured = duration = None
    if len(fields) >= 4:
        # The documented layout: field 3 is the setpoint, field 4 the measurement.
        set_value = _number(fields[2])
        measured = _number(fields[3])
        if len(fields) >= 5:
            duration = _number(fields[4])
    else:
        # A shorter reply (value, status): the first number is the measurement.
        measured = _number(text)

    return Measurement(kind, passed, set_value, measured, duration)


def verdict(reported):
    """The run's pass/fail, from the tester's own judgement.

    The station programmes the step, high limit included, so the tester judges
    against the limit this station asked for; its PASS/FAIL is what gets recorded.
    Anything but an explicit PASS fails: a safety run fails closed, because a
    wrongly failed unit is re-tested while a wrongly passed one ships.
    """
    return reported is True
