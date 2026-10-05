# failure_note.py
"""Writes the explanation that travels with an export that was moved aside.

A file that leaves the day folder without being uploaded has to explain itself: the
serial numbers it was matched against live nowhere else, and days later nobody
remembers which batch it was. The note takes the name of the file it belongs to, so
picking up the export picks up its explanation too.

Plain text with "key: value" lines, in English, so no editor on the station has to
guess an encoding.
"""
import os
from datetime import datetime

# Fixed order, so two notes about two different exports read the same way.
NOTE_FIELDS = ('finished_at', 'outcome', 'product', 'employee_id', 'serials',
               'serials_entered_now', 'reason')


def note_path(moved_path):
    """Where the note for a file that was moved aside goes."""
    return os.path.splitext(moved_path)[0] + '.txt'


def write_note(moved_path, summary, **fields):
    """Write a note next to a file that was moved out of the day folder.

    moved_path: where the file ended up - the note is named after it, timestamped
                name and all, so a file that had to be renamed on a name clash still
                gets a matching note.
    summary:    one sentence in plain words saying what happened and what to do.
    Returns the path of the note. Raises OSError when it cannot be written.
    """
    unknown = sorted(set(fields) - set(NOTE_FIELDS))
    if unknown:
        raise ValueError(f'unknown note field(s): {", ".join(unknown)}')

    fields.setdefault('finished_at', datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S%z'))
    lines = [summary.rstrip(), '']
    lines.extend(f'{key}: {fields[key]}' for key in NOTE_FIELDS if key in fields)
    lines.append('')

    path = note_path(moved_path)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    return path
