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

# The test program. `[test]` names the unit's model id and the kind of test, and
# the step table is found from those two - a station cannot be pointed at a program
# that does not belong to the model it is set up for:
#
#     test_step/<test_type>/<model>.csv
#     test_step/<test_type>/<model>/test_step.csv     (a model folder, with its pictures)
#
# The limits every PassCriteria name resolves against are `limits.csv` in the
# nearest folder above the step table - normally test_step/limits.csv.
TEST_DEFAULTS = {
    'model': '',
    'test_type': 'Functional',
}

TEST_STEPS_FOLDER = 'test_step'
PROGRAM_FILE_NAME = 'test_step.csv'
LIMITS_FILE_NAME = 'limits.csv'

# The optional per-program device rules. A model folder keeps it beside its own
# table; a table that sits on its own gets one named after the model, so two models
# in one folder cannot share it by accident.
DEVICES_FILE_NAME = 'devices.csv'
DEVICES_SUFFIX = '.devices.csv'

# The kind of run written to ft_result.test_type. The column says what was
# tested, and the two values the table uses are PCBA (a board) and Functional
# (a finished unit). [test] test_type names the folder too, in any case.
TEST_TYPES = ('PCBA', 'Functional')

# Debug mode: run the station with no database at all. The operator and the unit
# are taken on trust and the result goes to data/debug/ instead of ft_result - for
# testing the test flow on a rig that cannot reach the station network.
DEBUG_DEFAULTS = {
    'enabled': 'false',
    'connection_check': 'true',
    'pause_each_step': 'false',
}


# How the Run page is worked. `start_on_scan` starts the run the moment a scanned
# serial resolves, so the operator only scans; false puts the confirmation back in
# the operator's hands (scan, look at the unit, press Start). `health_check_seconds`
# is how often the Connection panel is checked, and with it how quickly a device
# that was unplugged turns red.
UI_DEFAULTS = {
    'start_on_scan': 'true',
    'health_check_seconds': '5',
}

# What the Connection panel falls back to when [ui] health_check_seconds is absent.
HEALTH_CHECK_DEFAULT_SEC = 5.0


def _read_config(preserve_case=False):
    """Read config.ini, creating it with the defaults when it does not exist.

    `preserve_case` keeps keys as they are written, which [devices] needs: its keys
    are the step table's Device names (OTH1, PSU1), and configparser lower-cases them
    by default - a lower-cased binding never matches the token it names.
    """
    config = configparser.ConfigParser()
    if preserve_case:
        config.optionxform = str
    if not Path(CONFIG_FILE).exists():
        config['database'] = DATABASE_DEFAULTS
        config['test'] = TEST_DEFAULTS
        config['debug'] = DEBUG_DEFAULTS
        config['ui'] = UI_DEFAULTS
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
    """
    The test program `[test]` names, resolved to the files it is kept in.

    Only two settings are read: the model id (which names the step table) and the
    kind of test (which names its folder). Everything else is looked up, so a
    station cannot run one model's program against another model's unit.
    """
    config = _read_config()
    if 'test' not in config:
        config['test'] = TEST_DEFAULTS
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)
    section = {key: config['test'].get(key, default)
               for key, default in TEST_DEFAULTS.items()}

    obsolete = [key for key in ('steps_csv', 'limits_csv')
                if (config['test'].get(key, '') or '').strip()]
    if obsolete:
        raise ValueError(
            f"[test] {' and '.join(obsolete)} is no longer read - the step table is "
            "found from [test] model and test_type (see config.ini.example)")

    model = (section['model'] or '').strip()
    if not model:
        raise ValueError("config.ini [test] model is empty - it names the step table")
    test_type = (section['test_type'] or '').strip()
    if not test_type:
        raise ValueError("config.ini [test] test_type is empty - PCBA or Functional")

    steps_path = _find_program(model, test_type)
    limits_path = _find_limits(steps_path)
    devices_path = _find_devices(steps_path, model)

    return {
        'steps_csv': _app_relative(steps_path),
        'limits_csv': _app_relative(limits_path) if limits_path else '',
        'devices_csv': _app_relative(devices_path) if devices_path else '',
        'model': model,
        'test_type': _canonical_test_type(test_type),
    }


def test_type():
    """
    The kind of test `[test] test_type` names, in the spelling ft_result uses.

    Read on its own, before the step table is looked up, because the Run page has to
    know while it is being built whether this copy tests PCBA boards at a supplier's
    site - there is no database to reach from there (see offline.py). An absent or
    unrecognised value is '', and load_test_config() says what is wrong with it.
    """
    text = (_read_config().get('test', 'test_type', fallback='') or '').strip()
    if not text:
        return ''
    try:
        return _canonical_test_type(text)
    except ValueError:
        return ''


def _canonical_test_type(value: str) -> str:
    """The spelling ft_result.test_type uses, from the folder name in any case."""
    for known in TEST_TYPES:
        if known.lower() == value.lower():
            return known
    raise ValueError(f"config.ini [test] test_type must be one of "
                     f"{', '.join(TEST_TYPES)}, got '{value}'")


def _find_program(model: str, test_type: str):
    """The step table for a model: <model>.csv, or a model folder's own table."""
    type_dir = paths.app_dir() / TEST_STEPS_FOLDER / test_type
    flat = type_dir / f"{model}.csv"
    if flat.is_file():
        return flat

    model_dir = type_dir / model
    named = model_dir / PROGRAM_FILE_NAME
    if named.is_file():
        return named

    if model_dir.is_dir():
        tables = sorted(path for path in model_dir.glob('*.csv') if path.is_file())
        if len(tables) == 1:
            return tables[0]
        if len(tables) > 1:
            raise ValueError(
                f"{_app_relative(model_dir)} holds {len(tables)} step tables; keep one, "
                f"or name it {PROGRAM_FILE_NAME}")

    raise ValueError(f"no step table for model {model}: looked for "
                     f"{_app_relative(flat)} and {_app_relative(named)}")


