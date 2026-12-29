"""Local archive copy of every completed check: raw and marked images in result/.

Each pass is written to result/ as two JPEGs of the same frame - the raw camera frame
and the annotated frame the model drew - named by the scanned serial numbers, the
operator id and the check time. The archive is written whether or not the database
takes the result, and is never uploaded or removed.
"""
import paths


def _file_part(value):
    """A serial or employee id as a file name: without the characters Windows refuses."""
    text = str(value).strip()
    for char in '<>:"/\\|?*':
        text = text.replace(char, '_')
    return text or 'run'


def _name_stamp(value):
    """A check timestamp as a file name wants it: '261015140000' (year cut to two)."""
    digits = ''.join(char for char in str(value) if char.isdigit())
    return digits[2:] or 'unknown'


def archive_result(serials, employee_id, check_time, raw_bytes, marked_bytes):
    """Write one pass as result/<serial>[_<serial>]_<employee>_<stamp>_raw|marked.jpg.

    Returns (raw_path, marked_path); an entry is None when its image was not available.
    """
    folder = paths.result_dir()
    folder.mkdir(parents=True, exist_ok=True)
    parts = [_file_part(serial) for serial in serials]
    parts += [_file_part(employee_id), _name_stamp(check_time)]
    stem = "_".join(parts)
    suffix = ""
    count = 1
    # Same serials scanned again within the same second must not overwrite the earlier pair.
    while any((folder / f"{stem}{suffix}_{kind}.jpg").exists()
              for kind in ("raw", "marked")):
        count += 1
        suffix = f"_{count}"

    written = []
    for kind, data in (("raw", raw_bytes), ("marked", marked_bytes)):
        path = folder / f"{stem}{suffix}_{kind}.jpg"
        if data:
            path.write_bytes(data)
            written.append(str(path))
        else:
            written.append(None)
    return written[0], written[1]
