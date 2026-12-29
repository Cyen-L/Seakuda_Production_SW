r"""Export the polarity checker's stored images so they can be labelled and used for training.

Every PC check stores the pack crop it judged (pc_image, ~49 kB JPEG), with the serial, the
operator and whether the pass was forced. That is exactly the training data wanted: same
camera, same jig, same lighting as the station - which matters more than volume.

Writes:

    <out>/images/<pc_result_id>-<serial>.jpg
    <out>/manifest.csv      id, serial, produced_time, force_pass, employee, bytes, path

Nothing is labelled yet: apps/SkSB_PC/tools/prelabel.py turns the current model into draft
YOLO labels, and a human corrects them.

Usage (from the repository root):

    env\Scripts\python.exe db/ops/export_pc_images.py [out-dir]

Defaults to apps/SkSB_PC/training. The connection comes from PGPASSWORD/PGHOST/... when set,
otherwise from apps/SkSB_Main/config.ini - the same rule as db/sql/import_ft_csvs.py.
"""
import argparse
import configparser
import csv
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_OUT = os.path.join(ROOT, 'apps', 'SkSB_PC', 'training')


def connect(config_path=None):
    """Open the database the station writes to.

    PGPASSWORD/PGHOST/... win when set (the libpq convention every db/ script follows).
    Otherwise the [database] section of a config.ini is used - by default SkSB_Main's,
    which points at the production server; pass --config to read a different one (a
    station's own config.ini, or a copy pointed at another host).
    """
    import psycopg2

    if os.environ.get('PGPASSWORD'):
        return psycopg2.connect()
    cfg = configparser.ConfigParser()
    cfg.read(config_path or os.path.join(ROOT, 'apps', 'SkSB_Main', 'config.ini'))
    section = cfg['database']
    return psycopg2.connect(host=section['host'], port=section['port'],
                            dbname=section['dbname'], user=section['user'],
                            password=section['password'])


def safe_name(text):
    """Replace anything not alphanumeric, '-' or '_' with '_' so it is safe in a filename."""
    return ''.join(ch if ch.isalnum() or ch in '-_' else '_' for ch in str(text))


def main(argv=None):
    """Query the stored PC images, print a summary, and write images + manifest.csv."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', nargs='?', default=DEFAULT_OUT)
    parser.add_argument('--since', help='only results produced on or after this date (YYYY-MM-DD)')
    parser.add_argument('--limit', type=int, help='export at most this many images')
    parser.add_argument('--config', help="config.ini to take the connection from "
                                        "(default: apps/SkSB_Main/config.ini)")
    parser.add_argument('--dry-run', action='store_true', help='count, do not write')
    args = parser.parse_args(argv)

    sql = """
        SELECT p.id, p.battery_id, p.produced_time, p.force_pass, e.name, i.image_bytes
          FROM pc_result p
          JOIN pc_image i ON i.pc_result_id = p.id
          LEFT JOIN employee e ON e.id = p.employee_id
         WHERE i.image_bytes IS NOT NULL
    """
    params = []
    if args.since:
        # produced_on is the generated local date; produced_time::date would depend on the
        # session timezone, which is the trap every query in this repo avoids.
        sql += ' AND p.produced_on >= %s'
        params.append(args.since)
    sql += ' ORDER BY p.produced_time'
    if args.limit:
        sql += ' LIMIT %s'
        params.append(args.limit)

    cn = connect(args.config)
    try:
        cur = cn.cursor()
        cur.execute(sql, params)
        rows = cur.fetchall()
    finally:
        cn.close()

    print(f'images found: {len(rows)}')
    if not rows:
        return 0
    total = sum(len(r[5]) for r in rows)
    print(f'total size  : {total / 1e6:.1f} MB')

    if args.dry_run:
        days = {}
        for row in rows:
            day = str(row[2])[:10]
            days[day] = days.get(day, 0) + 1
        for day in sorted(days):
            print(f'  {day}: {days[day]}')
        forced = sum(1 for row in rows if row[3])
        print(f'forced passes: {forced} of {len(rows)}')
        return 0

    image_dir = os.path.join(args.out, 'images')
    os.makedirs(image_dir, exist_ok=True)
    manifest_path = os.path.join(args.out, 'manifest.csv')
    written = 0
    with open(manifest_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(('id', 'serial', 'produced_time', 'force_pass', 'employee',
                         'bytes', 'path'))
        for result_id, serial, produced_time, force_pass, employee, data in rows:
            name = f'{result_id}-{safe_name(serial)}.jpg'
            path = os.path.join(image_dir, name)
            if not os.path.exists(path):
                with open(path, 'wb') as image:
                    image.write(bytes(data))
                written += 1
            writer.writerow((result_id, serial, produced_time, bool(force_pass),
                             employee or '', len(data), os.path.relpath(path, args.out)))

    print(f'written     : {written} new image(s) in {os.path.relpath(image_dir, ROOT)}')
    print(f'manifest    : {os.path.relpath(manifest_path, ROOT)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
