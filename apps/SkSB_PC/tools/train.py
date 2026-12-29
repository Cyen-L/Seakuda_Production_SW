r"""Fine-tune the polarity model on the corrected labels.

Intended for a machine with a GPU: at imgsz 960 a few hundred images take minutes per
epoch on a GPU and hours per epoch on a CPU. The script says so if no CUDA device is found,
and still runs - slowly - so the pipeline can be checked end to end.

Why these settings (see db/docs/pc_training.md for the reasoning):
  imgsz 960         the station infers at 960; training at the size you infer at is the
                    single biggest factor for small symbols
  hsv/scale/degrees the station sees exposure drift and slight pack angles; the model
                    should too
  mosaic 0.3        helps generally, but too much of it teaches the model cells at scales
                    the jig never produces
  fliplr 0.5        a mirrored + is still a +, so flipping is safe here (verified against
                    the golden set before the first release)

Usage (from apps/SkSB_PC, on the machine that trains):

    ..\..\env\Scripts\python.exe tools\train.py --epochs 150

Result: runs/polarity/weights/best.pt
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def parse_args(argv=None):
    """Parse the command-line options for the training run."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', default=None, help='default: training/data.yaml')
    parser.add_argument('--model', default=None, help='default: the weights config.ini names')
    parser.add_argument('--imgsz', type=int, default=960)
    parser.add_argument('--epochs', type=int, default=150)
    parser.add_argument('--batch', type=int, default=8)
    parser.add_argument('--device', default='', help="'' = auto, '0' = first GPU, 'cpu'")
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--project', default='runs')
    parser.add_argument('--name', default='polarity')
    parser.add_argument('--patience', type=int, default=30)
    parser.add_argument('--cache', action='store_true', help='cache images (needs RAM)')
    return parser.parse_args(argv)


def main(argv=None):
    """Check the dataset and starting weights, then fine-tune the YOLO model."""
    args = parse_args(argv)
    from ultralytics import YOLO

    data = Path(args.data) if args.data else Path(__file__).resolve().parent.parent / 'training' / 'data.yaml'
    if not data.is_file():
        print(f'no dataset at {data} - run db/ops/export_pc_images.py and tools/prelabel.py first')
        return 2

    if args.model:
        model_path = Path(args.model)
    else:
        import config
        model_path = config.model_path()
    if model_path is None or not Path(model_path).is_file():
        print(f'no starting model at {model_path}')
        return 2

    try:
        import torch
        cuda = torch.cuda.is_available()
    except Exception:
        cuda = False
    if args.device == 'cpu' or not cuda:
        print('NOTE: no CUDA device - this will be slow. A GPU machine or a cloud runtime '
              'is strongly recommended for a real training run.')

    model = YOLO(str(model_path))
    model.train(
        data=str(data),
        imgsz=args.imgsz,
        epochs=args.epochs,
        batch=args.batch,
        device=args.device or None,
        workers=args.workers,
        patience=args.patience,
        project=args.project,
        name=args.name,
        exist_ok=True,
        seed=0,
        cache=args.cache,
        # Lighting and geometry the station actually sees.
        hsv_h=0.015, hsv_s=0.5, hsv_v=0.5,
        degrees=3.0, translate=0.05, scale=0.4, shear=0.0, perspective=0.0,
        fliplr=0.5, flipud=0.0,
        mosaic=0.3, close_mosaic=10, mixup=0.0, copy_paste=0.0, erasing=0.0,
        plots=True,
    )
    best = Path(args.project) / args.name / 'weights' / 'best.pt'
    print(f'\nbest weights: {best}')
    print('Next: tools/evaluate.py --weights <that file> --data <the same data.yaml>')
    return 0


if __name__ == '__main__':
    sys.exit(main())
