"""Tests for the local run log in run_log.py.

The run log is the only place a batch's serial numbers are written down, so what it
puts in the file - header once, one line per run, the station's offset on the
timestamp - is worth pinning down. It runs against a throwaway file under the system
temp directory.

Run with:  python test_run_log.py
"""

import configparser
import csv
import os
import shutil
import tempfile

import run_log


def _cfg(path):
    """A minimal config whose run log points at `path`."""
    cfg = configparser.ConfigParser()
    cfg['App'] = {'run_log_file': path}
    return cfg


def _rows(path):
    """Every CSV row of the run log file as lists of strings."""
    with open(path, newline='', encoding='utf-8') as f:
        return list(csv.reader(f))


def test_the_first_run_writes_the_header_and_one_line():
    root = tempfile.mkdtemp(prefix='sksb_runlog_')
    try:
        path = os.path.join(root, 'run_log.csv')
        run_log.append_run(_cfg(path), outcome='uploaded', file='a.xls',
                           serials='A/B', employee_id='LOCAL', units='A, B',
                           passed='pass/pass', rows='224')

        rows = _rows(path)
        assert rows[0] == list(run_log.COLUMNS), rows[0]
        assert len(rows) == 2, rows

        record = dict(zip(run_log.COLUMNS, rows[1]))
        assert record['outcome'] == 'uploaded', record
        assert record['file'] == 'a.xls', record
        assert record['serials'] == 'A/B', record
        assert record['units'] == 'A, B', record
        assert record['passed'] == 'pass/pass', record
        assert record['rows'] == '224', record
        # the offset belongs on the timestamp: it is what the stored times were read with
        assert '+' in record['finished_at'] or '-' in record['finished_at'][10:], record
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_the_header_is_written_only_once():
    root = tempfile.mkdtemp(prefix='sksb_runlog_')
    try:
        path = os.path.join(root, 'run_log.csv')
        for outcome in ('uploaded', 'rejected', 'no_file'):
            run_log.append_run(_cfg(path), outcome=outcome)

        rows = _rows(path)
        assert len(rows) == 4, rows
        assert rows[0] == list(run_log.COLUMNS), rows[0]
        assert [row[3] for row in rows[1:]] == ['uploaded', 'rejected', 'no_file'], rows
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_fields_left_out_are_empty_and_unknown_fields_are_refused():
    root = tempfile.mkdtemp(prefix='sksb_runlog_')
    try:
        path = os.path.join(root, 'run_log.csv')
        run_log.append_run(_cfg(path), outcome='no_file')

        record = dict(zip(run_log.COLUMNS, _rows(path)[1]))
        assert record['detail'] == '', record
        assert record['serials'] == '', record

        try:
            run_log.append_run(_cfg(path), nonsense='x')
        except ValueError as e:
            assert 'nonsense' in str(e), str(e)
        else:
            raise AssertionError('an unknown field was accepted')
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_the_default_location_is_used_when_the_key_is_missing():
    cfg = configparser.ConfigParser()
    cfg['App'] = {}
    assert run_log.log_path(cfg).endswith('run_log.csv'), run_log.log_path(cfg)


if __name__ == '__main__':
    test_the_first_run_writes_the_header_and_one_line()
    test_the_header_is_written_only_once()
    test_fields_left_out_are_empty_and_unknown_fields_are_refused()
    test_the_default_location_is_used_when_the_key_is_missing()
    print('ALL TESTS PASSED')
