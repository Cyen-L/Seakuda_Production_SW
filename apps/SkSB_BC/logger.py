# logger.py
"""Activity log for the BC assembly station, backed by the shared CSV writer."""
import os
import sys

# The shared package lives at the monorepo root. Add it to sys.path so the import
# works when running from source; build.bat passes the same folder via --paths so
# PyInstaller bundles it as well.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import paths  # noqa: E402
from shared.activity_log import HEADERS, ActivityLogger as _ActivityLogger  # noqa: E402

LOG_FILE = paths.data_dir() / "activity_log.csv"


class ActivityLogger(_ActivityLogger):
    """Activity log written under the application's data/ folder."""

    def __init__(self):
        """Point the shared logger at this station's data/activity_log.csv."""
        super().__init__(LOG_FILE)
