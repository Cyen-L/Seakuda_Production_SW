# detection.py
"""
Cell polarity detection from YOLO detections.

Each pack holds 28 cells laid out in three rows (10 + 11 + 7). The pack is
split into its rows with a PCA projection, the orientation is derived from the
row sizes, and every cell is compared against the expected polarity pattern.
Every detected cell is also annotated on the preview with its polarity symbol.
"""
import time

import cv2
import numpy as np
from config import EXPECTED_CELL_COUNT

CONF_THRESHOLD = 0.75
PACK_SIZE = EXPECTED_CELL_COUNT  # 10 + 11 + 7 cells, the row pattern below
CROP_MARGIN_PX = 5  # border kept around a pack when its image is cropped

SYMBOL_TO_CLASS = {'+': 'Positive', '-': 'Negative'}

# Polarity symbol drawn on every detected cell, and its colour in BGR as OpenCV
# expects it: a red "+" for a positive cell, a black "-" for a negative one.
CLASS_TO_SYMBOL = {name: symbol for symbol, name in SYMBOL_TO_CLASS.items()}
SYMBOL_COLOUR = {'Positive': (0, 0, 255), 'Negative': (0, 0, 0)}
SYMBOL_FONT = cv2.FONT_HERSHEY_SIMPLEX
SYMBOL_MIN_SCALE = 0.5
SYMBOL_MAX_SCALE = 2.0
SYMBOL_SCALE_DIVISOR = 50.0  # cell box side in pixels that draws at scale 1.0

EXPECTED_FORWARD = [
    [SYMBOL_TO_CLASS[s] for s in "-+-+-+-+-+"],   # 10 颗
    [SYMBOL_TO_CLASS[s] for s in "-+-+-+-+-+-"],  # 11 颗
    [SYMBOL_TO_CLASS[s] for s in "++--++-"],      # 7 颗
]

EXPECTED_REVERSED = [
    list(reversed(EXPECTED_FORWARD[2])),  # 7 颗
    list(reversed(EXPECTED_FORWARD[1])),  # 11 颗
    list(reversed(EXPECTED_FORWARD[0])),  # 10 颗
]


def group_into_row_robust(detections, n_cols=3):
    """Split one pack into its rows using the largest gaps along the row axis."""
    if len(detections) == 0:
        return []

    pts = np.array([[d['x'], d['y']] for d in detections])

    # 1. 用 PCA 找电芯分布的主方向（列的走向）
    centered = pts - pts.mean(axis=0)
    _, _, vh = np.linalg.svd(centered, full_matrices=False)
    main_dir = vh[0]      # 列的方向（大致水平）
    perp_dir = vh[1]      # 垂直于列的方向（大致竖直）

    # 2. 把所有点投影到 perp_dir 上
    proj = centered @ perp_dir

    # 3. 在投影值上做间隔切分
    order = np.argsort(proj)
    sorted_proj = proj[order]
    gaps = np.diff(sorted_proj)
    split_idx = np.sort(np.argsort(gaps)[-(n_cols - 1):])

    rows = []
    start = 0
    for idx in split_idx:
        rows.append([detections[i] for i in order[start:idx + 1]])
        start = idx + 1
    rows.append([detections[i] for i in order[start:]])

    # 4. 每行内按沿列方向的位置排序，并强制从左到右
    for row in rows:
        row_pts = np.array([[d['x'], d['y']] for d in row])
        proj_along = (row_pts - pts.mean(axis=0)) @ main_dir
        row[:] = [c for _, c in sorted(zip(proj_along, row))]
        if row[0]['x'] > row[-1]['x']:
            row.reverse()

    rows.sort(key=lambda r: np.mean([d['y'] for d in r]))
    return rows


def detect_orientation(columns):
    counts = [len(col) for col in columns]
    if counts == [10, 11, 7]:
        return 'forward'
    elif counts == [7, 11, 10]:
        return 'reversed'
    else:
        return None


def split_packs_by_gap(detections, n_packs):
    """Split detections into n_packs groups at the largest y gaps."""
    if n_packs <= 1:
        return [detections]

    sorted_dets = sorted(detections, key=lambda d: d['y'])
    ys = np.array([d['y'] for d in sorted_dets])
    gaps = np.diff(ys)

    # 找最大的 (n_packs - 1) 个间隔
    split_idx = np.sort(np.argsort(gaps)[-(n_packs - 1):])

    packs = []
    start = 0
    for idx in split_idx:
        packs.append(sorted_dets[start:idx + 1])
        start = idx + 1
    packs.append(sorted_dets[start:])
    return packs


