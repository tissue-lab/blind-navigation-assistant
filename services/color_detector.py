"""Classical-CV fallback detector for (yellow) tactile paving.

Used when YOLO weights/ultralytics are not available. It looks for a vertical band of
yellow pixels, mostly in the near-field part of the image, and returns it as a box in
the same format the YOLO detector produces: [x1, y1, x2, y2, confidence].

Limits (be aware): it only finds YELLOW paving, and can be fooled by other yellow
objects (road paint, signs, clothing). A trained YOLO model is more robust.
"""
import io
from typing import List, Tuple

import numpy as np
from PIL import Image

WORK_WIDTH = 160            # image is downscaled to this width for speed
ROI_TOP, ROI_BOTTOM = 0.50, 0.90
# PIL HSV uses 0-255 for every channel; yellow hue (~60 deg) is ~42
HUE_MIN, HUE_MAX = 28, 52
SAT_MIN, VAL_MIN = 110, 120
COLUMN_FILL_MIN = 0.12      # a column counts if >=12% of its ROI pixels are yellow
MAX_GAP_COLUMNS = 2         # tolerate small gaps inside the band
MIN_BAND_COLUMNS = 3
MIN_MASK_FRACTION = 0.004   # of ROI pixels; below this we report nothing


def yellow_mask(img: Image.Image) -> np.ndarray:
    hsv = np.asarray(img.convert("HSV"))
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    return (h >= HUE_MIN) & (h <= HUE_MAX) & (s >= SAT_MIN) & (v >= VAL_MIN)


def _longest_run(flags: np.ndarray) -> Tuple[int, int]:
    """Longest run of True values, allowing gaps of up to MAX_GAP_COLUMNS. Returns (start, end)."""
    best = (0, -1)
    start = None
    last_true = None
    for i, f in enumerate(flags):
        if f:
            if start is None:
                start = i
            last_true = i
        elif start is not None and i - last_true > MAX_GAP_COLUMNS:
            if last_true - start > best[1] - best[0]:
                best = (start, last_true)
            start = last_true = None
    if start is not None and last_true - start > best[1] - best[0]:
        best = (start, last_true)
    return best


def detect_image(img: Image.Image) -> Tuple[List[List[float]], int, int]:
    """Returns (boxes, original_width, original_height)."""
    ow, oh = img.size
    scale = WORK_WIDTH / float(ow) if ow > WORK_WIDTH else 1.0
    small = img.convert("RGB").resize((max(1, int(ow * scale)), max(1, int(oh * scale))))
    w, h = small.size
    mask = yellow_mask(small)

    r0, r1 = int(ROI_TOP * h), int(ROI_BOTTOM * h)
    roi = mask[r0:r1]
    if roi.size == 0 or roi.mean() < MIN_MASK_FRACTION:
        return [], ow, oh

    col_fill = roi.mean(axis=0)
    flags = col_fill >= COLUMN_FILL_MIN
    x_start, x_end = _longest_run(flags)
    if x_end - x_start + 1 < MIN_BAND_COLUMNS:
        return [], ow, oh

    band = mask[:, x_start:x_end + 1]
    rows = np.where(band.any(axis=1))[0]
    if rows.size == 0:
        return [], ow, oh
    y_start, y_end = int(rows[0]), int(rows[-1])

    roi_band = roi[:, x_start:x_end + 1]
    fill = float(roi_band.mean())
    conf = float(min(0.95, 0.35 + fill))

    inv = 1.0 / scale
    box = [x_start * inv, y_start * inv, (x_end + 1) * inv, (y_end + 1) * inv, conf]
    return [box], ow, oh


def detect(image_bytes: bytes) -> Tuple[List[List[float]], int, int]:
    img = Image.open(io.BytesIO(image_bytes))
    img.load()
    return detect_image(img)
