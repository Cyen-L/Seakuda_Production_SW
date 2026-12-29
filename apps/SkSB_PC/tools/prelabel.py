r"""Draft YOLO labels for the exported PC images, using the model the station runs today.

Labelling 28 cells per image by hand is the slow part; letting the current model guess and
having a human correct the guesses is what makes a few hundred images a day's work instead
of a week's. Every image also gets a row in review.csv sorted worst-first (fewest boxes,
lowest confidence), so the effort goes where the model is weakest.

The class order is checked against the model before anything is written: a silently swapped
order would relabel every image wrong, which is the one mistake this script must not make.

Usage (from apps/SkSB_PC):

    ..\..\env\Scripts\python.exe tools\prelabel.py --images training\images

Writes training\labels\*.txt (YOLO format), training\review.csv, and - with --split - the
images/, labels/ and data.yaml layout ultralytics expects for training.
"""
import argparse
import csv
import os
import random
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import paths  # noqa: E402

# The order the shipped model (weights/20260924.pt) uses: 0 is Positive, 1 is Negative.
# Checked before writing anything, because a swapped order would mislabel every image.
EXPECTED_NAMES = {0: 'Positive', 1: 'Negative'}


def parse_args(argv=None):
    """Parse the command-line options for the prelabel tool."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--images', required=True, help='folder of exported .jpg files')
    parser.add_argument('--weights', default=None,
                        help='model used for the draft labels (default: config.ini weight)')
    parser.add_argument('--imgsz', type=int, default=960)
    parser.add_argument('--conf', type=float, default=0.25,
                        help='draft boxes below this are dropped (the station keeps >= 0.75)')
    parser.add_argument('--split', type=float, default=0.2,
                        help='fraction kept for validation; 0 disables the dataset layout')
    parser.add_argument('--labels', default=None, help='default: <images>/../labels')
    return parser.parse_args(argv)


def resolve_weights(given):
    """The explicit --weights path, or the weight config.ini names when it is omitted."""
    if given:
        return Path(given)
    import config
    return config.model_path()


def main(argv=None):
    """Predict draft boxes per image, write YOLO label files and a review.csv to sort them."""
    args = parse_args(argv)
    from ultralytics import YOLO

    weights = resolve_weights(args.weights)
    if weights is None or not Path(weights).is_file():
        print(f'no model at {weights}')
        return 2

    model = YOLO(str(weights))
    names = {int(k): str(v) for k, v in model.names.items()}
    if names != EXPECTED_NAMES:
        print(f'refusing to write labels: the model calls its classes {names}, '
              f'this pipeline expects {EXPECTED_NAMES}. A swapped order would mislabel '
              f'every image.')
        return 3

    images = sorted(p for p in Path(args.images).iterdir()
                    if p.suffix.lower() in ('.jpg', '.jpeg', '.png'))
    if not images:
        print(f'no images in {args.images}')
        return 2
    labels_dir = Path(args.labels) if args.labels else Path(args.images).parent / 'labels'
    labels_dir.mkdir(parents=True, exist_ok=True)

    review = []
    for index, image in enumerate(images, 1):
        results = model.predict(str(image), conf=args.conf, imgsz=args.imgsz, verbose=False)
        boxes = results[0].boxes
        height, width = results[0].orig_shape
        lines = []
        confs = []
        for box in boxes:
            conf = float(box.conf)
            confs.append(conf)
            x1, y1, x2, y2 = map(float, box.xyxy[0])
            cx = (x1 + x2) / 2 / width
            cy = (y1 + y2) / 2 / height
            bw = (x2 - x1) / width
            bh = (y2 - y1) / height
            lines.append(f'{int(box.cls)} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}')
        (labels_dir / (image.stem + '.txt')).write_text('\n'.join(lines) + ('\n' if lines else ''),
                                                        encoding='utf-8')
        review.append({
            'image': image.name, 'boxes': len(lines),
            'conf_min': f'{min(confs):.3f}' if confs else '',
            'conf_mean': f'{sum(confs) / len(confs):.3f}' if confs else '',
        })
        if index % 20 == 0 or index == len(images):
            print(f'  {index}/{len(images)} images')

    review_path = Path(args.images).parent / 'review.csv'
    with open(review_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=('image', 'boxes', 'conf_min', 'conf_mean'))
        writer.writeheader()
        writer.writerows(sorted(review, key=lambda r: (r['boxes'], r['conf_min'] or '9')))
    print(f'labels  : {len(images)} file(s) in {labels_dir}')
    print(f'review  : {review_path} (fewest boxes / lowest confidence first)')

    if args.split > 0:
        write_dataset(Path(args.images), labels_dir, review, args.split, names)
    return 0


def write_dataset(images_dir, labels_dir, review, fraction, names):
    """Copy into the images/{train,val} + labels/{train,val} layout and write data.yaml."""
    root = images_dir.parent
    random.seed(20261021)          # a fixed split, so two runs compare the same val set
    shuffled = [row['image'] for row in review]
    random.shuffle(shuffled)
    cut = max(1, int(len(shuffled) * fraction))
    val = set(shuffled[:cut])

    for part, names_list in (('train', [n for n in shuffled if n not in val]),
                             ('val', sorted(val))):
        (root / 'images' / part).mkdir(parents=True, exist_ok=True)
        (root / 'labels' / part).mkdir(parents=True, exist_ok=True)
        for name in names_list:
            stem = Path(name).stem
            shutil.copy2(images_dir / name, root / 'images' / part / name)
            source = labels_dir / (stem + '.txt')
            if source.exists():
                shutil.copy2(source, root / 'labels' / part / (stem + '.txt'))

    (root / 'data.yaml').write_text(
        'path: ' + str(root.resolve()).replace('\\', '/') + '\n'
        'train: images/train\n'
        'val: images/val\n'
        'names:\n'
        + ''.join(f'  {index}: {name}\n' for index, name in sorted(names.items())),
        encoding='utf-8')
    print(f'dataset : train {len(shuffled) - len(val)}, val {len(val)}, '
          f'data.yaml in {root}')


if __name__ == '__main__':
    sys.exit(main())
