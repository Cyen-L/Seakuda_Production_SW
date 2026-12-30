"""Reads an app's version.txt: its version, revision and changelog.

version.txt sits in the app folder - beside config.ini in a source checkout and beside
the exe in a release. build.bat reads VERSION and REVISION from it, then writes the whole
file (title, VERSION, REVISION, Built date and the changelog) into the release folder and
stamps the built package's revision on the REVISION line (FT uses the program's own number
from variants.csv).

A station takes the revision it records from that file only, and its window title shows
just the revision. Run this module as a script to write a release copy:

    python shared/app_version.py version.txt release/<Name>/version.txt \
        --title "<release folder name>" --revision 1 --built 2026-12-30
"""

import argparse
import os


VERSION_FILE = 'version.txt'


def _value(app_dir, key):
    """The value after `KEY =` in <app_dir>/version.txt, or '' when absent."""
    path = os.path.join(str(app_dir), VERSION_FILE)
    try:
        with open(path, encoding='utf-8') as f:
            for raw in f:
                name, sep, value = raw.partition('=')
                if sep and name.strip().upper() == key:
                    return value.strip()
    except OSError:
        pass
    return ''


def version(app_dir):
    """The app version (x.y.z) recorded in <app_dir>/version.txt, or ''."""
    return _value(app_dir, 'VERSION')


def revision_text(app_dir):
    """The REVISION value as written in <app_dir>/version.txt, or ''."""
    return _value(app_dir, 'REVISION')


def revision(app_dir):
    """The revision number in <app_dir>/version.txt, or None when absent/not a whole number."""
    text = revision_text(app_dir)
    return int(text) if text.isdigit() else None


def revision_suffix(app_dir):
    """' Rev<N>' for the window title, or '' when no revision is recorded."""
    number = revision(app_dir)
    return f' Rev{number}' if number else ''


def window_title(name, app_dir):
    """The title bar text: the app name followed by the revision it runs."""
    return name + revision_suffix(app_dir)


def _changelog_start(lines):
    """Index of the Changelog heading, or the first line after the key/value header."""
    for index, line in enumerate(lines):
        if line.strip().lower().startswith('changelog'):
            return index
    index = 1
    while index < len(lines) and ('=' in lines[index] or not lines[index].strip()):
        index += 1
    return index


def write_release(source_path, dest_path, title, revision_number, built):
    """Write the release copy of a version.txt: title, VERSION, REVISION, Built, changelog.

    `revision_number` overrides the source's REVISION line - FT builds take the program's
    own revision from variants.csv. Everything from the changelog heading down is copied
    verbatim, so a release carries the complete history.
    """
    with open(source_path, encoding='utf-8') as f:
        lines = f.read().splitlines()

    version_text = ''
    body_start = None
    for index, line in enumerate(lines):
        name, sep, value = line.partition('=')
        if sep and name.strip().upper() == 'VERSION':
            version_text = value.strip()
        elif sep and name.strip().upper() == 'REVISION':
            continue
        if index > 0 and line.strip().lower().startswith('changelog'):
            body_start = index
            break
    if not version_text:
        raise ValueError(f'no "VERSION = x.y.z" line in {source_path}')
    if body_start is None:
        body_start = _changelog_start(lines)

    out = [title, f'VERSION = {version_text}', f'REVISION = {revision_number}']
    if built:
        out.append(f'Built {built}')
    out.append('')
    out.extend(lines[body_start:])

    folder = os.path.dirname(os.path.abspath(dest_path))
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(dest_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(out).rstrip('\n') + '\n')


def main(argv=None):
    """CLI used by build.bat to write the release copy beside the exe."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', help='the app source version.txt')
    parser.add_argument('dest', help='the release version.txt to write')
    parser.add_argument('--title', required=True, help='release folder / app title')
    parser.add_argument('--revision', required=True, help='revision number to stamp in')
    parser.add_argument('--built', default='', help='build date (yyyy-MM-dd)')
    args = parser.parse_args(argv)
    write_release(args.source, args.dest, args.title, args.revision, args.built)


if __name__ == '__main__':
    main()
