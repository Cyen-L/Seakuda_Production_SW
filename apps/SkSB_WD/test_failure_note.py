"""Tests for the note that travels with an export moved aside, in failure_note.py.

The note is what explains a quarantined export days later, when the serial numbers
behind it are long forgotten, so its name and its fields are worth pinning down. It
runs against a throwaway folder under the system temp directory.

Run with:  python test_failure_note.py
"""

import os
import shutil
import tempfile

import failure_note


def _read(path):
    """Read a UTF-8 text file (a written note) back as one string."""
    with open(path, encoding='utf-8') as f:
        return f.read()


def test_the_note_takes_the_name_of_the_file_it_belongs_to():
    root = tempfile.mkdtemp(prefix='sksb_note_')
    try:
        moved = os.path.join(root, 'weld_20261005143022.xls')   # renamed on a clash
        note = failure_note.write_note(moved, 'Nope.', outcome='rejected')

        assert note == os.path.join(root, 'weld_20261005143022.txt'), note
        assert os.path.exists(note)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_the_summary_comes_first_and_the_fields_follow_in_a_fixed_order():
    root = tempfile.mkdtemp(prefix='sksb_note_')
    try:
        moved = os.path.join(root, 'weld.xls')
        note = failure_note.write_note(
            moved, 'This export has NOT been uploaded.',
            outcome='rejected', serials='A/B', reason='ValueError: no complete pack',
            employee_id='LOCAL', product='BAT360-8')

        text = _read(note)
        assert text.startswith('This export has NOT been uploaded.\n\n'), text
        order = [line.split(':')[0] for line in text.splitlines() if ': ' in line]
        wanted = [field for field in failure_note.NOTE_FIELDS if field in order]
        assert order == wanted, order
        assert 'serials: A/B' in text, text
        assert 'reason: ValueError: no complete pack' in text, text
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_the_time_is_filled_in_with_the_station_offset():
    root = tempfile.mkdtemp(prefix='sksb_note_')
    try:
        moved = os.path.join(root, 'weld.xls')
        note = failure_note.write_note(moved, 'Nope.', outcome='rejected')

        stamp = [line for line in _read(note).splitlines()
                 if line.startswith('finished_at: ')][0].split(': ', 1)[1]
        assert '+' in stamp or '-' in stamp[10:], stamp
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_a_field_the_note_does_not_know_is_refused():
    root = tempfile.mkdtemp(prefix='sksb_note_')
    try:
        moved = os.path.join(root, 'weld.xls')
        try:
            failure_note.write_note(moved, 'Nope.', nonsense='x')
        except ValueError as e:
            assert 'nonsense' in str(e), str(e)
        else:
            raise AssertionError('an unknown field was accepted')
        assert not os.path.exists(failure_note.note_path(moved)), 'no half-written note'
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == '__main__':
    test_the_note_takes_the_name_of_the_file_it_belongs_to()
    test_the_summary_comes_first_and_the_fields_follow_in_a_fixed_order()
    test_the_time_is_filled_in_with_the_station_offset()
    test_a_field_the_note_does_not_know_is_refused()
    print('ALL TESTS PASSED')
