"""The HiPot tester's command vocabulary, the station programs and the reply parser.

Pure logic - no Qt and no serial port - so the command sequence and the reply
parser can be tested on their own (see test_hipot.py). tester.py does the I/O and
calls in here.

The tester is a GPT-9800-series safety analyser (or a clone of it) driven over
SCPI. The station programmes each step itself: it switches the tester to MANU,
selects the step, switches it to the run's function, writes the rest of that step's
programme, then starts it and reads the verdict. Nothing is left to what happens to
be stored on the instrument.

The programme - the lines that set the voltage or current, the limit and the times -
is config.ini's business, not this file's: the station's own section holds them
verbatim, so a parameter this file has never heard of is still settable without
touching the code. What stays here is the command vocabulary and the shape of each
station's pass:

  hipot   one MANU step: the withstand
  ground  the same MANU step twice (the ground bond), with the operator changing the
          physical setup (the leads) in between - hence the setup_change flag.

Three kinds of step are recorded, so a result can be labelled:

  ACW  AC withstand - a high AC voltage across the insulation; leakage current.
  DCW  DC withstand - the same, with a DC voltage.
  GB   ground bond  - a high current through the earth path; ground resistance.
"""
import re
from collections import namedtuple

# How a command line ends. The tester's terminal uses LF; keeping it in one place
# makes a tester that wants CRLF a one-line change.
LINE_TERMINATOR = '\n'

# The kinds of step, exactly as hp_detail.test_kind stores them. The kind names the
# function the step is run as (MANU:EDIT:MODE <kind>) and is what the result is
# recorded as; the programme's own lines carry the values.
ACW = 'ACW'
DCW = 'DCW'
GB = 'GB'
KINDS = (ACW, DCW, GB)

# The SCPI lines this station sends around the programme. `program` holds the rest,
# from config.ini.
IDENTITY_COMMAND = '*IDN?'
MANU_MODE_COMMAND = 'MAIN:FUNCtion MANU'
MANU_EDIT_COMMAND = 'MANU:EDIT:MODE'
TEST_ON_COMMAND = 'FUNCtion:TEST ON'
MEASURE_COMMAND = 'MEASure?'
STOP_COMMAND = 'FUNCtion:TEST OFF'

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

# One run at a station: the MANU step to select, the function to run it as, the
# programme to write into it - the SCPI lines from config.ini, sent in order - and
# whether the operator changes the physical setup (the leads) before it.
Run = namedtuple('Run', 'step kind setup_change program')

STATIONS = ('hipot', 'ground')

# How many times each station runs its step, and which of those runs waits for the
# operator to change the physical setup first: the ground test measures the earth
# path a second time through new leads.
STATION_RUNS = {
    'hipot': (False,),
    'ground': (False, True),
}


def station_program(station, settings):
    """The runs a station makes, in order: one per STATION_RUNS entry.

    `settings` is the Run holding this station's step and programme, as read from
    config.ini; every run returned is those settings plus its own setup_change flag,
    so a station that runs its step twice runs it with the same programme both
    times. Raises ValueError for an unknown station, so a bad configuration stops
    the station at startup.
    """
    name = (station or '').strip().lower()
    if name not in STATION_RUNS:
        raise ValueError(f'unknown station {station!r}; use one of {", ".join(STATIONS)}')
    return tuple(settings._replace(setup_change=flag) for flag in STATION_RUNS[name])


def manu_commands(run):
    """The SCPI lines that select one MANU step, and programme it.

    Switch to MANU, select the step, switch it to the run's function, then write the
    rest of the programme - the lines config.ini gives, verbatim, in the order they
    are listed. The mode line comes from the run's kind rather than the programme, so
    the tester runs the function the result will be labelled with. Starting the test
    is a separate command (TEST_ON_COMMAND).
    """
    return [MANU_MODE_COMMAND,
            f'MANU:STEP {int(run.step)}',
            f'{MANU_EDIT_COMMAND} {run.kind}',
            *run.program]


def high_limit(program):
    """The high limit the programme sets, as a number, or None when it sets none.

    The tester judges a run against this limit but never echoes it - its MEASure?
    reply carries the setpoint and the reading, not the ceiling - so the station takes
    it from the line it sent. The limit line is the one whose command ends in HISet
    (High Set): 'MANU:ACW:CHISet 9.00' for the leakage current in mA, 'MANU:GB:RHISet
    100.0' for the ground resistance in mΩ. Matching on that suffix rather than on a
    fixed command per kind keeps this working for a function named nowhere in this
    file, and guarantees the recorded limit is the one that actually went out.

    The last such line wins, which is the one the tester ends up holding. A programme
    with no limit line records None rather than a limit nobody sent.
    """
    limit = None
    for line in program:
        command, _, value = line.partition(' ')
        if command.lower().endswith('hiset'):
            limit = _number(value)
    return limit


# The programme lines that say how long a run takes: the test time and the ramp time.
TEST_TIME_SUFFIX = 'ttime'
RAMP_TIME_SUFFIX = 'rtime'


def test_seconds(program):
    """How long a run lasts, from the times its programme sets, or None if it says nothing.

    The station has to keep off the port while a test is running - talking to the
    tester then is what breaks the link once the high voltage is up - so it has to know
    when the run is over before it comes back. The programme holds the answer: the test
    time plus the ramp time ('MANU:DCW:TTIMe 2.0' + 'MANU:DCW:RTIMe 1.0' = 3.0 s).

    Returns None when the programme names neither time, which is the caller's cue to
    fall back to a length of its own. Names are matched on the suffix, so a function
    this file has never heard of works too.
    """
    total = None
    for line in program:
        command, _, value = line.partition(' ')
        name = command.lower()
        if name.endswith(TEST_TIME_SUFFIX) or name.endswith(RAMP_TIME_SUFFIX):
            number = _number(value)
            if number is not None:
                total = number if total is None else total + number
    return total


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

# One MEASure? reply. `kind` is the function the tester ran (ACW/DCW/GB), `passed` its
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