def check_layout(rows, expected_forward, expected_reversed):
    """Compare the detected polarity of every cell against the expected pattern."""
    orientation = detect_orientation(rows)
    if orientation is None:
        counts = [len(r) for r in rows]
        return [f"Cannot determine orientation; row counts {counts}"], []

    expected = expected_forward if orientation == 'forward' else expected_reversed

    errors = []
    bad_cells = []  # 出错电芯的 (x, y)

    for i, (row, exp_pat) in enumerate(zip(rows, expected)):
        row_name = f"Row {i + 1}"
        actual = [d['cls_name'] for d in row]

        if len(actual) != len(exp_pat):
            errors.append(f"{row_name} count mismatch: expected {len(exp_pat)}, got {len(actual)}")
            continue

        for j, (d, a, e) in enumerate(zip(row, actual, exp_pat)):
            if a != e:
                errors.append(f"{row_name} cell {j + 1} polarity error: expected {e}, got {a}")
                bad_cells.append((int(d['x']), int(d['y'])))

    return errors, bad_cells


def evaluate_detections(detections):
    """
    Run the whole pack-level check for one frame.

    Returns (status, errors, bad_cells, packs). A frame only counts as OK when
    status == "OK" (bad counts and split failures are reported as not-OK).
    `packs` holds one entry per detected pack with the keys bbox, errors,
    bad_cells and is_ok; it is empty whenever the frame cannot be checked.
    """
    total = len(detections)
    if total == 0:
        return "No cells detected", [], [], []
    if total % PACK_SIZE != 0:
        return f"Detected {total} cells (not a multiple of {PACK_SIZE}); skipping", [], [], []

    n_packs = total // PACK_SIZE
    if n_packs > 2:
        return f"Detected {total} cells (too many)", [], [], []

    packs = split_packs_by_gap(detections, n_packs)
    if any(len(pack) != PACK_SIZE for pack in packs):
        return f"Pack split failed: {[len(p) for p in packs]}", [], [], []

    # Order the packs by their centre, top to bottom. The Run tab pairs the
    # first serial number with the first pack, so this order decides which
    # serial number a pack's image is stored under.
    packs.sort(key=lambda pack: sum(d['y'] for d in pack) / len(pack))

    errors = []
    bad_cells = []
    pack_results = []
    for pack_idx, pack in enumerate(packs):
        rows = group_into_row_robust(pack, n_cols=3)
        pack_errors, pack_bad = check_layout(rows, EXPECTED_FORWARD, EXPECTED_REVERSED)
        errors.extend(f"[pack {pack_idx + 1}] {e}" for e in pack_errors)
        bad_cells.extend(pack_bad)
        pack_results.append({
            'bbox': pack_bbox(pack),
            'errors': pack_errors,
            'bad_cells': pack_bad,
            'is_ok': not pack_errors,
        })

    status = "OK" if not errors else "NG: " + "; ".join(errors[:3])
    return status, errors, bad_cells, pack_results


def annotate_frame(frame, detections, bad_cells):
    """
    Draw the detection on a copy of the frame.

    Every detected cell gets its polarity symbol, so the preview always shows
    what the model sees - during a run and while idle. A cell whose polarity
    does not match the expected pattern keeps its symbol and gains a red box.
    The status text is shown by the GUI instead, because cv2 cannot render
    arbitrary status strings.
    """
    annotated = frame.copy()
    for cell in detections:
        draw_polarity_symbol(annotated, cell)
    for (cx, cy) in bad_cells:
        cv2.rectangle(annotated, (cx - 20, cy - 20), (cx + 20, cy + 20), (0, 0, 255), 3)
    return annotated


def draw_polarity_symbol(frame, cell):
    """Draw one cell's polarity symbol in the middle of its box, scaled to the
    box so the symbol stays readable whatever the camera resolution is."""
    symbol = CLASS_TO_SYMBOL.get(cell['cls_name'])
    colour = SYMBOL_COLOUR.get(cell['cls_name'])
    if symbol is None:
        return

    side = min(cell['x2'] - cell['x1'], cell['y2'] - cell['y1'])
    scale = min(SYMBOL_MAX_SCALE, max(SYMBOL_MIN_SCALE, side / SYMBOL_SCALE_DIVISOR))
    thickness = max(1, int(round(scale * 2)))
    (text_width, text_height), _ = cv2.getTextSize(symbol, SYMBOL_FONT, scale, thickness)
    origin = (int(cell['x'] - text_width / 2), int(cell['y'] + text_height / 2))
    cv2.putText(frame, symbol, origin, SYMBOL_FONT, scale, colour, thickness, cv2.LINE_AA)


def pack_bbox(pack):
    """Pixel bounding box (x1, y1, x2, y2) enclosing every cell of one pack."""
    return (
        int(min(d['x1'] for d in pack)),
        int(min(d['y1'] for d in pack)),
        int(max(d['x2'] for d in pack)),
        int(max(d['y2'] for d in pack)),
    )


def crop_pack(frame, bbox, margin=CROP_MARGIN_PX):
    """Cut one pack out of the frame, expanded by `margin` on every side and
    clamped to the frame edges."""
    height, width = frame.shape[:2]
    x1, y1, x2, y2 = bbox
    return frame[max(0, y1 - margin):min(height, y2 + margin),
                 max(0, x1 - margin):min(width, x2 + margin)]


