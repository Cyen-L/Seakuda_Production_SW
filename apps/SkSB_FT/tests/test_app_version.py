"""Checks shared/app_version.py: the app's version.txt reader and release writer."""
import re
import sys
import tempfile
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parents[1]
ROOT = APP_DIR.parents[1]
sys.path.insert(0, str(ROOT))

from shared import app_version  # noqa: E402


class VersionFileTests(unittest.TestCase):
    """version.txt parsing and the release copy build.bat writes beside the exe."""

    def setUp(self):
        """A temporary folder holding one version.txt."""
        self._temp = tempfile.TemporaryDirectory(prefix="app_version_")
        self.root = Path(self._temp.name)
        self.file = self.root / "version.txt"

    def tearDown(self):
        """Remove the temporary folder."""
        self._temp.cleanup()

    def test_reads_version_revision_and_title(self):
        """VERSION and REVISION come from their own lines; the title shows revision only."""
        self.file.write_text(
            "SkSB_HP - Seakuda HiPot Station\n"
            "VERSION = 1.2.0\n"
            "REVISION = 3\n"
            "\n"
            "Changelog (newest on top)\n",
            encoding="utf-8")

        self.assertEqual(app_version.version(self.root), "1.2.0")
        self.assertEqual(app_version.revision(self.root), 3)
        self.assertEqual(app_version.window_title("Seakuda HiPot Station", self.root),
                         "Seakuda HiPot Station Rev3")

    def test_missing_or_bad_revision_is_none(self):
        """No file, no REVISION line, or a non-integer all give None and no suffix."""
        self.assertIsNone(app_version.revision(self.root))
        self.assertEqual(app_version.window_title("Tool", self.root), "Tool")

        self.file.write_text("Tool\nVERSION = 1.0.0\nREVISION = v3\n", encoding="utf-8")
        self.assertIsNone(app_version.revision(self.root))

    def test_release_copy_carries_full_changelog_and_overridden_revision(self):
        """build.bat's release copy keeps the whole changelog and stamps the given revision."""
        self.file.write_text(
            "SkSB_FT - Seakuda Functional Test\n"
            "VERSION = 1.4.0\n"
            "REVISION = 1\n"
            "\n"
            "Changelog (newest on top)\n"
            "-------------------------\n"
            "1.4.0  2026-12-30\n"
            "  - Something changed.\n"
            "1.3.1  2026-12-28\n"
            "  - Earlier change.\n",
            encoding="utf-8")
        destination = self.root / "release" / "version.txt"

        app_version.write_release(self.file, destination,
                                  "Seakuda Functional Test - PCBA - 905051 - Rev2",
                                  "2", "2026-12-30")

        text = destination.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(
            "Seakuda Functional Test - PCBA - 905051 - Rev2\n"
            "VERSION = 1.4.0\n"
            "REVISION = 2\n"
            "Built 2026-12-30\n\n"))
        self.assertIn("Changelog (newest on top)", text)
        self.assertIn("  - Something changed.\n", text)
        self.assertIn("  - Earlier change.\n", text)
        self.assertEqual(app_version.revision(destination.parent), 2)


class RepoVersionFilesTests(unittest.TestCase):
    """Every app in this repository keeps VERSION and REVISION in its version.txt."""

    def test_every_app_version_file_has_version_and_revision(self):
        """All eight apps carry a valid VERSION and a whole-number REVISION."""
        for app_dir in sorted((ROOT / "apps").iterdir()):
            version_file = app_dir / app_version.VERSION_FILE
            if not version_file.is_file():
                continue
            self.assertRegex(app_version.version(app_dir), r"^\d+\.\d+\.\d+$",
                             f"{version_file} needs VERSION = x.y.z")
            self.assertIsNotNone(app_version.revision(app_dir),
                                 f"{version_file} needs REVISION = <n>")
            self.assertTrue(
                re.search(r"(?im)^Changelog \(newest on top\)",
                          version_file.read_text(encoding="utf-8")),
                f"{version_file} needs a changelog")


if __name__ == "__main__":
    unittest.main(verbosity=2)
