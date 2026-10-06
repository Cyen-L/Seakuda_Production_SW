"""Code shared by the workstation applications in this monorepo.

Each application keeps its own folder, env/ and PyInstaller build; only modules
that are genuinely identical live here. Applications add the repository root to
sys.path (see their logger.py) and build.bat passes the root via --paths so
PyInstaller bundles this package too.
"""
