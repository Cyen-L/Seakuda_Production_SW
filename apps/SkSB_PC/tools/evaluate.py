r"""Score a model the way the station scores a frame, not the way a benchmark does.

mAP answers "how good are these boxes on average"; the station asks two harder questions:

  * did every cell get detected? The frame is skipped unless the count is exact.
  * does the polarity pattern check pass? One wrong cell fails the pack.

So the predictions are fed through the station's own `evaluate_detections()` and the
result is compared with the hand labels. Reported per run:

  complete      frames whose predicted cell count equals the labelled count
  cells right   matched cells (IoU >= threshold) whose class agrees with the label
  PASS          frames the station would pass (its pattern check returns OK)
  false pass    frames the station passes while a labelled cell says otherwise
                -> must be 0; this is the number that decides whether a model may ship

Usage (from apps/SkSB_PC):

    ..\..\env\Scripts\python.exe tools\evaluate.py --weights runs\polarity\weights\best.pt
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def parse_args(argv=None):
    """Parse the command-line options; the confidence default is the station's own."""
    from detector_yolo import CONF_THRESHOLD

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--weights', required=True)
    parser.add_argument('--data', default=None, help='default: training/data.yaml')
    parser.add_argument('--imgsz', type=int, default=960)
    parser.add_argument('--conf', type=float, default=CONF_THRESHOLD,
                        help='the station keeps boxes from this confidence up '
                             '(default: the backend threshold)')
    parser.add_argument('--iou', type=float, default=0.5, help='box match threshold')
    parser.add_argument('--worst', type=int, default=10, help='how many failures to list')
    return parser.parse_args(argv)


def load_data(path):
    """Resolve the validation images folder from a YOLO data.yaml."""
    import yaml
    with open(path, encoding='utf-8') as f:
        data = yaml.safe_load(f)
    root = Path(data.get('path') or Path(path).parent)
    return (root / data['val']).resolve()


def read_labels(path, width, height):
    """Read one YOLO label file as (cls, x1, y1, x2, y2) boxes in pixel coordinates."""
    boxes = []
    if not path.exists():
        return boxes
    for line in path.read_text(encoding='utf-8').splitlines():
        parts = line.split()
        if len(parts) != 5:
            continue
        cls, cx, cy, bw, bh = int(parts[0]), *map(float, parts[1:])
        boxes.append((cls, (cx - bw / 2) * width, (cy - bh / 2) * height,
                      (cx + bw / 2) * width, (cy + bh / 2) * height))
    return boxes


def iou(a, b):
    """Intersection over union of two (x1, y1, x2, y2) boxes."""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    iy = max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = ix * iy
    union = (max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
             + max(0.0, bx2 - bx1) * max(0.0, by2 - by1) - inter)
    return inter / union if union > 0 else 0.0


def main(argv=None):
    """Score the model on the validation set through the station's own verdict logic."""
    args = parse_args(argv)
    from ultralytics import YOLO

    from detection import evaluate_detections

    data_path = Path(args.data) if args.data else \
        Path(__file__).resolve().parent.parent / 'training' / 'data.yaml'
    if not Path(args.weights).is_file() or not data_path.is_file():
        print(f'missing weights ({args.weights}) or data ({data_path})')
        return 2

    images_dir = load_data(data_path)
    labels_dir = Path(str(images_dir).replace('images', 'labels'))
    images = sorted(p for p in images_dir.iterdir()
                    if p.suffix.lower() in ('.jpg', '.jpeg', '.png'))
    if not images:
        print(f'no validation images in {images_dir}')
        return 2

    model = YOLO(str(args.weights))
    names = {int(k): str(v) for k, v in model.names.items()}
    frames = complete = matched_total = correct_total = station_pass = false_pass = 0
    failures = []

    for image in images:
        result = model.predict(str(image), conf=args.conf, imgsz=args.imgsz, verbose=False)[0]
        height, width = result.orig_shape
        predicted = []
        detections = []
        for box in result.boxes:
            x1, y1, x2, y2 = map(float, box.xyxy[0])
            cls = int(box.cls)
            predicted.append((cls, x1, y1, x2, y2))
            detections.append({'x': (x1 + x2) / 2, 'y': (y1 + y2) / 2,
                               'x1': x1, 'y1': y1, 'x2': x2, 'y2': y2,
                               'cls_name': names[cls], 'conf': float(box.conf)})
        truth = read_labels(labels_dir / (image.stem + '.txt'), width, height)

        frames += 1
        counts_equal = len(predicted) == len(truth)
        complete += counts_equal

        used = set()
        matched = correct = 0
        for cls, *box in truth:
            best, best_iou = None, args.iou
            for index, entry in enumerate(predicted):
                if index in used:
                    continue
                score = iou(box, entry[1:])
                if score >= best_iou:
                    best, best_iou = index, score
            if best is None:
                continue
            used.add(best)
            matched += 1
            if predicted[best][0] == cls:
                correct += 1
        matched_total += matched
        correct_total += correct

        # The station's own verdict on the same boxes.
        status, _errors, _bad, _packs = evaluate_detections(detections)
        station_ok = status == 'OK'
        station_pass += station_ok

        labels_agree = counts_equal and matched == len(truth) and correct == matched
        if station_ok and not labels_agree:
            false_pass += 1
        if not station_ok or not labels_agree:
            failures.append((image.name, len(truth), len(predicted), matched, correct,
                             'pass' if station_ok else status[:40]))

    print(f'images      : {frames}  ({images_dir})')
    print(f'complete    : {complete}/{frames} frames with the exact cell count')
    print(f'cells right : {correct_total}/{matched_total} matched cells'
          + (f' ({correct_total / matched_total * 100:.1f}%)' if matched_total else ''))
    print(f'PASS        : {station_pass}/{frames} frames the station would pass '
          f'({station_pass / frames * 100:.1f}%)')
    print(f'false pass  : {false_pass}  (must be 0)')

    if failures:
        print(f'\nworst {min(args.worst, len(failures))} problem frames '
              f'(image, labelled, predicted, matched, correct, station):')
        for row in sorted(failures, key=lambda r: (r[5] == 'pass', r[2] - r[3]))[:args.worst]:
            print('   ', row)
    return 0 if false_pass == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
