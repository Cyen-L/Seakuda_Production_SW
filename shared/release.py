"""What a revision's settings snapshot is made of, and how a station checks its own.

A revision bundles the station's software with the settings it runs. `revision` holds a
readable snapshot of those settings plus its sha256; this module builds the same text from
the files on the station, so the two can be compared.

What is covered, and why only that
----------------------------------
Only settings that are the same on every machine running the same release:

  bs   nothing in config.ini - the limits and cell counts are battery_spec.json
  pc   [detection] hold_seconds and weight, plus battery_spec.json
  ft   variant.ini (test_type/model/revision) plus the program it names:
       the model folder, its limits and test_step/limits.csv, pinned by sha256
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
# FT has one release per program, so its settings are not in config.ini at all: they are
# the build's variant.ini plus the step table it names (see _ft_block / pinned_files).
COVERED = {
    'bs': {},
    'pc': {'detection': ('hold_seconds', 'weight')},
    'wd': {},
    'ft': {},
    'hp': {'test': None, 'hipot': None, 'ground': None},
}

# Stations whose judgement depends on shared/data/battery_spec.json.
SPEC_STATIONS = ('bs', 'pc')

# Stations whose process settings are the layout files rather than config.ini keys.
LAYOUT_STATIONS = ('wd',)

# How many FT programs this module knows about: one ledger station per program, code
# 'ft-<test_type>-<model>' (ft-pcba-905051). The old global code 'ft' remains for the
# results written before the split.
FT_PREFIX = 'ft-'

# The build's identity, beside config.ini. Its keys are the program and revision the
# ledger row describes.
VARIANT_FILE = 'variant.ini'
VARIANT_SECTION = 'build'


def family(station):
    """
    The station family a code belongs to: 'ft-pcba-905051' -> 'ft'.

    The ledger keys a row by (station, ver), and FT issues one number per program, so
    the station code carries the program. Everything that decides *what is covered*
    (sections, pinned files) is per family; everything that names the row is the code.
    """
    code = (station or '').strip().lower()
    if code in COVERED:
        return code
    if code.startswith(FT_PREFIX) and len(code) > len(FT_PREFIX):
        return 'ft'
    raise ValueError(f"unknown station {station!r}; expected one of {sorted(COVERED)} "
                     f"or an FT program code such as 'ft-pcba-905051'")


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
    """sha256 hex of a file's bytes, or None when it cannot be read (e.g. absent)."""
    try:
        with open(path, 'rb') as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def _variant_values(root):
    """{key: value} from <root>/variant.ini's [build], lower-cased keys, or None."""
    path = os.path.join(root, VARIANT_FILE)
    if not os.path.isfile(path):
        return None
    values = {}
    try:
        with open(path, encoding='utf-8') as f:
            in_section = False
            for raw in f:
                line = raw.strip()
                if line.startswith('[') and line.endswith(']'):
                    in_section = line[1:-1].strip().lower() == VARIANT_SECTION
                    continue
                if in_section and '=' in line and not line.startswith((';', '#')):
                    key, value = line.split('=', 1)
                    values[key.strip().lower()] = value.strip()
    except OSError:
        return None
    return values or None


def variant_values(config_path):
    """{key: value} from the variant.ini beside config.ini, or None when absent."""
    return _variant_values(_app_root(config_path))


def _ft_program_files(root, values):
    """The files an FT program's judgement comes from: its table, pictures, limits."""
    test_type = (values.get('test_type') or '').strip()
    model = (values.get('model') or '').strip()
    files = []
    if test_type and model:
        folder = os.path.join(root, 'test_step', test_type, model)
        relative = f'test_step/{test_type}/{model}'
        if os.path.isdir(folder):
            try:
                names = sorted(n for n in os.listdir(folder)
                               if os.path.isfile(os.path.join(folder, n)))
            except OSError:
                names = []
            files += [(f'{relative}/{name}', _file_digest(os.path.join(folder, name)))
                      for name in names]
        else:
            flat = os.path.join(root, 'test_step', test_type, f'{model}.csv')
            if os.path.isfile(flat):
                files.append((f'test_step/{test_type}/{model}.csv', _file_digest(flat)))
    limits = os.path.join(root, 'test_step', 'limits.csv')
    if os.path.isfile(limits):
        files.append(('test_step/limits.csv', _file_digest(limits)))
    return files


