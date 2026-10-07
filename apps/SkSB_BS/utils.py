# Import Libraries
import configparser
import os
import sys

# The shared package lives at the monorepo root. Add it to sys.path so `shared.*`
# imports work when running from source; build.bat passes the same folder via
# --paths so PyInstaller bundles it as well.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# Define constants for serial communication parameters
BAUDRATES = [4800, 9600, 19200, 38400, 115200]
BYTESIZES = [5, 6, 7, 8]
PARITIES = ['NONE', 'EVEN', 'ODD', 'MARK', 'SPACE']
STOPBITS = [1, 1.5, 2]

# The stations write local wall-clock timestamps and the columns are timestamptz,
# so the session has to be told which zone that is. The server itself runs on UTC,
# which would read '2026-10-07 11:21:23' as 11:21 UTC and put every reading eight
# hours away from when it was taken.
STATION_TIMEZONE = 'Asia/Kuala_Lumpur'

# Define constants for measurement intervals and chart duration for data visualization
MEASURE_INTERVAL = 0.5
CHART_DURATION = 60
MAX_POINTS = int(CHART_DURATION / MEASURE_INTERVAL)

# Sub-folder of the application directory holding every local CSV data file:
# the offline caches, the upload queues, and the activity log.
DATA_DIR = 'data'


def _app_base_dir():
    """
    Return the directory that holds config.ini in both source and frozen builds.
    """

    # When frozen by PyInstaller, use the executable's directory; otherwise use this file's directory.
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def data_dir():
    """
    Return the folder that holds the application's local CSV data files.
    """

    return os.path.join(_app_base_dir(), DATA_DIR)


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
            'options': f'-c timezone={STATION_TIMEZONE}',
        }
    except (configparser.Error, ValueError):
        return None
