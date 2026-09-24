# camera.py
"""Background camera + detection worker for the Run tab."""
from pathlib import Path

import cv2
from PyQt5.QtCore import QThread, pyqtSignal

from detection import PolarityDetector, encode_jpeg


class CameraWorker(QThread):
    """
    Reads frames from the camera, runs the model on every frame and emits the
    annotated frame plus its status. The model is loaded once, when the worker
    starts, so the camera and the model are ready as soon as the app opens.
    """

    frame_ready = pyqtSignal(object)      # annotated BGR frame (numpy array)
    status_ready = pyqtSignal(str, bool)  # (status text, is_ok)
    error = pyqtSignal(str)

    def __init__(self, camera_index, model_path, parent=None):
        super().__init__(parent)
        self._camera_index = camera_index
        self._model_path = model_path
        self._latest_frame = None
        self._running = True

    def stop(self):
        self._running = False

    def snapshot_jpeg(self):
        """JPEG bytes of the most recent raw frame, or None when there is none."""
        frame = self._latest_frame
        if frame is None:
            return None
        return encode_jpeg(frame)

    def run(self):
        capture = cv2.VideoCapture(self._camera_index, cv2.CAP_DSHOW)
        if not capture.isOpened():
            self.error.emit(f"Cannot open camera {self._camera_index}")
            return

        detector = self._load_detector(self._model_path)
        try:
            while self._running:
                ok, frame = capture.read()
                if not ok:
                    self.error.emit("Failed to read a frame from the camera")
                    break

                self._latest_frame = frame

                if detector is None:
                    self.frame_ready.emit(frame)
                    self.status_ready.emit("Model unavailable", False)
                    continue

                annotated, status, is_ok, _ = detector.analyze(frame)
                self.frame_ready.emit(annotated)
                self.status_ready.emit(status, is_ok)
        finally:
            capture.release()

    def _load_detector(self, model_path):
        try:
            self.status_ready.emit(f"Loading model {Path(model_path).name} ...", False)
            return PolarityDetector(model_path)
        except Exception as e:
            self.error.emit(f"Model load failed: {e}")
            return None