def _find_limits(steps_path):
    """The nearest limits.csv above the step table - normally test_step/limits.csv."""
    folder = steps_path.parent
    app_dir = paths.app_dir()
    while True:
        candidate = folder / LIMITS_FILE_NAME
        if candidate.is_file():
            return candidate
        if folder == app_dir or folder.parent == folder:
            return None
        folder = folder.parent


def _find_devices(steps_path, model):
    """
    The program's optional devices.csv, or None.

    A model folder keeps it beside its own table (devices.csv); a table that sits on
    its own gets one named after the model (905021.devices.csv), because the folder it
    shares with the other models is not the program's own. Either name is accepted in
    either place, so a program can be moved without renaming the file.
    """
    beside = steps_path.parent / DEVICES_FILE_NAME
    named = steps_path.parent / f"{model}{DEVICES_SUFFIX}"
    candidates = (beside, named) if steps_path.name == PROGRAM_FILE_NAME else (named, beside)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _app_relative(path) -> str:
    """A path as the station records it: with forward slashes, below the app folder."""
    try:
        return path.relative_to(paths.app_dir()).as_posix()
    except ValueError:
        return str(path)


def debug_enabled():
    """
    True when config.ini asks for a run without the database: `[debug] enabled`.

    Only an explicit yes turns it on. A station that quietly stopped uploading
    results would be worse than one that refuses to start, so a typo leaves it off.
    """
    return _flag('debug', 'enabled')


def start_on_scan():
    """
    Whether a scanned serial starts the run: `[ui] start_on_scan`.

    Absent means yes - the operator scans and the run begins. False keeps the unit on
    screen until Start is pressed, which is what a station that wants a look at the
    model and work order first should use.
    """
    return _flag('ui', 'start_on_scan', default=True)


def health_check_seconds():
    """
    How often the Connection panel is checked: `[ui] health_check_seconds`.

    Absent means five seconds. A value that is not a positive number is refused here
    rather than quietly replaced by the default: a station whose panel settles at a
    different rhythm than the one written in config.ini is harder to diagnose than one
    that says the line is wrong.
    """
    text = (_read_config().get('ui', 'health_check_seconds', fallback='') or '').strip()
    if not text:
        return HEALTH_CHECK_DEFAULT_SEC
    try:
        seconds = float(text)
    except ValueError:
        raise ValueError(f"config.ini [ui] health_check_seconds must be a number of "
                         f"seconds, got '{text}'")
    if seconds <= 0:
        raise ValueError("config.ini [ui] health_check_seconds must be greater than 0, "
                         f"got '{text}'")
    return seconds


def connection_check():
    """
    Whether a run waits for every device to be green: `[debug] connection_check`.

    Absent means yes, which is what a released station does. The health check
    itself always runs either way - this only decides whether Start is held back by
    its answer. Only read in debug; a released station always waits.
    """
    return _flag('debug', 'connection_check', default=True)


def pause_each_step():
    """
    Whether a debug run stops after every step: `[debug] pause_each_step`.

    Off unless asked for: debug mode is also how a rig proves that a program runs
    from end to end, and a run that waits after every step cannot do that on its
    own. Only read in debug - a released station never pauses.
    """
    return _flag('debug', 'pause_each_step')


def _flag(section, key, default=False):
    """An opt-in switch: only an explicit yes is a yes, and an empty one is `default`."""
    text = (_read_config().get(section, key, fallback='') or '').strip().lower()
    if not text:
        return default
    return text in ('true', '1', 'yes')


def load_device_bindings():
    """
    Explicit device bindings from the optional [devices] section.

    Auto connect identifies instruments that answer ``*IDN?``; a rig whose
    instrument cannot be identified is pinned here instead, one line per
    device, ``<name> = <type>,<port>[,<baud>]`` (for example ``PSU1 = PSU,COM7``).
    The type is one of DMM/PSU/ELD/PWA/UPS/LCD/LCD_DATA/RLB; RLB takes the serial
    number programmed into the relay board instead of a port, and BPS takes the
    PCAN channel it answers on (``BPS-48 = BPS,PCAN_USBBUS1``). The optional third
    field pins the baud rate for a device that cannot be interviewed about it -
    the LCD module and its data channel speak 9600 8-N-1 unless this says
    otherwise.
    MCP2221 boards are found, never bound.
    """
    config = _read_config(preserve_case=True)
    if 'devices' not in config:
        return []

    bindings = []
    for name, value in config['devices'].items():
        text = (value or '').strip()
        if not text:
            continue
        parts = [part.strip() for part in text.split(',')]
        if len(parts) not in (2, 3) or not parts[0] or not parts[1]:
            raise ValueError(
                f"config.ini [devices] {name} must be '<type>,<port>[,<baud>]', "
                f"got '{value}'")

        params = {}
        if len(parts) == 3:
            if not parts[2].isdigit():
                raise ValueError(
                    f"config.ini [devices] {name} baud rate must be a whole number, "
                    f"got '{parts[2]}'")
            params['baudrate'] = int(parts[2])

        bindings.append({'name': name.strip(), 'type': parts[0].upper(),
                         'port': parts[1], 'params': params})
    return bindings
