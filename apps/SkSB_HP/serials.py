# serials.py
"""The serial rules, which live in shared/serials.py.

This station checks the finished-product serial it scans against the same rules
BC and BS use, so they stay in the shared package and this module re-exports them.
It stays because the rest of this station imports them from here, and because it
is the one place that knows how to find the shared package from a plain
`python test_x.py`.
"""
import os
import sys

# The shared package lives at the monorepo root. Add it to sys.path so the import
# works when running from source; build.bat passes the same folder via --paths so
# PyInstaller bundles it as well.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from shared.serials import (            # noqa: E402,F401
    CONFIG_KEYS, DEFAULT_LENGTHS, DEFAULT_PREFIX_LENGTH, KIND_BATTERY, KIND_PART,
    KIND_PRODUCT, KINDS, SerialProblem, SerialRules, from_settings, line_rules,
)
