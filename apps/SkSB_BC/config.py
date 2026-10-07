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

# Serial format rules. An instance serial is digits only, and the number of
# digits says what was scanned: a component (a raw part, or a battery) is
# shorter than an assembled product. The leading model_prefix_length digits name
# the model, which has to exist in the model catalogue (`model.id`) for the code to
# be accepted; its kind (part, battery or product) is not restricted.
SERIAL_DEFAULTS = {
    'model_prefix_length': '6',
    'part_length': '16',
    'battery_length': '16',
    'product_length': '23',
}


def _read_config():
    """Read config.ini, creating it with the defaults when it does not exist.

    A file that predates a section is written back carrying its defaults, so
    every setting the station can be given is visible in the file to edit.
    """
    config = configparser.ConfigParser()
    if Path(CONFIG_FILE).exists():
        config.read(CONFIG_FILE, encoding='utf-8')

    missing = False
    for section, defaults in (('database', DATABASE_DEFAULTS),
                              ('serial', SERIAL_DEFAULTS)):
        if section not in config:
            config[section] = defaults
            missing = True
    if missing:
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)
    return config


def load_config():
    """Database connection settings."""
    return _read_config()['database']


def load_serial_rules():
    """Serial lengths; a setting the file does not carry keeps its default."""
    section = _read_config()['serial']
    return {key: section.get(key, default) for key, default in SERIAL_DEFAULTS.items()}
