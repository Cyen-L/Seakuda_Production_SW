# paths.py
"""Resolves where the application keeps its configuration and runtime files."""
import os
import sys
from pathlib import Path

# The shared package lives at the monorepo root. Every module that needs it goes through
# paths (config.py imports this), so adding the root here means `shared.*` imports work
# from source as well as from a frozen build, where build.bat passes the same folder via
# --paths.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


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


def result_dir():
    """Folder for the local archive copy: raw and marked images per check, kept for good."""
    return app_dir() / "result"
