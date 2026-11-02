# detector_yolo.py
"""The YOLO backend: a .pt model, its boxes, and the config settings it needs.

Everything in this file is specific to that method - the weight file, the
confidence floor and threshold, `imgsz`. A different backend does not inherit
any of it; it implements detector.create_detector()'s contract instead and reads
its own settings from the same [detection] section.
"""
import time

import cv2

import config
from detection import annotate_frame, evaluate_detections, laplacian_variance
from detector import DetectionResult

CONF_THRESHOLD = 0.75


class YoloDetector:
    """Wraps a YOLO model and turns camera frames into polarity results."""

    # Model settings, also reported by the debug panel: what the run actually uses,
    # not what the documentation claims. imgsz comes from config.ini; these are the
    # defaults when it is not set.
    IMG_SIZE = 640
    CONF_FLOOR = 0.25

    def __init__(self, cfg=None, debug=False):
        self._cfg = cfg if cfg is not None else config.load_detection_config()
        self._debug = debug

        model_path = config.model_path(self._cfg)
        if model_path is None:
            raise ValueError("No model configured in config.ini ([detection] weight)")
        if not model_path.is_file():
            raise FileNotFoundError(f"Model file not found: {model_path}")

        # Imported here, not at module level: ultralytics pulls in torch, which is
        # slow to import and must not be loaded when another backend is selected.
        from ultralytics import YOLO
        self._model = YOLO(str(model_path))
        self.model_path = str(model_path)
        self.imgsz = config.inference_size(self._cfg)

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
        Run detection on one frame and return a DetectionResult.

        `packs` is the per-pack detail ordered top to bottom, `cell_count` is the
        number of cells the model found in the frame and `bad_count` is how many
        of them are marked as wrong on the annotated frame. The annotated frame
        carries the polarity symbol of every detected cell, whether a run is in
        progress or not.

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
                'blur': laplacian_variance(frame),
            }

        return DetectionResult(annotated=annotated, status=status,
                               is_ok=status == "OK", packs=packs,
                               cell_count=len(detections), bad_count=len(bad_cells),
                               debug=debug)
