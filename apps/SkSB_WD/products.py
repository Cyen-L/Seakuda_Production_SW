# products.py
"""Loads the per-product layout files that map weld coordinates to positions."""
import glob
import json
import os

from paths import resolve_path

# Product layouts are not hard-coded any more: one JSON file per battery model, in
# the folder given by [Products] dir in config.ini.
#   {
#     "id": "BAT28", "name": "BAT28", "cell_count": 28,
#     "units": [ [ [[y_min, y_max], [z_min, z_max]], ... 28 entries ], [ ... ] ]
#   }
# "id" is the battery model name (item.model_id -> model.name, kind = 'battery').
# Each entry of "units" is one battery unit, so its length is also the number of
# serial numbers the operator has to enter. At run time the first serial number is
# looked up in the database to get its battery model, which selects the layout.


def get_products_dir(cfg):
    """Absolute path of the folder holding the per-product layout JSON files."""
    return resolve_path(cfg.get('Products', 'dir', fallback='./products'))


# One broken layout can produce hundreds of complaints; report the first few.
MAX_REPORTED_PROBLEMS = 5


def _overlap(first, second):
    """Do two [y_min, y_max] x [z_min, z_max] boxes share any point?

    Touching edges count as sharing, because welding.py compares with >= and <=.
    """
    _, _, y_min, y_max, z_min, z_max = first
    _, _, oy_min, oy_max, oz_min, oz_max = second
    return (y_min <= oy_max and oy_min <= y_max
            and z_min <= oz_max and oz_min <= z_max)


def _validate_layout(name, data):
    """Structural and geometric checks of one layout, as a list of problems.

    A layout with any problem is not registered: welding.py assigns a row to the
    last matching rectangle, so a malformed or overlapping layout would silently
    file welds under the wrong position instead of failing loudly.
    """
    units = data.get('units')
    if not isinstance(units, list) or not units:
        return [f'{name}: "units" is missing or empty']

    problems = []
    cell_count = data.get('cell_count')
    rectangles = []
    for group_idx, group in enumerate(units, start=1):
        if not isinstance(group, list) or not group:
            problems.append(f'{name}: group {group_idx} has no positions')
            continue
        if cell_count and len(group) != cell_count:
            problems.append(f'{name}: group {group_idx} has {len(group)} positions '
                            f'but cell_count is {cell_count}')

        for pos_idx, box in enumerate(group, start=1):
            try:
                (y_min, y_max), (z_min, z_max) = box
                y_min, y_max = float(y_min), float(y_max)
                z_min, z_max = float(z_min), float(z_max)
            except (TypeError, ValueError):
                problems.append(f'{name}: group {group_idx} position {pos_idx} is not '
                                f'[[y_min, y_max], [z_min, z_max]]')
                continue
            if y_min > y_max or z_min > z_max:
                problems.append(f'{name}: group {group_idx} position {pos_idx} has '
                                f'min > max')
                continue
            rectangles.append((group_idx, pos_idx, y_min, y_max, z_min, z_max))

    for i, first in enumerate(rectangles):
        for second in rectangles[i + 1:]:
            if _overlap(first, second):
                problems.append(f'{name}: positions {first[0]}-{first[1]} and '
                                f'{second[0]}-{second[1]} overlap')

    if len(problems) > MAX_REPORTED_PROBLEMS:
        extra = len(problems) - MAX_REPORTED_PROBLEMS
        problems = problems[:MAX_REPORTED_PROBLEMS] + [f'{name}: ... and {extra} more problems']
    return problems


def load_products(cfg):
    """Scan the products folder and return ({battery_model: layout}, [errors])."""
    folder = get_products_dir(cfg)
    products, errors = {}, []
    if not os.path.isdir(folder):
        return products, [f'products folder not found: {folder}']

    for path in sorted(glob.glob(os.path.join(folder, '*.json'))):
        name = os.path.basename(path)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            errors.append(f'{name} could not be read: {e}')
            continue

        problems = _validate_layout(name, data)
        if problems:
            errors.extend(problems)
            continue

        model = data.get('id') or os.path.splitext(name)[0]
        products[model] = data

    return products, errors


# Optional pre-run checks, configured per product in products/*.json: a record in the
# given table means the battery unit already passed that test.
# (layout key, table, label)
STATION_CHECKS = (
    ('pc_result_check', 'pc_result', 'PC'),
    ('bs_result_check', 'bs_result', 'BS'),
)


def enabled_station_checks(product):
    """Which station result tables must already hold a record for every serial.

    Read from the product layout, so each product only lists what it really goes
    through. A missing (or falsy) key means "do not check that table" - BAT04 does
    not go through PC, so its file sets pc_result_check to false.
    """
    enabled = {}
    for key, table, label in STATION_CHECKS:
        if product.get(key):
            enabled[label] = table
    return enabled
