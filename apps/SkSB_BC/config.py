# config.py
"""Reads config.ini, the one file the operator edits to point the tool at a station."""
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

def _read_config():
    """Read config.ini, creating it with the defaults when it does not exist.

    Only the connection lives here. The serial rules used to as well, but they are
    the same for every station, so they moved into the database (serial_rule).
    """
    config = configparser.ConfigParser()
    if Path(CONFIG_FILE).exists():
        config.read(CONFIG_FILE, encoding='utf-8')

    if 'database' not in config:
        config['database'] = DATABASE_DEFAULTS
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)
    return config


def load_config():
    """Database connection settings."""
    return _read_config()['database']


def serial_settings():
    """This station's own serial lengths, from config.ini's [serial] section.

    The shape of a serial is a rule of the line and lives in the database (serial_rule);
    this section only overrides it. A value of 0 - or a key that is not there at all -
    means "do not override, use the shared rule", so a station pins what it must and
    inherits the rest. See shared/serials.py for the keys and the merge.
    """
    config = _read_config()
    return dict(config['serial']) if 'serial' in config else {}
