"""Tests for the day-folder rules in scanner.py.

The welding machine writes its exports into one folder per day, named YYYY_MM_DD,
and the scanner only ever looks inside those. These tests pin down what counts as a
day folder, in which order work is picked up, and when a folder that a file has just
left is removed.

They run against a throwaway folder under the system temp directory, so they touch
neither the station's scan folder nor the database.

Run with:  python test_scanner.py
"""

import configparser
import os
import shutil
import tempfile
from datetime import datetime, timedelta

from scanner import (day_folder_names, list_pending, loose_files,
                     remove_empty_day_folders, scan_root, today_folder_name)


def _cfg(root):
    """A config that scans root. It is absolute, so resolve_path leaves it alone."""
    cfg = configparser.ConfigParser()
    cfg['Scan'] = {
        'folder': root,
        'file_pattern': '*.xls',
        'archive_folder': os.path.join(root, 'archive'),
        'failed_folder': os.path.join(root, 'failed'),
        'delete_after_process': 'false',
    }
    return cfg


def _touch(path):
    """Create an empty file (and its parent folders) at `path`."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('')


def _days_ago(count):
    """The name a day folder for `count` days before today would have."""
    return (datetime.now() - timedelta(days=count)).strftime('%Y_%m_%d')


def test_only_day_folders_are_found():
    root = tempfile.mkdtemp(prefix='sksb_scan_')
    try:
        for name in ('2026_09_30', '2026_10_01', '2026_10_02'):
            os.makedirs(os.path.join(root, name))
        # the tool's own folders, a folder of another layout and a plain file
        for other in ('archive', 'failed', 'orphan', 'processed', '2026-10-03',
                      '20261004', 'notes'):
            os.makedirs(os.path.join(root, other))
        _touch(os.path.join(root, 'loose.xls'))

        found = day_folder_names(root)
        assert found == ['2026_09_30', '2026_10_01', '2026_10_02'], found
        assert day_folder_names(os.path.join(root, 'not_there')) == []
        assert scan_root(_cfg(root)) == root
        assert list_pending(_cfg(root)) == []
        assert loose_files(_cfg(root)) == ['loose.xls']
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_work_is_taken_oldest_day_first():
    root = tempfile.mkdtemp(prefix='sksb_scan_')
    try:
        _touch(os.path.join(root, '2026_10_02', 'b.xls'))
        _touch(os.path.join(root, '2026_10_02', 'a.xls'))
        _touch(os.path.join(root, '2026_09_30', 'z.xls'))
        _touch(os.path.join(root, '2026_10_02', '~$a.xls'))
        _touch(os.path.join(root, '2026_10_02', '.hidden.xls'))
        _touch(os.path.join(root, '2026_10_02', 'nested', 'deep.xls'))
        _touch(os.path.join(root, 'loose.xls'))

        pending = [os.path.relpath(path, root) for path in list_pending(_cfg(root))]
        assert pending == [os.path.join('2026_09_30', 'z.xls'),
                           os.path.join('2026_10_02', 'a.xls'),
                           os.path.join('2026_10_02', 'b.xls')], pending
        assert loose_files(_cfg(root)) == ['loose.xls']
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_an_emptied_day_folder_is_removed():
    root = tempfile.mkdtemp(prefix='sksb_scan_')
    try:
        old = _days_ago(1)
        os.makedirs(os.path.join(root, old))
        os.makedirs(os.path.join(root, 'archive'))

        removed, errors = remove_empty_day_folders(_cfg(root))

        assert removed == [old], removed
        assert errors == [], errors
        assert not os.path.isdir(os.path.join(root, old))
        assert os.path.isdir(os.path.join(root, 'archive'))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_todays_folder_is_kept_even_when_empty():
    root = tempfile.mkdtemp(prefix='sksb_scan_')
    try:
        today = today_folder_name()
        os.makedirs(os.path.join(root, today))

        removed, errors = remove_empty_day_folders(_cfg(root))

        assert removed == [], removed
        assert os.path.isdir(os.path.join(root, today))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a_folder_that_still_holds_anything_is_kept():
    root = tempfile.mkdtemp(prefix='sksb_scan_')
    try:
        waiting = _days_ago(1)
        _touch(os.path.join(root, waiting, 'still_here.xls'))
        # a file that is not an export is not work, but the folder is not empty either
        other = _days_ago(2)
        _touch(os.path.join(root, other, 'readme.txt'))

        removed, errors = remove_empty_day_folders(_cfg(root))

        assert removed == [], removed
        assert os.path.isdir(os.path.join(root, waiting))
        assert os.path.isdir(os.path.join(root, other))
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == '__main__':
    test_only_day_folders_are_found()
    test_work_is_taken_oldest_day_first()
    test_an_emptied_day_folder_is_removed()
    test_todays_folder_is_kept_even_when_empty()
    test_a_folder_that_still_holds_anything_is_kept()
    print('ALL TESTS PASSED')
