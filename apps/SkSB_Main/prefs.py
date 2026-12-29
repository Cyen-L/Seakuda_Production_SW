# prefs.py
"""What the window remembers between runs: one QSettings for the whole app."""
from pathlib import Path

from PyQt5.QtCore import QSettings

SETTINGS_ORG = 'Seakuda'
SETTINGS_APP = 'Production DB Manager'


def settings():
    """The QSettings store for the whole application (window geometry, last tab, dirs)."""
    return QSettings(SETTINGS_ORG, SETTINGS_APP)


def last_dir(key):
    """The folder last used for this kind of file dialog, or '' when none is kept."""
    value = settings().value('dirs/' + key, '')
    return str(value) if value else ''


def remember_dir(key, path):
    """Remember the folder a file was saved to or chosen from."""
    settings().setValue('dirs/' + key, str(Path(path)))
