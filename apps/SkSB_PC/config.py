# config.py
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

DETECTION_DEFAULTS = {
    'hold_seconds': '3',
    'camera_index': '1',
    'model_dir': 'models',
    'weight': 'best.pt',
}

# Only units whose product uses this battery model may run the polarity check, and
# the work order has to be in this state. Both are read from the database:
# product.battery_model_id -> battery_model.name, and work_order.status.
EXPECTED_BATTERY_MODEL = "BAT360-8"
EXPECTED_WORK_ORDER_STATUS = "PROCESSING"

# Cells the detector's pattern is built for (10 + 11 + 7). The product row of the
# work order has to agree with it, otherwise the check would compare the pack
# against the wrong pattern. detection.py derives its PACK_SIZE from this.
EXPECTED_CELL_COUNT = 28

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

def model_directory():
    """Absolute path of the folder holding the .pt models."""
    configured = Path(load_detection_config().get('model_dir', 'models'))
    if configured.is_absolute():
        return configured
    return paths.app_dir() / configured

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
