# detector.py
"""Detection backends: the one interface the camera loop talks to.

A backend turns one camera frame into a DetectionResult. How it does that - a
YOLO model, a classical CV pipeline, a different framework - is the backend's own
business; the station never imports a specific one. To try another method, add an
implementation and name it in config.ini under [detection] method.

The pack rules are deliberately not part of a backend. What counts as a pack
(28 cells in 10 + 11 + 7 rows) and which polarity pattern is correct live in
detection.py and are shared by every backend, so a new method is judged by the
same rules - and tools/evaluate.py keeps scoring models against the station's
real verdict.
"""
from dataclasses import dataclass, field

import config

# The backends this build ships. A name outside this list is a configuration
# mistake, not something to fall back from: the station revision names the method
# that produced a result, so quietly running one method while config.ini asks for
# another would make that record wrong.
METHODS = ('yolo',)


@dataclass
class DetectionResult:
    """One analysed frame, in the shape the Run tab and the image store expect.

    `packs` holds one dict per pack, ordered top to bottom. Every entry must carry
    `bbox` - the pixel box (x1, y1, x2, y2) around that pack - because a run stores
    one cropped image per scanned serial number and pairs the crops to the serial
    numbers by this order. A backend that only answers OK / NG cannot be recorded
    that way; it would force every pass to store the whole frame instead.
    """

    annotated: object
    status: str
    is_ok: bool
    packs: list = field(default_factory=list)
    cell_count: int = 0
    bad_count: int = 0
    debug: dict = None


def create_detector(method=None, cfg=None):
    """Build the backend named by `method`, or by config.ini when it is None.

    `cfg` is the [detection] section, handed to the backend so each method reads
    its own settings (a weight file, a threshold, a template folder) without the
    camera loop knowing any of them.

    The imports are static on purpose: PyInstaller has to see every backend at
    build time, so a backend listed in METHODS must be imported here rather than
    looked up by name at runtime.
    """
    name = (method or config.detector_method()).strip().lower()
    if name == 'yolo':
        from detector_yolo import YoloDetector
        return YoloDetector(cfg)
    raise ValueError(f"Unknown detection method {name!r}; config.ini [detection] "
                     f"method must be one of: {', '.join(METHODS)}")
