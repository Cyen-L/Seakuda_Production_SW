"""Tests for the local result/ archive copy of a completed check.

Run with:  python test_archive.py
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import archive  # noqa: E402


class _TempResultDir:
    """Context manager that redirects archive.paths.result_dir to a throwaway folder."""

    def __enter__(self):
        self.root = tempfile.mkdtemp()
        self.result = Path(self.root) / "result"
        self._original = archive.paths.result_dir
        archive.paths.result_dir = lambda: self.result
        return str(self.result)

    def __exit__(self, *exc_info):
        archive.paths.result_dir = self._original
        shutil.rmtree(self.root, ignore_errors=True)


def test_a_pair_pass_stores_raw_and_marked_with_both_serials():
    """A two-pack pass names its archive pair after both serials, employee and check time."""
    with _TempResultDir() as folder:
        raw_path, marked_path = archive.archive_result(
            ("17000000000001", "17000000000002"), "E01", "2026-12-24 15:30:00",
            b"raw-bytes", b"marked-bytes")
        assert os.path.basename(raw_path) == "17000000000001_17000000000002_E01_261224153000_raw.jpg"
        assert os.path.basename(marked_path) == (
            "17000000000001_17000000000002_E01_261224153000_marked.jpg")
        with open(raw_path, "rb") as f:
            assert f.read() == b"raw-bytes"
        with open(marked_path, "rb") as f:
            assert f.read() == b"marked-bytes"


def test_a_single_serial_pass_names_only_that_serial():
    with _TempResultDir() as folder:
        raw_path, marked_path = archive.archive_result(
            ("17000000000001",), "E01", "2026-12-24 15:30:00", b"r", b"m")
        assert os.path.basename(raw_path) == "17000000000001_E01_261224153000_raw.jpg"
        assert os.path.basename(marked_path) == "17000000000001_E01_261224153000_marked.jpg"


def test_a_repeat_pass_gets_its_own_pair():
    """Same serials and timestamp again adds a numeric suffix instead of overwriting."""
    with _TempResultDir():
        first = archive.archive_result(("S1",), "E01", "2026-12-24 15:30:00", b"a", b"b")
        second = archive.archive_result(("S1",), "E01", "2026-12-24 15:30:00", b"c", b"d")
        assert os.path.basename(first[0]) == "S1_E01_261224153000_raw.jpg"
        assert os.path.basename(second[0]) == "S1_E01_261224153000_2_raw.jpg"
        assert os.path.basename(second[1]) == "S1_E01_261224153000_2_marked.jpg"


def test_a_missing_image_is_skipped():
    with _TempResultDir() as folder:
        raw_path, marked_path = archive.archive_result(
            ("S1",), "E01", "2026-12-24 15:30:00", None, b"m")
        assert raw_path is None
        assert os.path.exists(marked_path)
        assert not os.path.exists(os.path.join(folder, "S1_E01_261224153000_raw.jpg"))


if __name__ == '__main__':
    test_a_pair_pass_stores_raw_and_marked_with_both_serials()
    test_a_single_serial_pass_names_only_that_serial()
    test_a_repeat_pass_gets_its_own_pair()
    test_a_missing_image_is_skipped()
    print('ALL TESTS PASSED')
