"""Database connection settings, read from config.ini next to the application.

config.ini lives beside the executable (see paths.app_dir) and carries a single
[database] section with host, port, dbname, user and password.
"""
import configparser
from paths import APP_DIR

CONFIG_FILE = APP_DIR / 'config.ini'

def load_config():
    """The [database] section of config.ini, writing a default file when none exists.

    The first run creates a config.ini pointing at the production server so the
    connection settings are visible (and editable) without reading the source.
    """
    config = configparser.ConfigParser()
    if not CONFIG_FILE.exists():
        config['database'] = {
            'host': '192.168.100.2',
            'port': '5432',
            'dbname': 'production_db',
            'user': 'seakuda',
            'password': ''
        }
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)
    else:
        config.read(CONFIG_FILE, encoding='utf-8')
    return config['database']
