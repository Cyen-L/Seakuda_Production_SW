# paths.py
"""Resolves where the application keeps its configuration and runtime files."""
import sys
from pathlib import Path


def app_dir():
    """
    Folder holding config.ini, models/ and data/.

    When frozen by PyInstaller this is the folder of the executable; when
    running from source it is the folder of this file. Resolving it this way
    keeps config.ini, models/ and the runtime data next to the executable
    instead of inside the packaged _internal folder.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def data_dir():
    """Folder for the runtime files: logs, caches and the offline queue."""
    return app_dir() / "data"
