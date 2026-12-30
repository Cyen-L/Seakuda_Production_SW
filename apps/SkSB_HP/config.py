# config.py
"""Reads config.ini, the one file the operator edits to point the tool at a station."""
import configparser
from pathlib import Path

import paths
from hipot import ACW, DEFAULT_IDN_MATCH, GB, KINDS, Run, station_program
from shared import app_version

CONFIG_FILE = paths.app_dir() / "config.ini"

DATABASE_DEFAULTS = {
    'host': '192.168.100.2',
    'port': '5432',
    'dbname': 'production_db',
    'user': 'seakuda',
    'password': '',
}

# The instrument's serial link. The port is NOT fixed: the station finds the
# tester by asking every COM port for its identity (tester.detect). `port` here
# is only an optional hint - when set, that port is tried first - and
# `idn_match` is the substring the *IDN? reply must contain to be our tester.
SERIAL_DEFAULTS = {
    'port': '',
    'baudrate': '115200',
    'timeout': '0.2',
    'idn_match': DEFAULT_IDN_MATCH,
}

# Which station this copy of the app runs at, and how long to wait for a run's
# result. The station's own section ([hipot] or [ground], see STATION_DEFAULTS)
# holds what it programmes the tester with; this only names the station.
TEST_DEFAULTS = {
    'station': 'hipot',
    'result_timeout': '60',
}

# Each station's step: which MANU step to select, the function to run it as, and the
# SCPI lines that set that step up. They live here so a station can be
# re-parameterised without rebuilding the app, and the lines are sent verbatim, so a
# setting this app has never heard of is still settable.
#
#   step      the MANU step on the tester to select and programme
#   kind      ACW (AC withstand), DCW (DC withstand) or GB (ground bond): the
#             function the step is run as, and what the result is recorded as
#   program   the lines that programme the step, sent in this order after the mode
#             line - one command per line. Use the tester's own units: kV for the
#             voltage, mA for the ACW/DCW leakage-current limit, A for the GB
#             current, mΩ for the GB resistance limit, seconds for the times.
#
# The mode line (MANU:EDIT:MODE <kind>) is deliberately NOT part of `program`: it is
# written from `kind`, so the function the tester runs and the function the result is
# recorded as cannot drift apart. A station whose section is present but leaves a key
# out runs that key's default; a fresh config.ini is written with these.
STATION_DEFAULTS = {
    'hipot': {'step': '1', 'kind': ACW,
              'program': 'MANU:ACW:VOLTage 1.500\n'
                         'MANU:ACW:CHISet 9.00\n'
                         'MANU:ACW:TTIMe 2.0'},
    'ground': {'step': '2', 'kind': GB,
               'program': 'MANU:GB:CURRent 30.00\n'
                          'MANU:GB:RHISet 100.0\n'
                          'MANU:GB:TTIMe 1.0'},
}


def _read_config():
    """Read config.ini, creating it with the defaults when it does not exist.

    The connection, the instrument link, the station's test programme and any
    per-station serial length pins live here. The defaults of the serial *rules*
    (how a product serial is shaped) are shared by every station and live in
    shared/serials.py; [serial] only pins the lengths this station must have.
    """
    config = configparser.ConfigParser()
    file_created = not Path(CONFIG_FILE).exists()
    if not file_created:
        config.read(CONFIG_FILE, encoding='utf-8')

    changed = file_created
    for name, defaults in (('database', DATABASE_DEFAULTS), ('serial', SERIAL_DEFAULTS),
                           ('test', TEST_DEFAULTS)):
        if name not in config:
            config[name] = defaults
            changed = True
    if file_created:
        # The station sections go into a file this app writes itself, and only that
        # one: adding them to an operator's existing config.ini would mean rewriting
        # it, and configparser writes a file back without any of its comments. An
        # older file keeps working - a missing section runs the defaults above.
        for station, section in STATION_DEFAULTS.items():
            config[station] = section
    if changed:
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)
    return config


def load_config():
    """Database connection settings."""
    return _read_config()['database']


