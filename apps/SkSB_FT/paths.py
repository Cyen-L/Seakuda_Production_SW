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
    Folder holding config.ini, the test steps and data/.

    When frozen by PyInstaller this is the folder of the executable; when
    running from source it is the folder of this file. Resolving it this way
    keeps config.ini and the test steps next to the executable instead of
    inside the packaged _internal folder.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def data_dir():
    """Folder for the runtime files: the activity log and run results."""
    return app_dir() / "data"


def result_dir():
    """
    Folder for the runs that are not going to the database.

    A station with the connection check off is being debugged on the bench, so its
    runs are not recorded - it keeps its runs here, one CSV per run, and nothing in
    this folder is ever uploaded.
    """
    return app_dir() / "result"


def resolve_app_path(value):
    """
    Resolve a path from config.ini.

    A relative path is taken against the application folder, so config.ini can
    name a file beside the executable ("test_steps/Foo v0.1.csv") and keep
    working when the release folder is copied to another station.
    """
    path = Path(str(value).strip())
    if path.is_absolute():
        return path
    return app_dir() / path
