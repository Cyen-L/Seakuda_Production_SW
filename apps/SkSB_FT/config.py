"""Reads config.ini: the database, the test program and the device bindings.

Everything the station has to be told is here, so a rig is set up by editing
one file next to the executable. When the file does not exist it is created
from these defaults on first start.
"""
import configparser
from pathlib import Path

import paths

CONFIG_FILE = paths.app_dir() / "config.ini"

DATABASE_DEFAULTS = {
    'host': '192.168.100.2',
    'port': '5432',
    'dbname': 'production_db',
    'user': 'seakuda',
    'password': '',
}

# The test program. `steps_csv` is the tester's own step table (the BTS CSV
# format: Step,Enabled,Device,Action,...). `limits_csv` holds the named limits
# that the table's PassCriteria column refers to by name; without it any step
# whose criteria names a limit fails with "Unknown limit name".
TEST_DEFAULTS = {
    'steps_csv': 'Battery Functional Test v0.1.csv',
    'limits_csv': 'limits.csv',
    'model': '',
    'test_type': 'Functional',
}

# The kind of run written to ft_result.test_type. The column says what was
# tested, and the two values the table uses are PCBA (a board) and Functional
# (a finished unit).
TEST_TYPES = ('PCBA', 'Functional')

# Debug mode: run the station with no database at all. The operator and the unit
# are taken on trust and the result goes to data/debug/ instead of ft_result - for
# testing the test flow on a rig that cannot reach the station network.
DEBUG_DEFAULTS = {
    'enabled': 'false',
}


def _read_config():
    """Read config.ini, creating it with the defaults when it does not exist."""
    config = configparser.ConfigParser()
    if not Path(CONFIG_FILE).exists():
        config['database'] = DATABASE_DEFAULTS
        config['test'] = TEST_DEFAULTS
        config['debug'] = DEBUG_DEFAULTS
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)
    else:
        config.read(CONFIG_FILE, encoding='utf-8')
    return config


def load_config():
    """The database connection settings."""
    return _read_config()['database']


def revision():
    """
    The revision number this copy of the station runs: `[app] revision` in config.ini.

    None when the setting is absent or is not a whole number, and the Run tab refuses to
    start then: a run has to name the build and the test program behind it, or two runs
    under different limits look alike in the table. Deliberately no default - inventing a
    value would hide a station that was never released with a revision.
    """
    text = (_read_config().get('app', 'revision', fallback='') or '').strip()
    return int(text) if text.isdigit() else None


def load_test_config():
    """The test program settings, with any missing key filled from the defaults."""
    config = _read_config()
    if 'test' not in config:
        config['test'] = TEST_DEFAULTS
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)
    section = {key: config['test'].get(key, default)
               for key, default in TEST_DEFAULTS.items()}

    steps_csv = (section['steps_csv'] or '').strip()
    if not steps_csv:
        raise ValueError("config.ini [test] steps_csv is empty")
    limits_csv = (section['limits_csv'] or '').strip()

    return {
        'steps_csv': steps_csv,
        'limits_csv': limits_csv,
        'model': (section['model'] or '').strip(),
        'test_type': (section['test_type'] or '').strip(),
    }


def debug_enabled():
    """
    True when config.ini asks for a run without the database: `[debug] enabled`.

    Only an explicit yes turns it on. A station that quietly stopped uploading
    results would be worse than one that refuses to start, so a typo leaves it off.
    """
    return _flag('debug', 'enabled')


def _flag(section, key):
    """An opt-in switch: only an explicit yes is a yes."""
    text = (_read_config().get(section, key, fallback='') or '').strip().lower()
    return text in ('true', '1', 'yes')


def load_device_bindings():
    """
    Explicit device bindings from the optional [devices] section.

    Auto connect identifies instruments that answer ``*IDN?``; a rig whose
    instrument cannot be identified is pinned here instead, one line per
    device, ``<name> = <type>,<port>`` (for example ``PSU1 = PSU,COM7``).
    The type is one of DMM/PSU/ELD/UPS; MCP2221 boards are found, never bound.
    """
    config = _read_config()
    if 'devices' not in config:
        return []

    bindings = []
    for name, value in config['devices'].items():
        text = (value or '').strip()
        if not text:
            continue
        parts = [part.strip() for part in text.split(',')]
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise ValueError(
                f"config.ini [devices] {name} must be '<type>,<port>', got '{value}'")
        bindings.append({'name': name.strip(), 'type': parts[0].upper(), 'port': parts[1]})
    return bindings
