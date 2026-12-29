"""Print - or write - the revision ledger row for one station's release.

A revision is a station's software plus the test settings it runs. Three of the values in
its ledger row cannot be typed without guessing:

  git_ref         the commit the build came from        -> read from git
  settings_sha256 the fingerprint of the settings       -> shared/release.py
  app_version     the app's own version                 -> apps/<App>/version.txt

so this script reads all three and prints the INSERT that db/docs/revision_policy.md step
(2) asks for. Nothing is written unless --apply is given, and even then a row that already
exists for (station, ver) is left alone.

    env\\Scripts\\python.exe db/ops/register_revision.py ft ^
        --changes "902051: limits.csv MB_V_MIN 3.20 -> 3.25"

FT is released one program at a time, so its ledger station is the program, not the app:
'ft-pcba-905051'. Register one from the release folder it was built into - the folder
carries both the settings that were shipped and the variant.ini that names the revision:

    env\\Scripts\\python.exe db/ops/register_revision.py ft-pcba-905051 ^
        --release "release/Seakuda Functional Test - PCBA - 905051 - Rev1" --changes "limits.csv MB_V_MIN 3.20 -> 3.25"

released_at defaults to now, but the ledger means "when the build entered production", not
"when this row was typed" - pass --released-at when those differ. The row is written as
`seakuda` (the DB Manager's role), the only one allowed to write the ledger: the station
roles have SELECT only.

BC has no [app] revision in its config.ini (it registers a release but never stamps one on
item/composition), so it needs --ver.
"""

import argparse
import configparser
import os
import re
import subprocess
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from shared import release  # noqa: E402

# Station code -> application folder, so the script can find each app's version.txt.
APP_NAMES = {
    'bs': 'SkSB_BS',
    'pc': 'SkSB_PC',
    'wd': 'SkSB_WD',
    'bc': 'SkSB_BC',
    'ft': 'SkSB_FT',
    'hp': 'SkSB_HP',
}
DEFAULT_DB_CONFIG = os.path.join(ROOT, 'apps', 'SkSB_Main', 'config.ini')
VERSION_RE = re.compile(r'^\d+\.\d+\.\d+$')
# Dollar-quote tag wrapping the --changes text, so quotes in it need no escaping.
VALUE_QUOTE = '$chg$'


def is_ft_variant(station):
    """True for a per-program FT code (ft-pcba-905051) rather than a whole-app station."""
    return station.startswith('ft-') and len(station) > 3


def station_family(station):
    """The app a station code belongs to: 'ft-pcba-905051' -> 'ft'."""
    return 'ft' if is_ft_variant(station) else station


def read_app_version(station):
    """The app's own version from apps/<App>/version.txt, or stop."""
    path = os.path.join(ROOT, 'apps', APP_NAMES[station_family(station)], 'version.txt')
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                if line.strip().upper().startswith('VERSION'):
                    value = line.split('=', 1)[1].strip()
                    if VERSION_RE.match(value):
                        return value
                    break
    except OSError:
        pass
    raise SystemExit(f'no "VERSION = x.y.z" line in {path} - fix that file first')


def read_revision(config_path, station):
    """The revision number this release names, as text.

    FT reads [build] revision from variant.ini; every other station reads [app] revision
    from config.ini. Deliberately no default: a revision is a release, not a guess.
    """
    parser = configparser.ConfigParser(interpolation=None)
    if is_ft_variant(station):
        variant_path = os.path.join(os.path.dirname(os.path.abspath(config_path)),
                                    release.VARIANT_FILE)
        parser.read(variant_path, encoding='utf-8')
        for section in parser.sections():
            if section.strip().lower() == release.VARIANT_SECTION:
                return parser[section].get('revision', '').strip()
        return ''

    parser.read(config_path, encoding='utf-8')
    for section in parser.sections():
        if section.strip().lower() == 'app':
            return parser[section].get('revision', '').strip()
    return ''


def check_variant(station, config_path):
    """Stop when the release folder is not the program this station code names."""
    values = release.variant_values(config_path)
    if values is None:
        raise SystemExit(f'no {release.VARIANT_FILE} beside {config_path} - '
                         f'an FT program is registered from its release folder')
    expected = f"ft-{(values.get('test_type') or '').lower()}-{(values.get('model') or '')}"
    if expected != station:
        raise SystemExit(f'{config_path} is the release of {expected}, not {station} - '
                         f'pass the folder that built {station}')
    return values


def git_state():
    """(short HEAD, porcelain output) for the repository this script lives in."""
    def git(*args):
        """Run a git subcommand against the repository root and capture its output."""
        return subprocess.run(['git', '-C', ROOT, *args],
                              capture_output=True, text=True)

    head = git('rev-parse', '--short=7', 'HEAD')
    if head.returncode != 0:
        raise SystemExit('not a git checkout - pass --git-ref explicitly')
    dirty = git('status', '--porcelain', '--untracked-files=no').stdout.strip()
    return head.stdout.strip(), dirty


def db_settings(config_path):
    """Connection settings from a config.ini - [database], or WD's [PostgreSQL]."""
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(config_path, encoding='utf-8')
    section = next((s for s in parser.sections()
                    if s.strip().lower() in ('database', 'postgresql')), None)
    if section is None:
        raise SystemExit(f'no [database] / [PostgreSQL] section in {config_path}')
    section = parser[section]
    return {
        'host': section.get('host', 'localhost'),
        'port': section.get('port', '5432'),
        'dbname': section.get('dbname', 'production_db'),
        'user': section.get('user', 'seakuda'),
        'password': section.get('password', ''),
    }


