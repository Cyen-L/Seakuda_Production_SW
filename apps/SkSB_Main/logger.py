# logger.py
"""Activity log for the DB manager, backed by the shared CSV writer."""
import os
import sys

# The shared package lives at the monorepo root. Add it to sys.path so the import
# works when running from source; build.bat passes the same folder via --paths so
# PyInstaller bundles it as well.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from paths import APP_DIR  # noqa: E402
from shared.activity_log import HEADERS, ActivityLogger as _ActivityLogger  # noqa: E402

LOG_FILE = APP_DIR / "activity_log.csv"


class ActivityLogger(_ActivityLogger):
    """Activity log written next to the application (with config.ini)."""

    def __init__(self):
        """Open (creating if needed) activity_log.csv beside config.ini."""
        super().__init__(LOG_FILE)
