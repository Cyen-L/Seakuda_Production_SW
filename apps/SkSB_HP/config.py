# config.py
"""Reads config.ini, the one file the operator edits to point the tool at a station."""
import configparser
from pathlib import Path

import paths
from hipot import DEFAULT_IDN_MATCH, station_program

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
# result. What the station actually runs - the MANU step, and the function and
# parameters programmed into it - is in the app itself (see hipot.STATION_PROGRAMS
# and hipot.STEP_SETTINGS); this only names the station: 'hipot' or 'ground'.
TEST_DEFAULTS = {
    'station': 'hipot',
    'result_timeout': '60',
}


def _read_config():
    """Read config.ini, creating it with the defaults when it does not exist.

    Only the connection and the instrument's port live here. The serial *rules*
    (how a product serial is shaped) do not: they are the same for every station
    and live in the database (serial_rule).
    """
    config = configparser.ConfigParser()
    if Path(CONFIG_FILE).exists():
        config.read(CONFIG_FILE, encoding='utf-8')

    changed = False
    if 'database' not in config:
        config['database'] = DATABASE_DEFAULTS
        changed = True
    if 'serial' not in config:
        config['serial'] = SERIAL_DEFAULTS
        changed = True
    if 'test' not in config:
        config['test'] = TEST_DEFAULTS
        changed = True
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
    """The station program: {'station': str, 'runs': [...], 'result_timeout': float}.

    The runs come from hipot.STATION_PROGRAMS, so this only names the station to
    run - 'hipot' or 'ground'. Raises ValueError for an unknown station, so a bad
    configuration stops the station at startup.
    """
    section = _read_config()['test']
    station = section.get('station', TEST_DEFAULTS['station'])
    return {
        'station': station.strip().lower(),
        'runs': station_program(station),
        'result_timeout': section.getfloat(
            'result_timeout', fallback=float(TEST_DEFAULTS['result_timeout'])),
    }
