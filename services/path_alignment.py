"""Near-field lateral geometry of tactile paving from YOLO detection boxes.

normalized_offset = (path_center_x - reference_center_x) / image_width
  > 0  -> paving is to the RIGHT of the user's reference line
  < 0  -> paving is to the LEFT
"""
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional, Sequence

# --- Tunable constants (see README alignment parameters) ---
ROI_TOP = 0.50          # near-field ROI, fraction of image height
ROI_BOTTOM = 0.90
EVAL_ROW = 0.70         # row at which path center is estimated
MIN_CONFIDENCE = 0.35   # geometry minimum confidence
CENTERED_THRESHOLD = 0.07
CORRECTION_THRESHOLD = 0.12
SEVERE_THRESHOLD = 0.22
HISTORY_LEN = 5


@dataclass
class Detection:
    x1: float
    y1: float
    x2: float
    y2: float
    conf: float

    @classmethod
    def from_seq(cls, seq: Sequence[float]) -> "Detection":
        return cls(*[float(v) for v in seq[:5]])


@dataclass
class Observation:
    valid: bool
    offset: Optional[float] = None       # normalized lateral offset
    confidence: float = 0.0
    state: str = "none"                  # none | centered | drift | correct | severe
    history: List[float] = field(default_factory=list)

    def to_dict(self) -> Dict:
        return {"valid": self.valid, "offset": self.offset, "confidence": round(self.confidence, 3),
                "state": self.state, "history": [round(h, 3) for h in self.history]}


def classify_offset(offset: float) -> str:
    a = abs(offset)
    if a >= SEVERE_THRESHOLD:
        return "severe"
    if a >= CORRECTION_THRESHOLD:
        return "correct"
    if a <= CENTERED_THRESHOLD:
        return "centered"
    return "drift"  # between centered band and correction entry


class PathGeometryEstimator:
    """Keeps temporal state scoped per visual stream (live camera, each recorded video)."""

    def __init__(self):
        self._history: Dict[str, Deque[float]] = {}

    def reset(self, stream_id: str) -> None:
        self._history.pop(stream_id, None)

    def estimate(self, detections: Sequence, width: int, height: int,
                 stream_id: str = "default") -> Observation:
        hist = self._history.setdefault(stream_id, deque(maxlen=HISTORY_LEN))
        if width <= 0 or height <= 0:
            return Observation(valid=False, history=list(hist))

        roi_top, roi_bot = ROI_TOP * height, ROI_BOTTOM * height
        eval_y = EVAL_ROW * height
        best, best_score = None, 0.0

        for raw in detections:
            d = raw if isinstance(raw, Detection) else Detection.from_seq(raw)
            if d.conf < MIN_CONFIDENCE:
                continue
            h = max(d.y2 - d.y1, 1e-6)
            overlap = max(0.0, min(d.y2, roi_bot) - max(d.y1, roi_top)) / h
            if overlap <= 0:
                continue
            crosses_row = d.y1 <= eval_y <= d.y2
            # near-field candidates that cross the evaluation row score highest
            score = d.conf * (0.5 + 0.5 * overlap) * (1.0 if crosses_row else 0.6)
            if score > best_score:
                best, best_score = d, score

        if best is None:
            return Observation(valid=False, history=list(hist))

        center_x = (best.x1 + best.x2) / 2.0
        offset = (center_x - width / 2.0) / width
        hist.append(offset)
        return Observation(valid=True, offset=offset, confidence=best.conf,
                           state=classify_offset(offset), history=list(hist))
