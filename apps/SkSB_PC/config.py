# config.py
"""Configuration for the polarity checker: database, detection settings and station identity.

Reads (and when absent, writes) the app's config.ini through the paths module, resolves
the model and layout locations, and exposes the constants the Run tab checks a serial
number against (expected battery model, work order status, cell count).
"""
import configparser
from pathlib import Path

import paths
from shared import app_version, battery_specs

CONFIG_FILE = paths.app_dir() / "config.ini"

DATABASE_DEFAULTS = {
    'host': '192.168.100.2',
    'port': '5432',
    'dbname': 'production_db',
    'user': 'seakuda',
    'password': '',
}

DETECTION_DEFAULTS = {
    # Which detection backend runs. See detector.py for what a backend is; the
    # keys below that only the YOLO backend reads (model_dir, weight, imgsz) are
    # ignored by a backend that does not use them.
    'method': 'yolo',
    'hold_seconds': '3',
    'camera_index': '1',
    'model_dir': 'models',
    'weight': 'best.pt',
    # 0 leaves whatever the camera driver offers (usually 640x480). The model resizes the
    # frame to imgsz, so a bigger capture only buys detail when imgsz grows with it.
    'frame_width': '0',
    'frame_height': '0',
    'imgsz': '640',
    # Fractions of the frame to keep: x0,y0,x1,y1. The default keeps everything. Cropping
    # before the model is the cheapest way to give each cell more pixels - it works with
    # the camera and imgsz left alone.
    'roi': '0,0,1,1',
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


def detector_method():
    """
    Name of the detection backend, lower-cased: `[detection] method`.

    A missing key means the YOLO backend, so a config.ini written before this
    setting existed keeps working. An unknown name is returned as it is - the
    caller refuses to start - because falling back would run a different method
    than the one the station revision claims.
    """
    return ((load_detection_config().get('method', 'yolo') or '').strip().lower()
            or 'yolo')


def revision():
    """
    The revision number this copy of the station runs: REVISION in version.txt.

    None when the line is absent or is not a whole number, and the Run tab refuses to
    start then: a result has to name the build and the settings behind it, or it cannot be
    told apart from one made under different limits. Deliberately no default - inventing a
    value would hide a station that was never released with a revision.
    """
    return app_version.revision(paths.app_dir())


def window_title():
    """The title bar: the app name followed by the revision in version.txt."""
    return app_version.window_title("Seakuda Polarity Checker", paths.app_dir())


def model_directory(section=None):
    """Absolute path of the folder holding the .pt models."""
    if section is None:
        section = load_detection_config()
    configured = Path(section.get('model_dir', 'models'))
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


def inference_size(section=None):
    """The square size the model resizes each frame to (imgsz).

    This is the other half of the resolution question: a 1280x720 capture fed to a 640
    model has no more pixels per cell than a 640 capture does, just less aliasing.
    """
    if section is None:
        section = load_detection_config()
    try:
        value = int(str(section.get('imgsz', '640')).strip())
    except (TypeError, ValueError):
        return 640
    return value if value > 0 else 640


def frame_roi():
    """(x0, y0, x1, y1) fractions of the frame to keep - (0, 0, 1, 1) is the whole frame.

    Cropping here, before anything else looks at the frame, means the preview, the images
    stored against a result and the model input all cover the same area - so what is
    trained and what runs cannot drift apart. Anything unusable falls back to the full
    frame, because a bad setting must not silently shrink what the station sees.
    """
    raw = str(load_detection_config().get('roi', '0,0,1,1')).strip()
    try:
        parts = [float(piece) for piece in raw.replace(';', ',').split(',')]
    except ValueError:
        return (0.0, 0.0, 1.0, 1.0)
    if len(parts) != 4:
        return (0.0, 0.0, 1.0, 1.0)
    x0, y0, x1, y1 = (min(max(value, 0.0), 1.0) for value in parts)
    if x1 - x0 < 0.1 or y1 - y0 < 0.1:
        return (0.0, 0.0, 1.0, 1.0)
    return (x0, y0, x1, y1)


def model_path(section=None):
    """
    Absolute path of the model selected in config.ini, or None when the
    [detection] weight setting is empty.

    "best.pt" is looked up inside model_dir, while "models/best.pt" is taken
    as relative to the program directory.
    """
    if section is None:
        section = load_detection_config()
    model = (section.get('weight') or '').strip()
    if not model:
        return None
    path = Path(model)
    if path.is_absolute():
        return path
    if path.parent != Path('.'):
        return paths.app_dir() / path
    return model_directory(section) / path
