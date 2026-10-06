import configparser
from paths import APP_DIR

CONFIG_FILE = APP_DIR / 'config.ini'

def load_config():
    config = configparser.ConfigParser()
    if not CONFIG_FILE.exists():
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