def pinned_files(config_path, station):
    """[(name, sha256 or None)] for the files this station's settings live in."""
    root = _app_root(config_path)
    code = (station or '').strip().lower()
    family_name = family(code)
    files = []
    if family_name in SPEC_STATIONS:
        # battery_specs knows where its data file is, in a source checkout and in a frozen
        # build alike (build.bat ships shared\data with every release).
        files.append((battery_specs.DATA_FILE.name, _file_digest(battery_specs.DATA_FILE)))

    if family_name in LAYOUT_STATIONS:
        layout_dir = os.path.join(root, PRODUCTS_DIR)
        try:
            names = sorted(n for n in os.listdir(layout_dir) if n.lower().endswith('.json'))
        except OSError:
            names = []
        files += [(f'{PRODUCTS_DIR}/{name}', _file_digest(os.path.join(layout_dir, name)))
                  for name in names]

    if family_name == 'ft':
        # The build's identity and the program it runs. Both are what a release *is*;
        # an edit to either without a new revision is exactly the drift this catches.
        files.append((VARIANT_FILE, _file_digest(os.path.join(root, VARIANT_FILE))))
        values = _variant_values(root)
        if values:
            files += _ft_program_files(root, values)
    return files


def _ft_block(root):
    """The variant.ini values as the snapshot text, so two programs never hash alike."""
    values = _variant_values(root)
    if values is None:
        return ['# [build] variant.ini not present']
    lines = ['# [build] variant.ini']
    for key in ('test_type', 'model', 'revision'):
        lines.append(f'{key} = {values.get(key, "")}')
    return lines


def settings_text(config_path, station):
    """The canonical settings snapshot for one station."""
    code = (station or '').strip().lower()
    family_name = family(code)
    root = _app_root(config_path)

    sections = _read_sections(config_path)
    lines = [f'# settings snapshot for station {code}']

    files = pinned_files(config_path, code)
    if files:
        lines.append('# files this build runs (pinned by sha256):')
        for name, digest in files:
            lines.append(f'#   {name} {digest or "(missing)"}')
    lines.append('')

    for name, spec in COVERED[family_name].items():
        lines.extend(_section_block(name, spec, sections))
        lines.append('')

    if family_name == 'ft':
        lines.extend(_ft_block(root))
        lines.append('')

    if not files and not COVERED[family_name]:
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
    ver: the revision number, as written in version.txt (a string of digits or an int).
    """
    code = (station or '').strip().lower()
    if not ver:
        return None                       # the station refuses to test without one anyway
    try:
        family(code)
    except ValueError:
        return None
    try:
        number = int(str(ver).strip())
    except ValueError:
        return (f"version.txt REVISION is {ver!r}, which is not a number - revisions are "
                f"counted per station as 1, 2, 3 ... (db/docs/revision_policy.md)")
    cur.execute('SELECT settings_sha256 FROM revision WHERE station = %s AND ver = %s',
                (code, number))
    row = cur.fetchone()
    if row is None:
        return (f"revision {number} of this station is not registered in the revision "
                f"ledger - the settings it runs have no record; register the release "
                f"(db/docs/revision_policy.md)")
    recorded = row[0]
    if not recorded:
        return None
    current, _ = fingerprint(config_path, code)
    if current != recorded:
        return (f"this station's settings do not match what revision {number} recorded "
                f"(local {current[:12]}, ledger {recorded[:12]}) - the step table, a limit "
                f"or variant.ini was edited without releasing a revision")
    return None
