# config.py
"""Reads config.ini, the one file the operator edits to point the tool at a station."""
import configparser
from pathlib import Path

import paths
from hipot import DEFAULT_IDN_MATCH, KINDS, Run, station_program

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

# Each station's step: which MANU step to select, the function to programme it as,
# and the values to programme into it. These are the same quantities hp_detail
# records, and they live here so a station can be re-parameterised without
# rebuilding the app:
#   set_value   ACW: the applied voltage in kV.  GB: the applied current in A.
#   high_limit  ACW: the leakage-current limit in mA.  GB: the resistance limit in mΩ.
#   test_time   the run's length in seconds.
# A station whose section is present but leaves a key out runs that key's default;
# the command names these values are written with are hipot.STEP_COMMANDS.
STATION_DEFAULTS = {
    'hipot': {'step': '1', 'kind': 'ACW', 'set_value': '1.500',
              'high_limit': '9.00', 'test_time': '2.0'},
    'ground': {'step': '2', 'kind': 'GB', 'set_value': '30.00',
               'high_limit': '100.0', 'test_time': '1.0'},
}


def _read_config():
    """Read config.ini, creating it with the defaults when it does not exist.

    Only the connection and what each station runs live here. The serial *rules*
    (how a product serial is shaped) do not: they are the same for every station and
    live in the database (serial_rule).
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
    """One station's step as a hipot.Run: its own section's values over the defaults.

    The station name is checked by station_program, so an unknown one is read with
    the defaults here and reported there instead.
    """
    default = STATION_DEFAULTS.get(station) or STATION_DEFAULTS[TEST_DEFAULTS['station']]
    section = config[station] if station in config else {}
    kind = (section.get('kind') or default['kind']).strip().upper()
    if kind not in KINDS:
        raise ValueError(f'[{station}] kind: {kind!r} is not one of {", ".join(KINDS)}')
    return Run(step=int(_setting(section, station, 'step', default)),
               kind=kind,
               setup_change=False,
               set_value=_setting(section, station, 'set_value', default),
               high_limit=_setting(section, station, 'high_limit', default),
               test_time=_setting(section, station, 'test_time', default))


def _setting(section, station, key, default):
    """One numeric setting from a station's section, or that key's default.

    Raises ValueError naming the section, so a typo in config.ini is reported when
    the station starts, not when the operator presses Start.
    """
    try:
        return float(section.get(key, default[key]))
    except ValueError:
        raise ValueError(f'[{station}] {key}: {section.get(key)!r} is not a number') from None