def insert_sql(station, ver, released_at, git_ref, sha256, app_version, changes):
    """The idempotent INSERT statement for one revision ledger row."""
    sha = f"'{sha256}'" if sha256 else 'NULL'
    return (
        'INSERT INTO public.revision\n'
        '       (station, ver, released_at, git_ref, settings_sha256, app_version, changes)\n'
        f"VALUES ('{station}', {ver}, '{released_at}', '{git_ref}',\n"
        f'        {sha}, {chr(39)}{app_version}{chr(39)},\n'
        f'        {VALUE_QUOTE}{changes}{VALUE_QUOTE})\n'
        'ON CONFLICT (station, ver) DO NOTHING;\n'
    )


def apply_statement(statement, connection):
    """Run the INSERT as seakuda; report whether the row was new."""
    try:
        import psycopg2
    except ImportError:
        raise SystemExit('psycopg2 is not installed in this interpreter - '
                         'env\\Scripts\\python.exe carries it')

    conn = psycopg2.connect(host=connection['host'], port=connection['port'],
                            dbname=connection['dbname'], user=connection['user'],
                            password=connection['password'])
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT 1 FROM information_schema.columns"
                        " WHERE table_schema = 'public' AND table_name = 'revision'"
                        "   AND column_name = 'app_version'")
            if cur.fetchone() is None:
                raise SystemExit('revision.app_version is missing - run '
                                 'db/sql/migrations/revision_app_version_migration.sql first')
            cur.execute(statement)
            return cur.rowcount
    finally:
        conn.close()


def main():
    """Build the ledger row from the release folder and, with --apply, insert it."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('station',
                        help='station code: bs / pc / wd / bc / ft / hp, or an FT program '
                             'such as ft-pcba-905051')
    parser.add_argument('--changes', required=True,
                        help='what moved since the previous revision of this station, '
                             'one or two lines')
    parser.add_argument('--released-at',
                        help='when it enters production (default: now, local time). '
                             'Pass e.g. "2026-11-07 08:00+08" when that is a different time')
    parser.add_argument('--git-ref', help='commit or tag it was built from (default: git HEAD)')
    parser.add_argument('--ver', help='revision number (default: [build] revision in '
                                      'variant.ini, or [app] revision in config.ini; '
                                      'required for bc, which has no such setting)')
    parser.add_argument('--release', help='FT only: the release folder that was built '
                                          '("release/Seakuda Functional Test - PCBA - 905051 - Rev1")')
    parser.add_argument('--config', help='default apps/<App>/config.ini')
    parser.add_argument('--db-config', default=DEFAULT_DB_CONFIG,
                        help='config.ini to take the connection from '
                             '(default: apps/SkSB_Main/config.ini, role seakuda)')
    parser.add_argument('--apply', action='store_true',
                        help='write the row instead of only printing the INSERT')
    args = parser.parse_args()

    if args.station not in APP_NAMES and not is_ft_variant(args.station):
        raise SystemExit(f'unknown station {args.station!r} - one of {sorted(APP_NAMES)}, '
                         f'or an FT program such as ft-pcba-905051')

    if args.config:
        config_path = args.config
    elif is_ft_variant(args.station):
        if not args.release:
            raise SystemExit(f'register {args.station} from its release folder: '
                             f'--release release/<name>, e.g. '
                             f'--release "release/Seakuda Functional Test - PCBA - 905051 - Rev1"')
        config_path = os.path.join(args.release, 'config.ini')
    else:
        config_path = os.path.join(ROOT, 'apps', APP_NAMES[args.station], 'config.ini')
    if not os.path.isfile(config_path):
        raise SystemExit(f'no config.ini at {config_path}')

    if is_ft_variant(args.station):
        check_variant(args.station, config_path)

    ver_text = (args.ver if args.ver is not None else
                read_revision(config_path, args.station)).strip()
    if not ver_text:
        raise SystemExit('no revision in this release - variant.ini [build] revision for '
                         'FT, config.ini [app] revision otherwise (bc: pass --ver)')
    try:
        ver = int(ver_text)
    except ValueError:
        raise SystemExit(f'revision {ver_text!r} is not a whole number')
    if ver < 1:
        raise SystemExit('revisions start at 1')

    app_version = read_app_version(args.station)
    sha256 = None
    if release.family(args.station) in release.COVERED:
        sha256, _ = release.fingerprint(config_path, args.station)

    if args.git_ref:
        git_ref, dirty = args.git_ref, ''
    else:
        git_ref, dirty = git_state()

    released_at = args.released_at or datetime.now().astimezone().strftime('%Y-%m-%d %H:%M%z')

    if VALUE_QUOTE in args.changes:
        raise SystemExit(f'changes must not contain {VALUE_QUOTE}')

    print(f'station        {args.station}')
    print(f'revision       {ver}')
    print(f'app version    {app_version}')
    print(f'git_ref        {git_ref}')
    print(f'settings       {sha256 or "(not covered - bc registers no settings)"}')
    print(f'released_at    {released_at}')
    if dirty:
        print('WARNING: working tree has uncommitted changes to tracked files - the folder '
              'you ship will not match this commit.')
    print()
    print(insert_sql(args.station, ver, released_at, git_ref, sha256,
                     app_version, args.changes))
    print('released_at is the moment the build enters production - adjust it with '
          '--released-at if this row is registered before that.')

    if not args.apply:
        return
    inserted = apply_statement(
        insert_sql(args.station, ver, released_at, git_ref, sha256,
                   app_version, args.changes),
        db_settings(args.db_config))
    if inserted:
        print(f'registered: {args.station} revision {ver}')
    else:
        print(f'not registered: {args.station} revision {ver} already exists in the ledger '
              f'(left as it is)')


if __name__ == '__main__':
    main()
