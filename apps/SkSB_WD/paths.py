# paths.py
"""Resolves where the application keeps its configuration and runtime files."""
import os
import sys

# The shared package lives at the monorepo root. Every module that needs it goes through
# paths (config.py imports this), so adding the root here means `shared.*` imports work
# from source as well as from a frozen build, where build.bat passes the same folder via
# --paths.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

def app_dir():
    """
    Folder holding config.ini, products/ and scan/.

    When frozen by PyInstaller this is the folder of the executable; when running
    from source it is the folder of this file. Resolving it this way keeps the
    runtime files next to the executable instead of inside the packaged _internal
    folder, which is where the entry script's __file__ points once frozen.
    """
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

BASE_DIR = app_dir()
CONFIG_FILE = os.path.join(BASE_DIR, 'config.ini')

def resolve_path(p):
    """Relative path -> absolute path based on the config.ini directory."""
    if not p:
        return p
    if os.path.isabs(p):
        return p
    return os.path.normpath(os.path.join(BASE_DIR, p))