def encode_jpeg(frame, quality=90):
    """Encode a BGR frame as JPEG bytes, or None when encoding fails."""
    ok, buffer = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        return None
    return buffer.tobytes()


class PolarityDetector:
    """Wraps a YOLO model and turns camera frames into polarity results."""

    # Model settings, also reported by the debug panel: what the run actually uses,
    # not what the documentation claims. imgsz comes from config.ini; these are the
    # defaults when it is not set.
    IMG_SIZE = 640
    CONF_FLOOR = 0.25

    def __init__(self, model_path, debug=False, imgsz=None):
        from ultralytics import YOLO
        self._model = YOLO(str(model_path))
        self._debug = debug
        self.model_path = str(model_path)
        self.imgsz = int(imgsz) if imgsz else self.IMG_SIZE

    def model_info(self):
        """What the debug panel needs to say about the loaded model."""
        return {
            'model': self.model_path,
            'imgsz': self.imgsz,
            'conf_floor': self.CONF_FLOOR,
            'conf_keep': CONF_THRESHOLD,
            'classes': list(self._model.names.values()),
        }

    def analyze(self, frame):
        """
        Run detection on one frame.

        Returns (annotated_frame, status, is_ok, packs, cell_count, bad_count, debug),
        where `packs` is the per-pack detail ordered top to bottom, `cell_count`
        is the number of cells the model found in the frame and `bad_count` is
        how many of them are marked as wrong on the annotated frame. The
        annotated frame carries the polarity symbol of every detected cell,
        whether a run is in progress or not.

        `debug` is a dict of per-frame measurements when the detector was built
        with debug=True, and None otherwise (the production path pays nothing).
        """
        started = time.perf_counter()
        results = self._model.predict(frame, conf=self.CONF_FLOOR, imgsz=self.imgsz,
                                      verbose=False)
        infer_ms = (time.perf_counter() - started) * 1000.0
        boxes = results[0].boxes

        detections = []
        dropped = []
        for box in boxes:
            conf = float(box.conf)
            x1, y1, x2, y2 = map(float, box.xyxy[0])
            if conf < CONF_THRESHOLD:
                if self._debug:
                    # Keep the position too: "which cell falls under the cut, and at what
                    # confidence" is the question the debug CSV has to answer.
                    dropped.append({'cls': self._model.names[int(box.cls)], 'conf': conf,
                                    'x': (x1 + x2) / 2, 'y': (y1 + y2) / 2})
                continue
            detections.append({
                'x': (x1 + x2) / 2,
                'y': (y1 + y2) / 2,
                'x1': x1,
                'y1': y1,
                'x2': x2,
                'y2': y2,
                'cls_name': self._model.names[int(box.cls)],
                'conf': conf,
            })

        status, errors, bad_cells, packs = evaluate_detections(detections)
        annotated = annotate_frame(frame, detections, bad_cells)

        debug = None
        if self._debug:
            confs = [d['conf'] for d in detections]
            debug = {
                'infer_ms': infer_ms,
                'boxes_raw': len(boxes),
                'boxes_kept': len(detections),
                'boxes_dropped': len(dropped),
                'conf_min': min(confs) if confs else None,
                'conf_mean': sum(confs) / len(confs) if confs else None,
                'conf_max': max(confs) if confs else None,
                'dropped': sorted(dropped, key=lambda d: -d['conf']),
                'cells': [{'x': d['x'], 'y': d['y'],
                           'x1': d['x1'], 'y1': d['y1'], 'x2': d['x2'], 'y2': d['y2'],
                           'cls_name': d['cls_name'], 'cls': d['cls_name'],
                           'conf': d['conf']} for d in detections],
                'blur': _laplacian_variance(frame),
            }
        return annotated, status, status == "OK", packs, len(detections), len(bad_cells), debug


def crop_roi(frame, roi):
    """The part of the frame the station works on, given as fractions (x0, y0, x1, y1).

    Done before the model and before anything is drawn or stored, so the preview, the
    images saved against a result and the model input all cover the same area. Cropping
    instead of moving the camera costs nothing and gives each cell more pixels at the same
    imgsz - the cheapest of the resolution levers.
    """
    if not roi:
        return frame
    x0, y0, x1, y1 = roi
    if (x0, y0, x1, y1) == (0.0, 0.0, 1.0, 1.0):
        return frame
    height, width = frame.shape[:2]
    left, right = int(round(x0 * width)), int(round(x1 * width))
    top, bottom = int(round(y0 * height)), int(round(y1 * height))
    if right - left < 32 or bottom - top < 32:
        return frame
    return frame[top:bottom, left:right]


def _laplacian_variance(frame):
    """Focus measure: a low value means the frame is soft (out of focus, motion blur)."""
    try:
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        return float(cv2.Laplacian(grey, cv2.CV_64F).var())
    except Exception:
        return None
