r"""Check the two settings that now live in the software against production_db.

Two questions, both read-only:

  1. Specs vs catalogue. Every battery model the database knows must have an entry in
     shared/data/battery_spec.json, and every entry must name a model that is a battery.
     A missing spec is a BS station that refuses to test the moment someone scans that
     battery, which is too late to find out - run this after adding a model.

  2. Release drift (optional). `--station <station> --config <path>` recomputes the
     settings fingerprint of one station's config.ini and compares it with what its
     revision recorded in the ledger. Both stations that carry the specs (BS, PC) also
     do this at start-up; this is how you check FT/WD/HP from outside, or a station PC's
     folder without running the app.

Usage (from the repository root):

    env\Scripts\python.exe db/ops/check_specs.py
    env\Scripts\python.exe db/ops/check_specs.py --station hp --config apps\SkSB_HP\config.ini

Exit status is 0 when everything agrees, 1 when something does not. The connection comes
from the usual libpq variables (PGHOST / PGPORT / PGDATABASE / PGUSER / PGPASSWORD); when
PGPASSWORD is not set, apps/SkSB_Main/config.ini is used instead.
"""
import argparse
import configparser
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from shared import battery_specs, release  # noqa: E402


def connect():
    """Connect to production_db: libpq env vars when PGPASSWORD is set, else SkSB_Main's config.ini."""
    import psycopg2

    if os.environ.get('PGPASSWORD'):
        return psycopg2.connect()
    cfg = configparser.ConfigParser()
    cfg.read(os.path.join(ROOT, 'apps', 'SkSB_Main', 'config.ini'))
    section = cfg['database']
    return psycopg2.connect(host=section['host'], port=section['port'],
                            dbname=section['dbname'], user=section['user'],
                            password=section['password'])


def check_specs(cur):
    """Compare battery_spec.json with the database's battery models; return problem lines."""
    cur.execute("SELECT id, name FROM model WHERE kind = 'battery' ORDER BY id")
    rows = cur.fetchall()
    known = [model_id for model_id, _ in rows]
    names = dict(rows)
    problems = battery_specs.problems(known)

    print(f'battery models in the database: {len(known)}')
    for model_id in known:
        spec = battery_specs.spec_for(model_id)
        mark = 'ok ' if spec else 'MISSING'
        cells = f"{spec['cell_count']:>2} cells" if spec else '           '
        print(f'  {mark} {model_id}  {names[model_id]:12} {cells}')

    for line in problems:
        print(f'  PROBLEM: {line}')
    return problems


def check_release(cur, station, config_path):
    """Check one station's settings fingerprint against its revision ledger row; return problems."""
    cfg = configparser.ConfigParser()
    cfg.read(config_path, encoding='utf-8')
    # Read the revision from config.ini's [app] section (either capitalisation, since
    # older stations spell the section differently).
    ver = (cfg.get('app', 'revision', fallback='')
           or cfg.get('App', 'revision', fallback='')).strip()
    if not ver:
        print(f'{station}: config.ini names no revision')
        return ['no revision configured']
    message = release.check_ledger(cur, station, ver, config_path)
    if message:
        print(f'{station} {ver}: PROBLEM: {message}')
        return [message]
    print(f'{station} {ver}: settings match the ledger')
    return []


def main(argv=None):
    """Run the requested checks and return the process exit code (0 ok, 1 problems)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--station', help='bs / pc / wd / ft / hp')
    parser.add_argument('--config', help="that station's config.ini")
    args = parser.parse_args(argv)
    if bool(args.station) != bool(args.config):
        parser.error('--station and --config go together')

    problems = []
    cn = connect()
    try:
        cur = cn.cursor()
        problems += check_specs(cur)
        if args.station:
            problems += check_release(cur, args.station, args.config)
    finally:
        cn.close()

    print('\nno problems' if not problems else f'\n{len(problems)} problem(s)')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
