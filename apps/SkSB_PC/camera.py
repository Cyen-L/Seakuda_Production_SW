# camera.py
"""Background camera + detection worker for the Run tab."""
import cv2
from PyQt5.QtCore import QThread, pyqtSignal

from detection import crop_pack, crop_roi, encode_jpeg
from detector import create_detector


class CameraWorker(QThread):
    """
    Reads frames from the camera, runs the configured detection backend on every
    frame and emits the annotated frame plus its status. The backend is built
    when the worker starts, so the camera and the detector are ready as soon as
    the app opens.
    """

    frame_ready = pyqtSignal(object)                    # annotated BGR frame (numpy)
    status_ready = pyqtSignal(str, bool, int, int, int)  # (text, is_ok, packs, cells, bad)
    error = pyqtSignal(str)

    def __init__(self, camera_index, method, frame_size=None, roi=None, parent=None):
        super().__init__(parent)
        self._camera_index = camera_index
        self._method = method              # backend name from [detection] method
        self._frame_size = frame_size      # (width, height) to ask for, or None
        self._roi = roi                    # (x0, y0, x1, y1) fractions, or None
        # (raw frame, annotated frame, per-pack details) of the last analysed frame,
        # updated together so a crop or image always matches the status it was derived from.
        self._latest_detection = None
        self._running = True

    def stop(self):
        """Ask the loop to leave after the current frame (called from the GUI thread)."""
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
        frame, _annotated, packs = latest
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
        frame = latest[0]
        return encode_jpeg(frame)

    def snapshot_images(self):
        """
        JPEG bytes of the most recent analysed frame, uncropped: (raw, marked) where
        marked is the annotated frame the model drew (polarity symbols and red boxes).
        Either entry is None when no frame has been analysed yet or encoding fails.
        """
        latest = self._latest_detection
        if latest is None:
            return None, None
        frame, annotated, _packs = latest
        return encode_jpeg(frame), encode_jpeg(annotated)

    def run(self):
        """Open the camera, load the detector, then analyse and emit every frame."""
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

        detector = self._load_detector()
        try:
            while self._running:
                ok, frame = capture.read()
                if not ok:
                    self.error.emit("Failed to read a frame from the camera")
                    break
                frame = crop_roi(frame, self._roi)

                if detector is None:
                    self._latest_detection = (frame, frame, [])
                    self.frame_ready.emit(frame)
                    self.status_ready.emit("Detection unavailable", False, 0, 0, 0)
                    continue

                result = detector.analyze(frame)
                self._latest_detection = (frame, result.annotated, result.packs)
                self.frame_ready.emit(result.annotated)
                self.status_ready.emit(result.status, result.is_ok, len(result.packs),
                                       result.cell_count, result.bad_count)
        finally:
            capture.release()

    def _load_detector(self):
        """Build the configured backend, or emit the error and return None on failure."""
        try:
            self.status_ready.emit(f"Loading detection ({self._method}) ...", False, 0, 0, 0)
            return create_detector(self._method)
        except Exception as e:
            self.error.emit(f"Detection unavailable: {e}")
            return None
