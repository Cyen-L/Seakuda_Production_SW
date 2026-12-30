"""Shared constants and config.ini helpers for the BS battery sorting station."""
# Import Libraries
import configparser
import os
import sys

# The shared package lives at the monorepo root. Add it to sys.path so `shared.*`
# imports work when running from source; build.bat passes the same folder via
# --paths so PyInstaller bundles it as well.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from shared import app_version  # noqa: E402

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


def config_path():
    """Absolute path of this station's config.ini."""

    return os.path.join(_app_base_dir(), 'config.ini')


def result_dir():
    """Folder for the local archive copy: one CSV per test plus summary.csv, kept for good."""

    return os.path.join(_app_base_dir(), 'result')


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


def revision():
    """
    The revision number this copy of the station runs: REVISION in version.txt.

    None when the line is absent or is not a whole number. The Record tab refuses to
    start a test then: a result row that cannot name the build and the settings behind it is
    exactly what revision tracking exists to prevent. Deliberately no default - inventing a
    value here would hide a station that was never released with a revision.
    """

    return app_version.revision(_app_base_dir())


def window_title():
    """The title bar: the app name followed by the revision in version.txt."""
    return app_version.window_title("AT526B Battery Tester", _app_base_dir())


def serial_settings():
    """
    This station's own [serial] pins, or {} when it has none.

    The shape of a serial is one shared constant (shared/serials.py); a station only
    overrides a length it must have. BS has never needed one, so this normally returns {}.
    """

    config = configparser.ConfigParser()
    config.read(os.path.join(_app_base_dir(), 'config.ini'), encoding='utf-8')
    return dict(config['serial']) if config.has_section('serial') else {}
