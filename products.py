# products.py
"""Loads the per-product layout files that map weld coordinates to positions."""
import glob
import json
import os

from paths import resolve_path

# Product layouts are not hard-coded any more: one JSON file per product, in the
# folder given by [Products] dir in config.ini.
#   {
#     "id": "BAT28", "name": "BAT28", "cell_count": 28,
#     "units": [ [ [[y_min, y_max], [z_min, z_max]], ... 28 entries ], [ ... ] ]
#   }
# Each entry of "units" is one battery unit, so its length is also the number of
# serial numbers the operator has to enter. At run time the first serial number is
# looked up in the database to get the product id, which selects the layout.


def get_products_dir(cfg):
    return resolve_path(cfg.get('Products', 'dir', fallback='./products'))


def load_products(cfg):
    """Scan the products folder and return ({product_id: layout}, [errors])."""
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

        if not data.get('units'):
            errors.append(f'{name} has no "units"')
            continue

        pid = data.get('id') or os.path.splitext(name)[0]
        products[pid] = data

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
