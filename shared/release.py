"""What a revision's settings snapshot is made of, and how a station checks its own.

A revision bundles the station's software with the settings it runs. `revision` holds a
readable snapshot of those settings plus its sha256; this module builds the same text from
the files on the station, so the two can be compared.

What is covered, and why only that
----------------------------------
Only settings that are the same on every machine running the same release:

  bs   nothing in config.ini - the limits and cell counts are battery_spec.json
  pc   [detection] hold_seconds and weight, plus battery_spec.json
  ft   the whole [test] section
  hp   [test], [hipot] and [ground] in full
  wd   the product layout files, products/*.json

Deliberately NOT covered: paths and rig bindings ([Scan] folders, products dir, run log
file, camera_index, COM ports, database credentials, employee filters). Those differ per
machine on purpose, and a fingerprint that includes them would warn about every station
that is set up correctly. What they describe is the machine, not the test.

The point of the comparison is drift: someone edits a limit or a test program without
releasing anything, and from then on the result rows name a revision whose recorded
settings are not the ones that produced them. A station cannot refuse to start over that -
it has to run with the database down, and stopping the line over a paperwork gap costs more
than it saves - so it reports the mismatch and carries on.

Same text in, same hash out: the release tooling and the station must both call
settings_text(); never hand-build the text.
"""

import hashlib
import os

from shared import battery_specs

PRODUCTS_DIR = 'products'      # WD's layout files live here, next to config.ini

# Per station: {section: (keys,) | None}. None means the whole section verbatim (comments
# included, passwords redacted); a tuple means only those keys, as "key = value" lines.
COVERED = {
    'bs': {},
    'pc': {'detection': ('hold_seconds', 'weight')},
    'wd': {},
    'ft': {'test': None},
    'hp': {'test': None, 'hipot': None, 'ground': None},
}

# Stations whose judgement depends on shared/data/battery_spec.json.
SPEC_STATIONS = ('bs', 'pc')

# Stations whose process settings are the layout files rather than config.ini keys.
LAYOUT_STATIONS = ('wd',)

# Stations whose settings are files *named* by config.ini: (section, keys). Those files
# are pinned by hash like the battery spec is, because "which step table did this build
# run" is the same kind of question - and a limit edited in the file would otherwise never
# show up as drift.
CONFIG_FILES = {
    'ft': ('test', ('steps_csv', 'limits_csv')),
}


def _config_values(config_path, section):
    """{key: value} for one section, keys lower-cased (configparser's rule)."""
    values = {}
    keep = False
    try:
        with open(config_path, encoding='utf-8') as f:
            for raw in f:
                line = raw.strip()
                if line.startswith('[') and line.endswith(']'):
                    keep = line[1:-1].strip().lower() == section.lower()
                    continue
                if keep and '=' in line and not line.startswith((';', '#')):
                    key, value = line.split('=', 1)
                    values[key.strip().lower()] = value.strip()
    except OSError:
        return {}
    return values


def _app_root(config_path):
    """The folder config.ini sits in - the root of everything else this module reads."""
    return os.path.dirname(os.path.abspath(config_path))


def _read_sections(config_path):
    """[(lower-cased section name, [lines])] in file order."""
    out = []
    current = None
    try:
        with open(config_path, encoding='utf-8') as f:
            for raw in f:
                line = raw.rstrip('\r\n')
                if line.startswith('[') and line.endswith(']'):
                    current = (line[1:-1].strip().lower(), [])
                    out.append(current)
                elif current is not None:
                    current[1].append(line)
    except OSError:
        return []
    return out


def _section_block(name, spec, sections):
    """The rendered block for one covered section, or a comment saying it is absent."""
    body = next((lines for section, lines in sections if section == name.lower()), None)
    if body is None:
        return [f'# [{name}] not present']

    if spec is None:
        kept = body
    else:
        kept = []
        for line in body:
            key = line.split('=', 1)[0].strip().lower() if '=' in line else None
            if key in {k.lower() for k in spec}:
                kept.append(line)
        if not kept:
            return [f'# [{name}] none of {", ".join(spec)} is set']

    return [f'[{name}]'] + _redact(kept)


