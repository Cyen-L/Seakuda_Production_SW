"""Reads config.ini (the rig) and variant.ini (the build).

Two files, because two different people edit them. config.ini names the database
and how this PC's instruments are wired - what a rig is set up with on the bench.
variant.ini names the role, the test program and the revision - what this release
*is*. It is written by build.bat, not edited in the field, so a station cannot be
pointed at another model by retyping a line.
"""
import configparser
from pathlib import Path

import paths

CONFIG_FILE = paths.app_dir() / "config.ini"
VARIANT_FILE = paths.app_dir() / "variant.ini"

DATABASE_DEFAULTS = {
    'host': '192.168.100.2',
    'port': '5432',
    'dbname': 'production_db',
    'user': 'seakuda',
    'password': '',
}

# What a release is: the role it serves, the test program it carries and the
# revision its results are stamped with. build.bat writes variant.ini into every
# release folder; a source checkout carries one too, standing in for the release.
#
#   role = operator | engineer   operator: one program, locked to this unit model
#                               engineer: any program in the package, no database
#   test_type = PCBA | Functional | Final_First | Final_Second
#   model = the item model id (905021), which names the step table
#   revision = 1, 2, 3 ... per variant, see db/docs/revision_policy.md
VARIANT_SECTION = 'build'

ROLE_OPERATOR = 'operator'
ROLE_ENGINEER = 'engineer'
ROLES = (ROLE_OPERATOR, ROLE_ENGINEER)

VARIANT_DEFAULTS = {
    'role': ROLE_OPERATOR,
    'test_type': '',
    'model': '',
    'revision': '',
}

# The step table a variant's model + test_type resolve to:
#
#     test_step/<test_type>/<model>.csv
#     test_step/<test_type>/<model>/test_step.csv     (a model folder, with its pictures)
#
# The limits every PassCriteria name resolves against are `limits.csv` in the
# nearest folder above the step table - normally test_step/limits.csv.

TEST_STEPS_FOLDER = 'test_step'
PROGRAM_FILE_NAME = 'test_step.csv'
LIMITS_FILE_NAME = 'limits.csv'

# The optional per-program device rules. A model folder keeps it beside its own
# table; a table that sits on its own gets one named after the model, so two models
# in one folder cannot share it by accident.
DEVICES_FILE_NAME = 'devices.csv'
DEVICES_SUFFIX = '.devices.csv'

# The kind of run written to ft_result.test_type. The column says what was
# tested: PCBA (a board), Functional (a finished unit), or one of the two final
# test stages Final_First / Final_Second. [test] test_type names the folder too,
# in any case.
TEST_TYPES = ('PCBA', 'Functional', 'Final_First', 'Final_Second')

# Engineer mode: an FT-Eng build runs with no database at all. The operator and the
# unit are taken on trust and the result goes to result/ instead of ft_result - for
# bringing a rig up and for testing the test flow where the station network is not
# reachable. The result goes to that folder whenever the connection check is off too,
# on any build: a rig debugged with the check switched off never writes ft_result.
# The two switches below are only read on that side.
ENG_DEFAULTS = {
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
        config['ui'] = UI_DEFAULTS
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)
    else:
        config.read(CONFIG_FILE, encoding='utf-8')
    return config


def load_config():
    """The database connection settings."""
    return _read_config()['database']


def load_variant():
    """
    The build this copy is: role, test program and revision, from variant.ini.

    A missing or unreadable variant.ini is an error, never a default: a station that
    invented its own program would stamp results with a revision nobody released.
    """
    if not Path(VARIANT_FILE).is_file():
        raise ValueError(
            "variant.ini is missing - a release carries one naming its role, test "
            "program and revision (build.bat writes it; see `build.bat ft`)")
    parser = configparser.ConfigParser()
    parser.read(str(VARIANT_FILE), encoding='utf-8')
    section = {key: (parser.get(VARIANT_SECTION, key, fallback='') or '').strip()
               for key in VARIANT_DEFAULTS}
    role = (section['role'] or ROLE_OPERATOR).lower()
    if role not in ROLES:
        raise ValueError(f"variant.ini role must be one of {', '.join(ROLES)}, "
                         f"got '{role}'")
    section['role'] = role
    return section


def is_engineer():
    """True on an FT-Eng build. A station with no readable variant.ini is not."""
    try:
        return load_variant()['role'] == ROLE_ENGINEER
    except Exception:
        return False


def revision():
    """
    The revision number this copy runs: `[build] revision` in variant.ini.

    None when the setting is absent or is not a whole number, and the Run tab refuses to
    start then: a run has to name the build and the test program behind it, or two runs
    under different limits look alike in the table. Deliberately no default - inventing a
    value would hide a station that was never released with a revision.
    """
    try:
        text = load_variant()['revision']
    except Exception:
        return None
    return int(text) if text.isdigit() else None


def load_test_config(model=None, test_type=None):
    """
    The test program this build carries, resolved to the files it is kept in.

    The model id (which names the step table) and the kind of test (which names its
    folder) come from variant.ini. `model` / `test_type` override them, which is how
    an FT-Eng build switches program from the screen. Everything else is looked up,
    so a station cannot run one model's program against another model's unit.
    """
    config = _read_config()
    if 'test' in config:
        raise ValueError(
            "config.ini [test] is no longer read - the test program is part of the "
            "build, in variant.ini (build.bat ft)")

    variant = load_variant()
    model = ((variant['model'] if model is None else model) or '').strip()
    if not model:
        raise ValueError("variant.ini [build] model is empty - it names the step table")
    test_type = ((variant['test_type'] if test_type is None else test_type) or '').strip()
    if not test_type:
        raise ValueError("variant.ini [build] test_type is empty - "
                         f"{', '.join(TEST_TYPES)}")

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
    The kind of test this build runs, in the spelling ft_result uses.

    Read on its own, before the step table is looked up, because the Run page has to
    know while it is being built whether this copy tests PCBA boards at a supplier's
    site - there is no database to reach from there (see offline.py). An absent or
    unrecognised value is '', and load_test_config() says what is wrong with it.
    """
    try:
        text = load_variant()['test_type']
    except Exception:
        return ''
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
    raise ValueError(f"variant.ini test_type must be one of "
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
    Whether a run waits for every device to be green: `[eng] connection_check`.

    Absent means yes, which is what a released station does. With it off the run does
    not wait for the devices and its result is kept in result/ instead of ft_result -
    the switch says "this rig is being debugged on the bench". The health check itself
    always runs either way; this only decides whether Start is held back by its answer.
    """
    return _flag('eng', 'connection_check', default=True)


def pause_each_step():
    """
    Whether an engineer run stops after every step: `[eng] pause_each_step`.

    Off unless asked for: an engineer build is also how a rig proves that a program
    runs from end to end, and a run that waits after every step cannot do that on its
    own. Only read on an FT-Eng build - an operator station never pauses.
    """
    return _flag('eng', 'pause_each_step')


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
