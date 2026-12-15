r"""Import a TBI FT export folder (temp/TBI) into ft_result + ft_detail.

The tester writes one CSV per run under a product and a stage:

    <csv-root>/<product>/<stage>/<serial>-<yyMMddHHmmss>.csv

The product names the item model, and the stage names ft_result.test_type:

    BATTERY/FUNCTIONAL       905021  Functional
    BATTERY/FINAL TEST- 1st  905021  Final_First
    BATTERY/FINAL TEST- 2nd  905021  Final_Second
    BUB/FUNCTIONAL           905051  Functional

A run is linked to item by the full serial in the file name, and must resolve to
exactly one item of that model. produced_time is the latest timestamp in the file
(the run's end), matching import_ft_csvs.py. pass is false only when a row's Result
is FAIL; employee_id is 'LOCAL' because the export does not name an operator.

The import is append-only and idempotent: a run whose (item_id, produced_time) is
already in ft_result is skipped when it has the same test_type, and refused when it
is registered under another test_type. The whole batch is one transaction.

Usage (from the repository root):

    env\\Scripts\\python.exe db/sql/import_tbi_ft.py [csv-root] [--dry-run]

`csv-root` defaults to DEFAULT_CSV_ROOT. The connection is taken from the usual
libpq environment variables, otherwise from apps/SkSB_Main/config.ini.
"""
import csv
import re
import sys
from pathlib import Path

from psycopg2.extras import execute_values

from import_ft_csvs import (EXPECTED_HEADER, TEXT_COLUMNS, connect, empty_to_none,
                            parse_timestamp)

REPO = Path(__file__).resolve().parents[2]
DEFAULT_CSV_ROOT = REPO / 'temp' / 'TBI'

PRODUCT_MODELS = {
    'BATTERY': '905021',
    'BUB': '905051',
}

STAGE_TEST_TYPES = {
    'FUNCTIONAL': 'Functional',
    'FINAL TEST-1ST': 'Final_First',
    'FINAL TEST-2ND': 'Final_Second',
}

EMPLOYEE_ID = 'LOCAL'


def normalise_stage(name):
    """A stage folder as the lookup key: 'FINAL TEST- 1st' -> 'FINAL TEST-1ST'."""
    return re.sub(r'\s*-\s*', '-', ' '.join(name.upper().split()))


def read_runs(csv_root):
    """One dict per CSV file, validated, with the run's model, test_type and steps."""
    paths = sorted(csv_root.rglob('*.csv'))
    if not paths:
        sys.exit(f'no CSV files under {csv_root}')

    runs = []
    for path in paths:
        relative = path.relative_to(csv_root)
        if len(relative.parts) != 3:
            sys.exit(f'{path}: expected <product>/<stage>/<file>.csv')
        product, stage, _name = relative.parts

        model = PRODUCT_MODELS.get(product.strip().upper())
        if model is None:
            sys.exit(f'{path}: unknown product folder {product!r}')
        test_type = STAGE_TEST_TYPES.get(normalise_stage(stage))
        if test_type is None:
            sys.exit(f'{path}: unknown stage folder {stage!r}')

        if '-' not in path.stem:
            sys.exit(f'{path}: file name is not <serial>-<timestamp>.csv')
        serial, run_stamp = path.stem.rsplit('-', 1)
        if not run_stamp.isdigit():
            sys.exit(f'{path}: the part after the serial is not a timestamp')

        with path.open(newline='', encoding='utf-8-sig') as fh:
            reader = csv.DictReader(fh)
            header = tuple(reader.fieldnames or ())
            if header != EXPECTED_HEADER:
                sys.exit(f'{path}: unexpected columns\n  expected {EXPECTED_HEADER}'
                         f'\n  found    {header}')
            rows = list(reader)
        if not rows:
            sys.exit(f'{path}: no steps')

        steps = []
        for row in rows:
            step_text = row['Step'].strip()
            if not step_text.isdigit():
                sys.exit(f'{path}: step {step_text!r} is not a number')
            steps.append((int(step_text), parse_timestamp(row['Timestamp']), row))

        printed = {row['MeasurementValues'].strip() for row in rows
                   if row['Command'] == 'ProductSerial'
                   and row['MeasurementValues'].strip()}
        if printed and printed != {serial}:
            sys.exit(f'{path}: serial in the file name {serial!r} does not match '
                     f'ProductSerial {sorted(printed)}')
        if not serial.startswith(model):
            sys.exit(f'{path}: serial {serial!r} does not belong to model {model}')

        passed = not any((row['Result'] or '').strip().upper() == 'FAIL'
                         for row in rows)
        runs.append({
            'model': model,
            'test_type': test_type,
            'serial': serial,
            'file': path.relative_to(csv_root).as_posix(),
            'steps': steps,
            'produced_time': max(step[1] for step in steps),
            'pass': passed,
        })
    return runs


