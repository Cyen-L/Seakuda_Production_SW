"""Copy the FT test programs BTS can run into a BTS release, as BTS profiles.

The engineer runs the same step tables the operator station will run, instead of a
second, slowly drifting copy under apps/BTS/config. build.bat calls this for every
BTS release; the FT tree stays the one source.

A program is copied only when every Action it uses exists in BTS's ACTION_HANDLERS -
BTS refuses to load a table that names an Action it does not implement, so shipping
one would leave a profile that cannot be opened. The skipped programs and the reason
are printed at build time.

What lands in the release:

    config/test_steps/<Type>-<Model>.csv    the step table, verbatim
    config/limits/<Type>-<Model>.csv         the limits it resolves to
                                             (model limits over test_step/limits.csv)

The release's own config/limits/global.csv is left alone: BTS's existing profiles
rely on it, and the synced profiles carry their merged limits instead.

    env\\Scripts\\python.exe db/ops/sync_ft_programs.py --ft apps\\SkSB_FT --release release\\Seakuda BTS - Eng
"""
import argparse
import csv
import os
import re
import sys

ACTION_HANDLERS_RE = re.compile(r"ACTION_HANDLERS\s*=\s*\{(.*?)\n    \}", re.S)
ACTION_NAME_RE = re.compile(r'"([A-Z0-9_]+)"\s*:')
LIMIT_HEADER = ['LimitName', 'Min', 'Max']


def bts_actions(bts_root):
    """The Actions BTS's runner dispatches, read from its own table."""
    path = os.path.join(bts_root, 'app', 'services', 'test_runner.py')
    with open(path, encoding='utf-8') as handle:
        text = handle.read()
    match = ACTION_HANDLERS_RE.search(text)
    if not match:
        raise SystemExit(f'could not find ACTION_HANDLERS in {path}')
    return set(ACTION_NAME_RE.findall(match.group(1)))


def programs(ft_root):
    """[(type, model, step_table_path)] for every program in the FT tree."""
    root = os.path.join(ft_root, 'test_step')
    found = []
    try:
        type_dirs = sorted(name for name in os.listdir(root)
                           if os.path.isdir(os.path.join(root, name)))
    except OSError:
        return found
    for test_type in type_dirs:
        type_dir = os.path.join(root, test_type)
        for entry in sorted(os.listdir(type_dir)):
            full = os.path.join(type_dir, entry)
            if os.path.isdir(full):
                table = os.path.join(full, 'test_step.csv')
                if os.path.isfile(table):
                    found.append((test_type, entry, table))
            elif entry.lower().endswith('.csv') and entry.lower() != 'limits.csv':
                found.append((test_type, os.path.splitext(entry)[0], full))
    return found


def actions_used(step_table):
    used = set()
    with open(step_table, encoding='utf-8-sig', errors='replace', newline='') as handle:
        for row in csv.DictReader(handle):
            action = (row.get('Action') or '').strip().upper()
            if action:
                used.add(action)
    return used


def read_limits(path):
    """{name: (min, max)} from one limits.csv, first row winning."""
    values = {}
    if not os.path.isfile(path):
        return values
    with open(path, encoding='utf-8-sig', errors='replace', newline='') as handle:
        for row in csv.DictReader(handle):
            name = (row.get('LimitName') or '').strip()
            if name and name not in values:
                values[name] = ((row.get('Min') or '').strip(),
                                (row.get('Max') or '').strip())
    return values


def merged_limits(ft_root, step_table):
    """The limits the FT runner would resolve for this table: model over global."""
    values = read_limits(os.path.join(ft_root, 'test_step', 'limits.csv'))
    beside = os.path.join(os.path.dirname(step_table), 'limits.csv')
    values.update(read_limits(beside))
    return values


def write_profile(release_root, name, step_table, limits):
    test_steps = os.path.join(release_root, 'config', 'test_steps')
    limit_dir = os.path.join(release_root, 'config', 'limits')
    os.makedirs(test_steps, exist_ok=True)
    os.makedirs(limit_dir, exist_ok=True)

    target = os.path.join(test_steps, f'{name}.csv')
    if os.path.abspath(step_table) != os.path.abspath(target):
        with open(step_table, 'rb') as source, open(target, 'wb') as destination:
            destination.write(source.read())

    with open(os.path.join(limit_dir, f'{name}.csv'), 'w', encoding='utf-8',
              newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(LIMIT_HEADER)
        for limit_name in sorted(limits):
            low, high = limits[limit_name]
            writer.writerow([limit_name, low, high])


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--ft', required=True, help='apps\\SkSB_FT checkout')
    parser.add_argument('--release', required=True, help='the BTS release folder to fill')
    parser.add_argument('--bts', help='apps\\BTS checkout (default: the source next to this repo)')
    args = parser.parse_args()

    ft_root = os.path.abspath(args.ft)
    release_root = os.path.abspath(args.release)
    bts_root = os.path.abspath(args.bts) if args.bts else os.path.join(
        os.path.dirname(ft_root), 'BTS')

    known = bts_actions(bts_root)
    synced, skipped = [], []

    for test_type, model, table in programs(ft_root):
        name = f'{test_type}-{model}'
        missing = sorted(actions_used(table) - known)
        if missing:
            skipped.append((name, missing))
            continue
        write_profile(release_root, name, table, merged_limits(ft_root, table))
        synced.append(name)

    print(f'synced {len(synced)} FT program(s) into {release_root}: {", ".join(synced) or "none"}')
    for name, missing in skipped:
        print(f'skipped {name}: BTS has no {", ".join(missing)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
