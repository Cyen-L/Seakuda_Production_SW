# config.py
"""Reads config.ini, the one file the operator edits to point the tool at a station."""
import configparser
import os

from paths import CONFIG_FILE

DEFAULT_CONFIG = """[Scan]
; Folder to scan (relative paths are resolved against the config.ini directory)
folder = ./scan
; File pattern to pick up (e.g. *.xls / *.xlsx / BAT*.xls), matched in the scan
; folder itself
file_pattern = *.xls
; Scan interval in seconds
interval_seconds = 5
; A processed file always leaves the scan folder, otherwise the next start would
; pick it up again: delete it, or archive it in processed_folder.
processed_folder = ./processed
delete_after_process = false
; Where a file goes when it cannot be processed at all (bad export, layout
; mismatch): out of the scan folder but kept for inspection. A file that failed
; because the database was unreachable stays in the scan folder instead and is
; retried automatically on the next start.
failed_folder = ./scan/failed

[Products]
; Folder holding one JSON layout file per product. The "id" inside each file must
; match product.id in the database.
dir = ./products

[PostgreSQL]
; Source of the employee dropdown, and target of the weld upload
host = 127.0.0.1
port = 5432
user = postgres
password =
database = production_db
employee_table = employee
employee_id_column = id
employee_name_column = name
; Extra WHERE condition for the employee dropdown. This is the welding station, so
; only employees with welding access are listed. Leave empty to list everybody.
employee_filter = wd_access = TRUE

[App]
; Maximum number of lines kept in the Log tab
log_max_lines = 5000
"""


def load_config():
    """Read config.ini, creating a default one when it does not exist yet."""
    if not os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            f.write(DEFAULT_CONFIG)
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_FILE, encoding='utf-8')
    # Make sure the sections we rely on always exist
    for section in ('Scan', 'Products', 'PostgreSQL', 'App'):
        if not cfg.has_section(section):
            cfg.add_section(section)
    return cfg
