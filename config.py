# config.py
import configparser
from pathlib import Path

CONFIG_FILE = 'config.ini'

def load_config():
    """
    Loads the database configuration from config.ini.
    """
    config = configparser.ConfigParser()
    if not Path(CONFIG_FILE).exists():
        # Default configuration if config.ini does not exist
        config['database'] = {
            'host': '192.168.100.2',
            'port': '5432',
            'dbname': 'production_db',
            'user': 'postgres',
            'password': 'SkSB1660'
        }
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            config.write(f)
    else:
        config.read(CONFIG_FILE, encoding='utf-8')
    
    return config['database']