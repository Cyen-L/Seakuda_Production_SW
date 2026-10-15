"""The HiPot tester's command vocabulary, the station programs and the reply parser.

Pure logic - no Qt and no serial port - so the command sequence and the reply
parser can be tested on their own (see test_hipot.py). tester.py does the I/O and
calls in here.

The tester is a GPT-9800-series safety analyser (or a clone of it) driven over
SCPI. The station programmes each step itself: it switches the tester to MANU,
selects the step, writes that step's function and its values into it
(STEP_COMMANDS), then starts it and reads the verdict. Nothing is left to what
happens to be stored on the instrument.

Which values - the applied voltage or current, the high limit, the test time, and
the step itself - are config.ini's business, not this file's: config.py reads them
per station, this file turns them into SCPI. What stays here is the command
vocabulary and the shape of each station's pass:

  hipot   one MANU step: the AC withstand
  ground  the same MANU step twice (the ground bond), with the operator changing the
          physical setup (the leads) in between - hence the setup_change flag.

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

# The SCPI lines this station sends. It programmes the values itself, so what a pass
# applies is set on the station rather than left to the instrument's memory.
IDENTITY_COMMAND = '*IDN?'
MANU_MODE_COMMAND = 'MAIN:FUNCtion MANU'
MANU_EDIT_COMMAND = 'MANU:EDIT:MODE'
TEST_ON_COMMAND = 'FUNCtion:TEST ON'
MEASURE_COMMAND = 'MEASure?'
STOP_COMMAND = 'FUNCtion:TEST OFF'

# The SCPI commands that programme a step - after the mode line - in the order they
# are sent, with how each value is written: the applied voltage (kV) for ACW or
# current (A) for GB, the high limit (mA or mΩ) and the test time (s). The decimals
# are the tester's own style, so a value typed into config.ini as 1.5 goes out as
# 1.500 and the wire format does not drift with the configuration.
STEP_COMMANDS = {
    ACW: (('MANU:ACW:VOLTage', '{:.3f}'), ('MANU:ACW:CHISet', '{:.2f}'),
          ('MANU:ACW:TTIMe', '{:.1f}')),
    GB: (('MANU:GB:CURRent', '{:.2f}'), ('MANU:GB:RHISet', '{:.1f}'),
         ('MANU:GB:TTIMe', '{:.1f}')),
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

# One run at a station: the MANU step to select, the function to programme it as,
# the values to programme into it - the same three hp_detail records, the applied
# voltage (kV) for ACW or current (A) for GB, the high limit (mA or mΩ) and the test
# time (s) - and whether the operator changes the physical setup (the leads) before
# it. config.py builds these from config.ini.
Run = namedtuple('Run', 'step kind setup_change set_value high_limit test_time')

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

    `settings` is the Run holding this station's step and values, as read from
    config.ini; every run returned is those settings plus its own setup_change flag,
    so a station that runs its step twice runs it with the same values both times.
    Raises ValueError for an unknown station, so a bad configuration stops the
    station at startup.
    """
    name = (station or '').strip().lower()
    if name not in STATION_RUNS:
        raise ValueError(f'unknown station {station!r}; use one of {", ".join(STATIONS)}')
    return tuple(settings._replace(setup_change=flag) for flag in STATION_RUNS[name])


def manu_commands(run):
    """The SCPI lines that select one MANU step, and programme it.

    Switch to MANU, select the step, then write the function and its values into it,
    so the pass applies what this station is configured with rather than whatever the
    instrument happens to hold. The mode line carries the run's kind, so the tester
    runs the function the result will be labelled with. Starting the test is a
    separate command (TEST_ON_COMMAND).
    """
    values = (run.set_value, run.high_limit, run.test_time)
    return [MANU_MODE_COMMAND,
            f'MANU:STEP {int(run.step)}',
            f'{MANU_EDIT_COMMAND} {run.kind}',
            *(f'{command} {fmt.format(value)}'
              for (command, fmt), value in zip(STEP_COMMANDS[run.kind], values))]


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
