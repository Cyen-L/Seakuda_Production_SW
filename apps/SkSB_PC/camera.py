# camera.py
"""Background camera + detection worker for the Run tab."""
from pathlib import Path

import cv2
from PyQt5.QtCore import QThread, pyqtSignal

from detection import PolarityDetector, crop_pack, encode_jpeg


class CameraWorker(QThread):
    """
    Reads frames from the camera, runs the model on every frame and emits the
    annotated frame plus its status. The model is loaded once, when the worker
    starts, so the camera and the model are ready as soon as the app opens.
    """

    frame_ready = pyqtSignal(object)                    # annotated BGR frame (numpy)
    status_ready = pyqtSignal(str, bool, int, int, int)  # (text, is_ok, packs, cells, bad)
    debug_ready = pyqtSignal(object)                    # per-frame measurements (debug mode)
    error = pyqtSignal(str)

    def __init__(self, camera_index, model_path, debug=False, frame_size=None, imgsz=None,
                 parent=None):
        super().__init__(parent)
        self._camera_index = camera_index
        self._model_path = model_path
        self._debug = debug
        self._frame_size = frame_size      # (width, height) to ask for, or None
        self._imgsz = imgsz                # model input size, or None for the default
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
        # what the model does. The driver may refuse; camera_info below reports what it
        # actually delivered, which is what the debug panel shows.
        if self._frame_size:
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, self._frame_size[0])
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self._frame_size[1])

        # What the camera actually gave us, not what was asked for.
        camera_info = {
            'width': int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0),
            'height': int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0),
            'fps': float(capture.get(cv2.CAP_PROP_FPS) or 0.0),
        }

        detector = self._load_detector(self._model_path)
        if detector is not None and self._debug:
            camera_info.update(detector.model_info())
            self.debug_ready.emit(dict(camera_info, camera=True))
        try:
            while self._running:
                ok, frame = capture.read()
                if not ok:
                    self.error.emit("Failed to read a frame from the camera")
                    break

                if detector is None:
                    self._latest_detection = (frame, [])
                    self.frame_ready.emit(frame)
                    self.status_ready.emit("Model unavailable", False, 0, 0, 0)
                    continue

                annotated, status, is_ok, packs, cells, bad, debug = detector.analyze(frame)
                self._latest_detection = (frame, packs)
                self.frame_ready.emit(annotated)
                self.status_ready.emit(status, is_ok, len(packs), cells, bad)
                if debug is not None:
                    debug.update(camera_info)
                    debug['status'] = status
                    self.debug_ready.emit(debug)
        finally:
            capture.release()

    def _load_detector(self, model_path):
        try:
            self.status_ready.emit(f"Loading model {Path(model_path).name} ...",
                                   False, 0, 0, 0)
            return PolarityDetector(model_path, debug=self._debug, imgsz=self._imgsz)
        except Exception as e:
            self.error.emit(f"Model load failed: {e}")
            return None
