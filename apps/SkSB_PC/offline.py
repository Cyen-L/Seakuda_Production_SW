# offline.py
"""Local CSV storage used while the database is unreachable."""
import csv
import threading
import uuid

import paths

# The queue is touched from background threads (saving a result, uploading the
# queue when the database comes back), so every access is serialised. The lock
# is re-entrant because the upload loop reads and rewrites the CSV itself.
_LOCK = threading.RLock()

DATA_DIR = paths.data_dir()
PC_RESULT_CSV = DATA_DIR / "pc_result.csv"
EMPLOYEE_CSV = DATA_DIR / "employee.csv"
OFFLINE_IMAGE_DIR = DATA_DIR / "offline_images"

PC_RESULT_HEADERS = ("employee_id", "battery_id", "check_time", "force_pass", "image_file",
                     "revision_ver")
EMPLOYEE_HEADERS = ("id", "name", "bs_access", "pc_access", "wd_access", "active")

# Always-available local fallback employee. employee.csv mirrors this row on
# refresh, and the id has to exist in the employee table: pc_result.employee_id
# refers to it, so an upload with an unknown id would be rejected.
LOCAL_EMPLOYEE_ID = "LOCAL"
LOCAL_EMPLOYEE = ("LOCAL", "Local", "TRUE", "TRUE", "TRUE", "TRUE")

_TRUE_VALUES = ("TRUE", "T", "1", "YES")


def is_true(value):
    """Interpret an access flag coming from the database or a CSV cell."""
    return str(value or "").strip().upper() in _TRUE_VALUES


def _to_bool(value):
    """CSV/database flag to bool, using the same truthy spellings as is_true()."""
    return str(value or "").strip().upper() in _TRUE_VALUES


def is_active(value):
    """
    The active flag of an employee, coming from the database or a CSV cell.

    A cache written before the column existed has no value at all for it, and
    those employees stay available: the flag only ever disables someone who was
    explicitly marked inactive.
    """
    if value is None or str(value).strip() == "":
        return True
    return _to_bool(value)


# -------------------- pc_result queue --------------------

def append_pc_result(employee_id, battery_id, check_time, force_pass, image_bytes=None,
                     revision_ver=""):
    """
    Append one offline pc_result row. The image is written to its own file in
    offline_images/ and only the file name is kept in the CSV.
    """
    with _LOCK:
        PC_RESULT_CSV.parent.mkdir(parents=True, exist_ok=True)
        image_file = ""
        if image_bytes:
            OFFLINE_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
            image_file = f"{uuid.uuid4().hex}.jpg"
            (OFFLINE_IMAGE_DIR / image_file).write_bytes(image_bytes)

        new_file = not PC_RESULT_CSV.exists()
        with PC_RESULT_CSV.open("a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if new_file:
                writer.writerow(PC_RESULT_HEADERS)
            writer.writerow((employee_id, battery_id, check_time, bool(force_pass),
                             image_file, revision_ver))


def load_pc_results():
    """
    Return the pending offline pc_result rows as a list of dicts. Rows written
    by an older version keep their own columns; missing ones simply read as None.
    """
    with _LOCK:
        if not PC_RESULT_CSV.exists():
            return []
        try:
            with PC_RESULT_CSV.open("r", newline="", encoding="utf-8") as f:
                return [dict(row) for row in csv.DictReader(f)]
        except (OSError, csv.Error):
            return []


def save_pc_results(rows):
    """Rewrite pc_result.csv with the given rows."""
    with _LOCK:
        PC_RESULT_CSV.parent.mkdir(parents=True, exist_ok=True)
        with PC_RESULT_CSV.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=PC_RESULT_HEADERS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)


def has_passed(battery_id):
    """Check the pending offline rows for a record of this battery."""
    return any(row.get("battery_id") == battery_id for row in load_pc_results())


def sync_pc_results():
    """
    Upload pending pc_result rows to the database one at a time.
    A row is removed from pc_result.csv, and its image file deleted, only after
    its insert is confirmed.
    Returns (uploaded_count, error); error is None when every row went through.
    """
    from database import save_result

    with _LOCK:
        rows = load_pc_results()
        uploaded = 0
        while rows:
            row = rows[0]
            image_file = row.get("image_file") or ""
            image_bytes = None
            if image_file:
                try:
                    image_bytes = (OFFLINE_IMAGE_DIR / image_file).read_bytes()
                except OSError:
                    image_bytes = None
            try:
                save_result(row.get("employee_id"), row.get("battery_id"),
                            row.get("check_time"),
                            _to_bool(row.get("force_pass")), image_bytes,
                            row.get("revision_ver"))
            except Exception as e:
                return uploaded, e
            if image_file:
                try:
                    (OFFLINE_IMAGE_DIR / image_file).unlink()
                except OSError:
                    pass
            rows.pop(0)
            save_pc_results(rows)
            uploaded += 1
        return uploaded, None


# -------------------- employee.csv --------------------

def _read_employee_rows():
    """Raw rows from employee.csv as 5-tuples (empty when the file is absent)."""
    with _LOCK:
        if not EMPLOYEE_CSV.exists():
            return []
        try:
            with EMPLOYEE_CSV.open("r", newline="", encoding="utf-8") as f:
                return [
                    tuple(row.get(col) or "" for col in EMPLOYEE_HEADERS)
                    for row in csv.DictReader(f)
                ]
        except (OSError, csv.Error):
            return []


def _local_employee_row(rows):
    """The local fallback row: reuse the CSV version if present, else the default."""
    for row in rows:
        if row[0] == LOCAL_EMPLOYEE_ID:
            return row
    return LOCAL_EMPLOYEE


def _format_flag(value):
    """Render an access flag the way employee.csv stores it."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value)


def save_employees(rows):
    """
    Cache the full employee table read from the database as employee.csv.
    The local fallback employee is always kept, even if the database lacks it.
    """
    with _LOCK:
        rows = [
            (row[0], row[1], _format_flag(row[2]), _format_flag(row[3]),
             _format_flag(row[4]), _format_flag(row[5]))
            for row in rows
        ]
        local_row = _local_employee_row(_read_employee_rows())
        if all(row[0] != local_row[0] for row in rows):
            rows.append(local_row)
        EMPLOYEE_CSV.parent.mkdir(parents=True, exist_ok=True)
        with EMPLOYEE_CSV.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(EMPLOYEE_HEADERS)
            writer.writerows(rows)


def load_employees():
    """All employee rows from employee.csv, always including the local fallback."""
    with _LOCK:
        rows = _read_employee_rows()
        local_row = _local_employee_row(rows)
        if all(row[0] != local_row[0] for row in rows):
            rows.append(local_row)
        return rows


def active_employees():
    """
    (id, name) of the employees allowed to run the polarity check: pc_access set
    and not marked inactive.
    """
    return [(row[0], row[1]) for row in load_employees()
            if is_true(row[3]) and is_active(row[5])]
