# config.py
"""Reads config.ini, the one file the operator edits to point the tool at a station."""
import configparser
from pathlib import Path

import paths
from shared import app_version

CONFIG_FILE = paths.app_dir() / "config.ini"

DATABASE_DEFAULTS = {
    'host': '192.168.100.2',
    'port': '5432',
    'dbname': 'production_db',
    'user': 'seakuda',
    'password': '',
}

# Which Run screen the station shows. 'simple' is the one-box-per-component screen and is
# the default; 'classic' is the original single scan box, kept for a station that asks for
# it. A config.ini with no [ui] section at all, or a value that is neither, gets 'simple'.
UI_MODE_SECTION = 'ui'
UI_MODE_KEY = 'mode'
UI_MODE_DEFAULT = 'simple'
UI_MODES = ('classic', 'simple')

# What a model is called on this station's own screen, from config.ini's [labels]. Keys are
# model ids; configparser lowercases keys, and ids are digits, so that costs nothing here.
# Display only - nothing in this file decides what is scanned or written.
LABEL_SECTION = 'labels'


def _read_config():
    """Read config.ini, creating it with the defaults when it does not exist.

    Only the connection lives here. The serial rules used to as well; they are the same
    for every station and now come from shared/serials.py, which the stations import.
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


def revision():
    """The revision this copy runs: REVISION in version.txt (None when absent)."""
    return app_version.revision(paths.app_dir())


def window_title():
    """The title bar: the app name followed by the revision in version.txt."""
    return app_version.window_title("Seakuda BC Assembly", paths.app_dir())


def serial_settings():
    """This station's own serial lengths, from config.ini's [serial] section.

    The shape of a serial is a constant of the line (shared/serials.py); this section only
    pins a length this station must have. A value of 0 - or a key that is not there at all
    - means "do not override, use the shared rule", so a station pins what it must and
    inherits the rest. See shared/serials.py for the keys and the merge.
    """
    config = _read_config()
    return dict(config['serial']) if 'serial' in config else {}


def ui_mode():
    """Which Run screen to build, from config.ini's [ui] mode.

    'simple' (the default) is the screen with the work order on top and, below it, one box
    per component of its product's BOM. 'classic' is the original screen: one box that walks
    the unit serial and then every component. A missing section or an unrecognised value
    gives the default, so a station that never opted in gets the simple screen.
    """
    config = _read_config()
    mode = config.get(UI_MODE_SECTION, UI_MODE_KEY, fallback=UI_MODE_DEFAULT)
    mode = mode.strip().lower()
    return mode if mode in UI_MODES else UI_MODE_DEFAULT


def label_overrides():
    """{model id: what to call it on this station's screen}, from config.ini's [labels].

    The catalogue's own name (model.name) is what every other station, the Trace page and the
    dashboards show, so a model that has to read differently on this screen is renamed here
    instead of in the database - and an entry with no value is skipped, so a half-filled line
    cannot leave a box labelled with nothing. A model with no entry keeps model.name.
    """
    config = _read_config()
    if LABEL_SECTION not in config:
        return {}
    # raw=True: a label is free text, so a '%' in one is a literal percent and not the start
    # of an interpolation token that the reader would otherwise refuse.
    return {model: name.strip() for model, name in config.items(LABEL_SECTION, raw=True)
            if name.strip()}
