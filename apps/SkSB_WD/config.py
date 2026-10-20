# config.py
"""Reads config.ini, the one file the operator edits to point the tool at a station."""
import configparser
import os

from paths import CONFIG_FILE

DEFAULT_CONFIG = """[Scan]
; Folder holding the welding machine's day folders (relative paths are resolved
; against the config.ini directory). The machine writes its exports into one folder
; per day, named YYYY_MM_DD, and those folders are the only place work is looked
; for - an export parked directly in this folder is ignored. A day folder that a
; file has just left is removed once it is empty, unless it is today's folder,
; which the machine may still be writing into.
folder = ./scan
; File pattern to pick up inside a day folder (e.g. *.xls / *.xlsx / BAT*.xls),
; matched in the day folder itself, not in subfolders of it
file_pattern = *.xls
; Scan interval in seconds
interval_seconds = 5
; A processed file always leaves its day folder, otherwise the next start would
; pick it up again: delete it, or archive it in archive_folder.
archive_folder = ./scan/archive
delete_after_process = false
; Where a file goes when it cannot be processed at all (bad export, layout mismatch),
; or when nothing could be stored for it (a repeat of a batch that already passed).
; Out of the day folder, but kept for inspection. Connection trouble is different: the
; running scanner keeps the file and retries it until it gets through.
failed_folder = ./scan/failed
; Where an export found before Start is moved. Such a file belongs to an earlier
; batch, and its serial numbers only ever lived in the operator's input fields, so
; it can no longer be mapped to them - upload it and the wrong serial numbers end
; up in the database. Kept, never deleted, for a human to deal with.
orphan_folder = ./scan/orphan

[Products]
; Folder holding one JSON layout file per battery model. The "id" inside each file
; must match the battery model name (item.model_id -> model.name, kind = 'battery').
dir = ./products

[PostgreSQL]
; Source of the employee dropdown, and target of the weld upload
host = 127.0.0.1
port = 5432
user = seakuda
password =
database = production_db
employee_table = employee
employee_id_column = id
employee_name_column = name
; Extra WHERE condition for the employee dropdown. This is the welding station, so
; only employees with welding access are listed, and only the active ones: someone
; who has been deactivated must not be able to start a batch either.
employee_filter = wd_access = TRUE AND active = TRUE

[App]
; The revision number this copy runs: 1, 2, 3 ... counted per station, bumped on every
; release (software or test settings). Every wd_result row names it, so a weld batch can be
; traced back to the tool build and the layouts it used; see db/docs/revision_policy.md.
; The station refuses to start a batch while this is not a whole number.
revision = 1
; Maximum number of lines kept in the Log tab
log_max_lines = 5000
; Append-only local record of every run: the serial numbers that were entered, the
; export they were matched against, and the outcome. The database holds results only
; - the serial numbers of a batch exist nowhere else - so this file is the only trace
; of what was welded under which serial number.
run_log_file = ./run_log.csv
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


def revision(cfg=None):
    """
    The revision number this copy runs: `[App] revision` in config.ini.

    None when the setting is absent or is not a whole number, and the Run tab refuses to
    start a batch then. Note the section name: this tool's sections are capitalised
    ([Scan], [App]), so the key lives in [App] here, not in the [app] the other stations use.
    """
    cfg = cfg if cfg is not None else load_config()
    text = (cfg.get('App', 'revision', fallback='') or '').strip()
    return int(text) if text.isdigit() else None