def revision():
    """
    The revision number this copy of the station runs: REVISION in version.txt.

    None when the line is absent or is not a whole number, and the Run tab refuses to
    start a pass then: the result has to name the build and the [hipot]/[ground] parameters
    behind it. Deliberately no default - inventing a value would hide a station that was
    never released with a revision.
    """
    return app_version.revision(paths.app_dir())


def window_title():
    """The title bar: the app name followed by the revision in version.txt."""
    return app_version.window_title("Seakuda HiPot Station", paths.app_dir())


def serial_settings():
    """This station's own serial length pins, from config.ini's [serial] section.

    The shape of a serial is a constant of the line (shared/serials.py); this section
    only pins a length this station must have. A value of 0 - or a key that is not
    there at all - means "do not override, use the shared rule", so a station pins
    what it must and inherits the rest. The instrument link settings in the same
    section are ignored by the merged rule (see shared/serials.py).
    """
    return dict(_read_config()['serial'])


def load_serial_config():
    """Instrument link settings.

    {'port': str hint, 'baudrate': int, 'timeout': float, 'idn_match': str}.
    The port is only a hint: the station finds the instrument by asking each COM
    port for its identity (see tester.detect).
    """
    section = _read_config()['serial']
    return {
        'port': section.get('port', '').strip(),
        'baudrate': section.getint('baudrate', fallback=int(SERIAL_DEFAULTS['baudrate'])),
        'timeout': section.getfloat('timeout', fallback=float(SERIAL_DEFAULTS['timeout'])),
        'idn_match': section.get('idn_match', DEFAULT_IDN_MATCH).strip() or DEFAULT_IDN_MATCH,
    }


def load_test_config():
    """The station's runs: {'station': str, 'runs': [...], 'result_timeout': float}.

    [test] station names the station this copy is; that station's own section
    (e.g. [hipot]) holds the step it programmes the tester with, and the values
    recorded for it. Raises ValueError for an unknown station, an unknown function
    or a value that is not a number, so a bad configuration stops the station at
    startup rather than programming the tester with something unintended.
    """
    config = _read_config()
    section = config['test']
    station = section.get('station', TEST_DEFAULTS['station']).strip().lower()
    return {
        'station': station,
        'runs': station_program(station, _step_settings(config, station)),
        'result_timeout': section.getfloat(
            'result_timeout', fallback=float(TEST_DEFAULTS['result_timeout'])),
    }


def _step_settings(config, station):
    """One station's step as a hipot.Run: its own section's settings over the defaults.

    Only step, kind and program are read. Anything else in the section is refused
    rather than quietly ignored - a test setting the station does not act on is worse
    than one it complains about. The station name is checked by station_program, so an
    unknown one is read with the defaults here and reported there.
    """
    default = STATION_DEFAULTS.get(station) or STATION_DEFAULTS[TEST_DEFAULTS['station']]
    section = config[station] if station in config else {}
    unknown = set(section) - {'step', 'kind', 'program'}
    if unknown:
        raise ValueError(f'[{station}] unknown setting(s): {", ".join(sorted(unknown))}'
                         ' - only step, kind and program are read, and the values go in'
                         ' the program lines')
    kind = (section.get('kind') or default['kind']).strip().upper()
    if kind not in KINDS:
        raise ValueError(f'[{station}] kind: {kind!r} is not one of {", ".join(KINDS)}')
    return Run(step=int(_manu_step(section, station, default)),
               kind=kind,
               setup_change=False,
               program=_program_lines(section, station, default))


def _manu_step(section, station, default):
    """The MANU step to select. Raises ValueError naming the section on a typo."""
    try:
        return float(section.get('step', default['step']))
    except ValueError:
        value = section.get('step')
        raise ValueError(f'[{station}] step: {value!r} is not a number') from None


def _program_lines(section, station, default):
    """The programme, as the tuple of lines the tester is sent.

    configparser hands a multi-line value back with its continuation lines indented,
    and the tester wants the commands themselves, so each line is stripped and blank
    lines are dropped. An empty programme is refused: without it the station would
    run whatever the tester happens to hold.
    """
    lines = tuple(line.strip() for line in
                  (section.get('program', default['program'])).splitlines()
                  if line.strip())
    if not lines:
        raise ValueError(f'[{station}] program: no lines - the station has nothing to'
                         ' programme the tester with')
    return lines