def resolve_items(cur, runs):
    """Bind every run to its one item row, and refuse duplicates inside the batch."""
    for run in runs:
        cur.execute('SELECT id, model_id FROM item WHERE serial = %s',
                    (run['serial'],))
        hits = cur.fetchall()
        if len(hits) != 1:
            sys.exit(f"{run['file']}: {len(hits)} item rows match serial "
                     f"{run['serial']!r}, expected exactly 1")
        item_id, model_id = hits[0]
        if model_id != run['model']:
            sys.exit(f"{run['file']}: item {run['serial']!r} is model {model_id}, "
                     f"not {run['model']}")
        run['item_id'] = item_id

    seen = {}
    for run in runs:
        key = (run['item_id'], run['produced_time'])
        if key in seen:
            sys.exit(f"{run['file']} and {seen[key]} share "
                     f"(item {key[0]}, {key[1]})")
        seen[key] = run['file']


def import_runs(csv_root, dry_run=False):
    runs = read_runs(csv_root)
    conn = connect()
    try:
        cur = conn.cursor()
        resolve_items(cur, runs)

        cur.execute("""SELECT column_name FROM information_schema.columns
                       WHERE table_schema = 'public' AND table_name = 'ft_result'""")
        has_program = 'program' in {row[0] for row in cur.fetchall()}

        inserted = skipped = detail_rows = 0
        by_type = {}
        for run in runs:
            select_cols = 'id, test_type' + (', program' if has_program else '')
            cur.execute(f'SELECT {select_cols} FROM ft_result'
                        ' WHERE item_id = %s AND produced_time = %s',
                        (run['item_id'], run['produced_time']))
            existing = cur.fetchone()
            if existing is not None:
                if existing[1] != run['test_type']:
                    sys.exit(f"{run['file']}: a run at {run['produced_time']} already "
                             f"exists with test_type {existing[1]!r}, not "
                             f"{run['test_type']!r}")
                skipped += 1
                continue

            if dry_run:
                inserted += 1
                by_type[run['test_type']] = by_type.get(run['test_type'], 0) + 1
                detail_rows += len(run['steps'])
                continue

            columns = ['employee_id', 'item_id', 'test_type', 'produced_time', 'pass']
            values = [EMPLOYEE_ID, run['item_id'], run['test_type'],
                      run['produced_time'], run['pass']]
            if has_program:
                columns.append('program')
                values.append(f"{run['test_type'].lower()}-{run['model']}")
            cur.execute(
                f"INSERT INTO ft_result ({', '.join(columns)})"
                f" VALUES ({', '.join(['%s'] * len(values))}) RETURNING id",
                values)
            ft_result_id = cur.fetchone()[0]

            detail_values = [
                (ft_result_id, step, tested_at)
                + tuple(empty_to_none(row[field]) for field, _ in TEXT_COLUMNS)
                for step, tested_at, row in run['steps']
            ]
            execute_values(
                cur,
                'INSERT INTO ft_detail (ft_result_id, step, tested_at, device, action,'
                ' command, result, measurement_items, measurement_values,'
                ' measurement_units, lower_limits, upper_limits, response, info,'
                ' test_item, test_description) VALUES %s',
                detail_values)
            inserted += 1
            detail_rows += len(detail_values)
            by_type[run['test_type']] = by_type.get(run['test_type'], 0) + 1

        if dry_run:
            conn.rollback()
        else:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    action = 'would import' if dry_run else 'imported'
    summary = ', '.join(f'{kind} {count}' for kind, count in sorted(by_type.items()))
    print(f'{action} {inserted} ft_result and {detail_rows} ft_detail rows from '
          f'{csv_root} (skipped {skipped} existing): {summary}')
    if not has_program:
        print('note: ft_result.program is absent in this database; rows were written '
              'without it')


if __name__ == '__main__':
    args = [arg for arg in sys.argv[1:] if arg != '--dry-run']
    if len(args) > 1 or any(arg.startswith('--') for arg in sys.argv[1:]
                            if arg != '--dry-run'):
        sys.exit(__doc__)
    root = Path(args[0]) if args else DEFAULT_CSV_ROOT
    import_runs(root, dry_run='--dry-run' in sys.argv[1:])
