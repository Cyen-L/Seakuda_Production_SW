# paths.py
"""Resolves where the application keeps its configuration and runtime files."""
import sys
from pathlib import Path


def app_dir():
    """
    Folder holding config.ini and data/.

    When frozen by PyInstaller this is the folder of the executable; when
    running from source it is the folder of this file. Resolving it this way
    keeps config.ini and the runtime data next to the executable instead of
    inside the packaged _internal folder.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def data_dir():
    """Folder for the runtime files: logs and caches."""
    return app_dir() / "data"


def result_dir():
    """Folder for the local archive copy: one CSV per pass, kept for good."""
    return app_dir() / "result"
