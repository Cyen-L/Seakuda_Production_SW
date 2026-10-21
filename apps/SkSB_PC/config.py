# config.py
import configparser
from pathlib import Path

import paths
from shared import battery_specs

CONFIG_FILE = paths.app_dir() / "config.ini"

DATABASE_DEFAULTS = {
    'host': '192.168.100.2',
    'port': '5432',
    'dbname': 'production_db',
    'user': 'seakuda',
    'password': '',
}

DETECTION_DEFAULTS = {
    'hold_seconds': '3',
    'camera_index': '1',
    'model_dir': 'models',
    'weight': 'best.pt',
    # 0 leaves whatever the camera driver offers (usually 640x480). The model resizes the
    # frame to imgsz, so a bigger capture only buys detail when imgsz grows with it.
    'frame_width': '0',
    'frame_height': '0',
    'imgsz': '640',
}

# Only units whose battery uses this model may run the polarity check, and the
# work order has to be in this state. Both are read from the database:
# item.model_id -> model.name (the battery model), and work_order.status.
#
# The rig is tooled for one battery. Its id is the anchor (what the spec file is keyed by)
# and its name is what the operator reads; change them together if the rig is re-tooled.
EXPECTED_BATTERY_MODEL_ID = "170004"
EXPECTED_BATTERY_MODEL = "BAT360-8"
EXPECTED_WORK_ORDER_STATUS = "PROCESSING"

# The cells the detector's pattern is built for (10 + 11 + 7). The unit's battery has to
# agree with it, otherwise the check would compare the pack against the wrong pattern.
# detection.py derives its PACK_SIZE from this. The number is not written here: it is the
# spec of the battery above, and shared/data/battery_spec.json is the one place that says
# how many cells a battery has.
EXPECTED_CELL_COUNT = battery_specs.require(EXPECTED_BATTERY_MODEL_ID)["cell_count"]

def _read_config():
    """Read config.ini, creating it with the defaults when it does not exist."""
    config = configparser.ConfigParser()
    if not Path(CONFIG_FILE).exists():
        config['database'] = DATABASE_DEFAULTS
        config['detection'] = DETECTION_DEFAULTS
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)
    else:
        config.read(CONFIG_FILE, encoding='utf-8')
    return config

def load_config():
    """
    Loads the database configuration from config.ini.
    """
    return _read_config()['database']

def load_detection_config():
    """
    Loads the camera/detection settings. An older config.ini without a
    [detection] section gets the defaults written back into it.
    """
    config = _read_config()
    if 'detection' not in config:
        config['detection'] = DETECTION_DEFAULTS
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)
    return config['detection']


def revision():
    """
    The revision number this copy of the station runs: `[app] revision` in config.ini.

    None when the setting is absent or is not a whole number, and the Run tab refuses to
    start then: a result has to name the build and the settings behind it, or it cannot be
    told apart from one made under different limits. Deliberately no default - inventing a
    value would hide a station that was never released with a revision.
    """
    text = (_read_config().get('app', 'revision', fallback='') or '').strip()
    return int(text) if text.isdigit() else None


def debug_enabled():
    """
    Whether this copy runs with the model-debug panel: `[app] debug` in config.ini.

    Off unless the value reads as true (true/yes/on/1). Read once at start-up; the panel
    shows per-frame timings, detection counts and every cell's verdict over time, and
    writes a CSV so a flickering cell can be measured instead of argued about.
    """
    return (_read_config().get('app', 'debug', fallback='') or '').strip().lower() in (
        'true', 'yes', 'on', '1')

def model_directory():
    """Absolute path of the folder holding the .pt models."""
    configured = Path(load_detection_config().get('model_dir', 'models'))
    if configured.is_absolute():
        return configured
    return paths.app_dir() / configured


def capture_size():
    """(width, height) to ask the camera for, or None to leave the driver's default.

    Asked, not guaranteed: a driver that cannot deliver the mode keeps its own, and the
    debug panel reports what was actually delivered. 0 (or a missing key) means "default".
    """
    section = load_detection_config()

    def positive(key):
        try:
            value = int(str(section.get(key, '0')).strip())
        except (TypeError, ValueError):
            return 0
        return value if value > 0 else 0

    width, height = positive('frame_width'), positive('frame_height')
    return (width, height) if width and height else None


def inference_size():
    """The square size the model resizes each frame to (imgsz).

    This is the other half of the resolution question: a 1280x720 capture fed to a 640
    model has no more pixels per cell than a 640 capture does, just less aliasing.
    """
    try:
        value = int(str(load_detection_config().get('imgsz', '640')).strip())
    except (TypeError, ValueError):
        return 640
    return value if value > 0 else 640

def model_path():
    """
    Absolute path of the model selected in config.ini, or None when the
    [detection] weight setting is empty.

    "best.pt" is looked up inside model_dir, while "models/best.pt" is taken
    as relative to the program directory.
    """
    model = (load_detection_config().get('weight') or '').strip()
    if not model:
        return None
    path = Path(model)
    if path.is_absolute():
        return path
    if path.parent != Path('.'):
        return paths.app_dir() / path
    return model_directory() / path
