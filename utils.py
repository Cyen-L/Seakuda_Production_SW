# Import Libraries
import configparser
import os
import sys

# Define constants for serial communication parameters
BAUDRATES = [4800, 9600, 19200, 38400, 115200]
BYTESIZES = [5, 6, 7, 8]
PARITIES = ['NONE', 'EVEN', 'ODD', 'MARK', 'SPACE']
STOPBITS = [1, 1.5, 2]

# Define constants for measurement intervals and chart duration for data visualization
MEASURE_INTERVAL = 0.5
CHART_DURATION = 60
MAX_POINTS = int(CHART_DURATION / MEASURE_INTERVAL)


def _app_base_dir():
    """
    Return the directory that holds config.ini in both source and frozen builds.
    """

    # When frozen by PyInstaller, use the executable's directory; otherwise use this file's directory.
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def load_db_config():
    """
    Read database settings from config.ini. Returns None if unavailable or invalid.
    """

    # Create a ConfigParser and attempt to read config.ini from the application directory.
    config = configparser.ConfigParser()
    if not config.read(os.path.join(_app_base_dir(), 'config.ini')):
        return None

    # Parse the database settings, returning None if any required value is missing or invalid.
    try:
        return {
            'host': config.get('database', 'host'),
            'port': config.getint('database', 'port'),
            'database': config.get('database', 'database'),
            'user': config.get('database', 'user'),
            'password': config.get('database', 'password'),
        }
    except (configparser.Error, ValueError):
        return None