def _redact(lines):
    """Mask password lines: the snapshot is exported and compared, never used to log in."""
    out = []
    for line in lines:
        if line.split('=', 1)[0].strip().lower() == 'password':
            out.append('password = ***')
        else:
            out.append(line)
    return out


def _file_digest(path):
    try:
        with open(path, 'rb') as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def pinned_files(config_path, station):
    """[(name, sha256 or None)] for the files this station's settings live in."""
    root = _app_root(config_path)
    files = []
    if station in SPEC_STATIONS:
        # battery_specs knows where its data file is, in a source checkout and in a frozen
        # build alike (build.bat ships shared\data with every release).
        files.append((battery_specs.DATA_FILE.name, _file_digest(battery_specs.DATA_FILE)))

    if station in LAYOUT_STATIONS:
        layout_dir = os.path.join(root, PRODUCTS_DIR)
        try:
            names = sorted(n for n in os.listdir(layout_dir) if n.lower().endswith('.json'))
        except OSError:
            names = []
        files += [(f'{PRODUCTS_DIR}/{name}', _file_digest(os.path.join(layout_dir, name)))
                  for name in names]

    settings = CONFIG_FILES.get(station)
    if settings:
        section, keys = settings
        values = _config_values(config_path, section)
        for key in keys:
            relative = (values.get(key) or '').strip()
            if not relative:
                continue
            path = relative if os.path.isabs(relative) else os.path.join(root, relative)
            files.append((relative, _file_digest(path)))
    return files


def settings_text(config_path, station):
    """The canonical settings snapshot for one station."""
    station = (station or '').strip().lower()
    if station not in COVERED:
        raise ValueError(f'unknown station {station!r}; expected one of {sorted(COVERED)}')

    sections = _read_sections(config_path)
    lines = [f'# settings snapshot for station {station}']

    files = pinned_files(config_path, station)
    if files:
        lines.append('# files this build runs (pinned by sha256):')
        for name, digest in files:
            lines.append(f'#   {name} {digest or "(missing)"}')
    lines.append('')

    for name, spec in COVERED[station].items():
        lines.extend(_section_block(name, spec, sections))
        lines.append('')

    if not files and not COVERED[station]:
        lines.append('# nothing in config.ini defines this station\'s test')

    return '\n'.join(lines).rstrip('\n') + '\n'


def fingerprint(config_path, station):
    """(sha256 hex, text) for one station's current settings."""
    text = settings_text(config_path, station)
    return hashlib.sha256(text.encode('utf-8')).hexdigest(), text


def check_ledger(cur, station, ver, config_path):
    """None when the running settings match the ledger, else a message for the operator.

    cur: an open cursor on production_db. Reuses the caller's connection on purpose - every
    station already has one open when it refreshes its cache.
    ver: the number from config.ini, as written there (a string of digits or an int).
    """
    station = (station or '').strip().lower()
    if not ver:
        return None                       # the station refuses to test without one anyway
    if station not in COVERED:
        return None
    try:
        number = int(str(ver).strip())
    except ValueError:
        return (f"config.ini revision is {ver!r}, which is not a number - revisions are "
                f"counted per station as 1, 2, 3 ... (db/docs/revision_policy.md)")
    cur.execute('SELECT settings_sha256 FROM revision WHERE station = %s AND ver = %s',
                (station, number))
    row = cur.fetchone()
    if row is None:
        return (f"revision {number} of this station is not registered in the revision "
                f"ledger - the settings it runs have no record; register the release "
                f"(db/docs/revision_policy.md)")
    recorded = row[0]
    if not recorded:
        return None
    current, _ = fingerprint(config_path, station)
    if current != recorded:
        return (f"this station's settings do not match what revision {number} recorded "
                f"(local {current[:12]}, ledger {recorded[:12]}) - a test setting or a "
                f"layout file was edited without releasing a revision")
    return None
