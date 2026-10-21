# camera.py
"""Background camera + detection worker for the Run tab."""
from pathlib import Path

import cv2
from PyQt5.QtCore import QThread, pyqtSignal

from detection import PolarityDetector, crop_pack, crop_roi, encode_jpeg


class CameraWorker(QThread):
    """
    Reads frames from the camera, runs the model on every frame and emits the
    annotated frame plus its status. The model is loaded once, when the worker
    starts, so the camera and the model are ready as soon as the app opens.
    """

    frame_ready = pyqtSignal(object)                    # annotated BGR frame (numpy)
    status_ready = pyqtSignal(str, bool, int, int, int)  # (text, is_ok, packs, cells, bad)
    error = pyqtSignal(str)

    def __init__(self, camera_index, model_path, frame_size=None, imgsz=None, roi=None,
                 parent=None):
        super().__init__(parent)
        self._camera_index = camera_index
        self._model_path = model_path
        self._frame_size = frame_size      # (width, height) to ask for, or None
        self._imgsz = imgsz                # model input size, or None for the default
        self._roi = roi                    # (x0, y0, x1, y1) fractions, or None
        # (raw frame, per-pack details) of the last analysed frame, updated
        # together so a crop always matches the status it was derived from.
        self._latest_detection = None
        self._running = True

    def stop(self):
        self._running = False

    def snapshot_pack_crops(self):
        """
        JPEG bytes of the most recent analysed frame, cropped to each detected
        pack and ordered top to bottom. An entry is None when its crop cannot
        be encoded; the list is empty when no frame has been analysed yet.
        """
        latest = self._latest_detection
        if latest is None:
            return []
        frame, packs = latest
        return [encode_jpeg(crop_pack(frame, pack['bbox'])) for pack in packs]

    def snapshot_frame(self):
        """
        JPEG bytes of the most recent analysed frame, uncropped, or None when no
        frame has been analysed yet or it cannot be encoded. A forced pass whose
        packs cannot be matched to the entered serial numbers stores this
        instead of a per-pack crop.
        """
        latest = self._latest_detection
        if latest is None:
            return None
        frame, _ = latest
        return encode_jpeg(frame)

    def run(self):
        capture = cv2.VideoCapture(self._camera_index, cv2.CAP_DSHOW)
        if not capture.isOpened():
            self.error.emit(f"Cannot open camera {self._camera_index}")
            return

        # Ask for the configured mode before reading anything: most drivers default to
        # 640x480, and a cell whose symbol is ten pixels wide cannot be resolved no matter
        # what the model does. The driver may refuse; the Log line from the Run tab records
        # what was asked for, and train.ipynb reports what the camera actually delivers.
        if self._frame_size:
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, self._frame_size[0])
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self._frame_size[1])

        detector = self._load_detector(self._model_path)
        try:
            while self._running:
                ok, frame = capture.read()
                if not ok:
                    self.error.emit("Failed to read a frame from the camera")
                    break
                frame = crop_roi(frame, self._roi)

                if detector is None:
                    self._latest_detection = (frame, [])
                    self.frame_ready.emit(frame)
                    self.status_ready.emit("Model unavailable", False, 0, 0, 0)
                    continue

                annotated, status, is_ok, packs, cells, bad, _debug = detector.analyze(frame)
                self._latest_detection = (frame, packs)
                self.frame_ready.emit(annotated)
                self.status_ready.emit(status, is_ok, len(packs), cells, bad)
        finally:
            capture.release()

    def _load_detector(self, model_path):
        try:
            self.status_ready.emit(f"Loading model {Path(model_path).name} ...",
                                   False, 0, 0, 0)
            return PolarityDetector(model_path, imgsz=self._imgsz)
        except Exception as e:
            self.error.emit(f"Model load failed: {e}")
            return None
