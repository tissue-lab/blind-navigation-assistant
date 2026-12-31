"""Specialized obstacle & surface-hazard detection (potholes, curbs, tactile paving).

Supports two modes:
1. Trained custom YOLO hazard weights (e.g. `yolo/hazards_best.pt` or unified `yolo/best.pt`).
2. Classical computer-vision fallback heuristics (OpenCV if installed, otherwise NumPy/Pillow):
   - Tactile paving: reuses `services.color_detector` (yellow vertical near-field band).
   - Potential curb / step edge: strong horizontal edge strip spanning the lower ROI.
   - Potential pothole / depression: compact dark low-variance anomaly surrounded by
     brighter road pavement inside the lower ROI.

Important: Classical heuristics are explicitly tagged `source: "heuristic"` and use
conservative confidence scores. They can produce false positives on shadows, painted
lines, or dark grates; fine-tuned YOLO weights provide much stronger accuracy.
"""
import io
from typing import Dict, List, Tuple

import numpy as np
from PIL import Image

from services.color_detector import detect_image as detect_tactile_color

WORK_WIDTH = 320
HAZARD_CLASSES = {"pothole", "curb", "tactile_paving", "stairs", "step", "bollard", "crack"}

try:
    import cv2  # type: ignore

    HAS_CV2 = True
except Exception:
    cv2 = None
    HAS_CV2 = False


def _to_gray(rgb: np.ndarray) -> np.ndarray:
    if HAS_CV2:
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    return (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]).astype(np.uint8)


def _detect_curb_edges(gray: np.ndarray, scale: float) -> List[Dict]:
    """Find strong, wide horizontal edge bands in the lower ROI (potential curb/step)."""
    h, w = gray.shape
    r0, r1 = int(0.55 * h), int(0.92 * h)
    roi = gray[r0:r1].astype(np.float32)
    if roi.shape[0] < 16 or w < 32:
        return []

    if HAS_CV2:
        blurred = cv2.GaussianBlur(roi, (5, 5), 0)
        gy = np.abs(cv2.Sobel(blurred, cv2.CV_32F, 0, 1, ksize=3))
        gx = np.abs(cv2.Sobel(blurred, cv2.CV_32F, 1, 0, ksize=3))
    else:
        gy = np.abs(np.diff(roi, axis=0, prepend=roi[:1]))
        gx = np.abs(np.diff(roi, axis=1, prepend=roi[:, :1]))

    # Keep rows dominated by horizontal gradient (much stronger vertically than horizontally)
    horiz_mask = (gy > 35.0) & (gy > 1.8 * (gx + 5.0))
    row_strength = horiz_mask.mean(axis=1)
    peak_idx = int(np.argmax(row_strength))
    peak_val = float(row_strength[peak_idx])

    # Require a wide continuous horizontal edge spanning >= 55% of frame width
    if peak_val < 0.55:
        return []

    # Reject uniform busy textures where almost every row has edges
    if float(row_strength.mean()) > 0.35:
        return []

    # Bounding band around the peak row
    active_rows = np.where(row_strength >= max(0.35, peak_val * 0.65))[0]
    y1_roi = int(active_rows[0])
    y2_roi = int(active_rows[-1])
    if y2_roi - y1_roi > int(0.18 * h):
        return []  # too tall to be a single curb edge

    cols = np.where(horiz_mask[max(0, y1_roi - 1):min(horiz_mask.shape[0], y2_roi + 2)].any(axis=0))[0]
    if cols.size < int(0.45 * w):
        return []

    x1, x2 = int(cols[0]), int(cols[-1])
    y1 = r0 + max(0, y1_roi - 4)
    y2 = min(h - 1, r0 + y2_roi + 6)
    inv = 1.0 / scale
    conf = round(min(0.62, 0.30 + (peak_val - 0.50) * 0.65), 3)
    return [{
        "label": "curb",
        "conf": conf,
        "bbox": [round(x1 * inv, 1), round(y1 * inv, 1), round((x2 + 1) * inv, 1), round((y2 + 1) * inv, 1)],
        "source": "heuristic",
        "category": "hazard",
    }]


def _detect_pothole_candidates(gray: np.ndarray, scale: float) -> List[Dict]:
    """Detect compact dark depressions surrounded by brighter pavement in lower ROI."""
    h, w = gray.shape
    r0, r1 = int(0.58 * h), int(0.95 * h)
    roi = gray[r0:r1]
    if roi.size == 0 or roi.shape[0] < 16 or w < 32:
        return []

    # Require pavement-like brightness and moderate uniformity so dark night scenes don't trigger.
    median_val = float(np.median(roi))
    if median_val < 85.0:
        return []

    # Dark pixel threshold significantly below surrounding pavement brightness.
    dark_thresh = max(18.0, min(65.0, median_val * 0.48))
    dark_mask = (roi < dark_thresh).astype(np.uint8)
    dark_fraction = float(dark_mask.mean())
    if dark_fraction < 0.008 or dark_fraction > 0.22:
        return []

    if not HAS_CV2:
        return _detect_pothole_numpy(dark_mask, roi, median_val, r0, w, h, scale)

    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    cleaned = cv2.morphologyEx(dark_mask * 255, cv2.MORPH_OPEN, kernel)
    cleaned = cv2.morphologyEx(cleaned, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(cleaned, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    out: List[Dict] = []
    roi_area = float(roi.shape[0] * w)
    inv = 1.0 / scale
    for cnt in sorted(contours, key=cv2.contourArea, reverse=True)[:3]:
        area = cv2.contourArea(cnt)
        if area < 0.012 * roi_area or area > 0.22 * roi_area:
            continue
        x, y, bw, bh = cv2.boundingRect(cnt)
        aspect = bw / float(max(bh, 1))
        if not (0.55 <= aspect <= 4.5):
            continue
        # Reject regions touching frame bottom/left/right edge heavily (likely shadows/legs)
        if x <= 1 or x + bw >= w - 1:
            continue
        # Contrast check against a padded ring around the candidate
        px1, py1 = max(0, x - 8), max(0, y - 8)
        px2, py2 = min(w, x + bw + 8), min(roi.shape[0], y + bh + 8)
        ring = roi[py1:py2, px1:px2]
        inner = roi[y:y + bh, x:x + bw]
        contrast = float(np.median(ring) - np.mean(inner))
        if contrast < 35.0:
            continue
        fill_ratio = area / float(max(bw * bh, 1))
        if fill_ratio < 0.42:
            continue
        conf = round(min(0.65, 0.28 + (contrast / 180.0) * 0.35 + fill_ratio * 0.1), 3)
        out.append({
            "label": "pothole",
            "conf": conf,
            "bbox": [round(x * inv, 1), round((r0 + y) * inv, 1),
                     round((x + bw) * inv, 1), round((r0 + y + bh) * inv, 1)],
            "source": "heuristic",
            "category": "hazard",
        })
    return out


def _detect_pothole_numpy(
    dark_mask: np.ndarray, roi: np.ndarray, median_val: float,
    r0: int, w: int, h: int, scale: float
) -> List[Dict]:
    """Minimal NumPy fallback if OpenCV is unavailable."""
    ys, xs = np.where(dark_mask > 0)
    if ys.size == 0:
        return []
    x1, x2 = int(xs.min()), int(xs.max())
    y1, y2 = int(ys.min()), int(ys.max())
    bw, bh = x2 - x1 + 1, y2 - y1 + 1
    if x1 <= 1 or x2 >= w - 2:
        return []
    box_area = bw * bh
    roi_area = roi.shape[0] * w
    if not (0.015 * roi_area <= box_area <= 0.22 * roi_area):
        return []
    fill = float(dark_mask[y1:y2 + 1, x1:x2 + 1].mean())
    if fill < 0.55:
        return []
    contrast = median_val - float(roi[y1:y2 + 1, x1:x2 + 1].mean())
    if contrast < 45.0:
        return []
    inv = 1.0 / scale
    return [{
        "label": "pothole",
        "conf": round(min(0.55, 0.28 + (contrast / 200.0) * 0.25), 3),
        "bbox": [round(x1 * inv, 1), round((r0 + y1) * inv, 1),
                 round((x2 + 1) * inv, 1), round((r0 + y2 + 1) * inv, 1)],
        "source": "heuristic",
        "category": "hazard",
    }]


def _detect_stairs_candidates(gray: np.ndarray, scale: float) -> List[Dict]:
    """Detect groups of >= 3 roughly evenly spaced horizontal step edges (potential stairs).

    Works for both ascending and descending staircases viewed from chest/handheld height.
    Explicitly tagged `source: "heuristic"` because window blinds, shelves, or slatted
    fences can resemble stairs; custom-trained YOLO weights (`yolo/hazards_best.pt`)
    should be used for reliable real-world stairs detection.
    """
    h, w = gray.shape
    r0, r1 = int(0.30 * h), int(0.96 * h)
    roi = gray[r0:r1].astype(np.float32)
    rh = roi.shape[0]
    if rh < 32 or w < 32:
        return []

    if HAS_CV2:
        blurred = cv2.GaussianBlur(roi, (5, 5), 0)
        gy = np.abs(cv2.Sobel(blurred, cv2.CV_32F, 0, 1, ksize=3))
        gx = np.abs(cv2.Sobel(blurred, cv2.CV_32F, 1, 0, ksize=3))
    else:
        gy = np.abs(np.diff(roi, axis=0, prepend=roi[:1]))
        gx = np.abs(np.diff(roi, axis=1, prepend=roi[:, :1]))

    horiz_mask = (gy > 32.0) & (gy > 1.7 * (gx + 5.0))
    row_strength = horiz_mask.mean(axis=1)

    # Reject completely chaotic textures where almost every row looks like an edge
    if float(row_strength.mean()) > 0.42:
        return []

    min_row_strength = 0.32
    min_peak_sep = max(6, int(0.05 * rh))
    # Find local maxima rows above min_row_strength with non-maximum suppression by min_peak_sep
    candidate_rows = np.where(row_strength >= min_row_strength)[0]
    if candidate_rows.size == 0:
        return []

    peaks: List[int] = []
    for idx in sorted(candidate_rows, key=lambda r: float(row_strength[r]), reverse=True):
        r = int(idx)
        if all(abs(r - p) >= min_peak_sep for p in peaks):
            peaks.append(r)
    peaks.sort()

    # Too few (likely a single curb/table edge) or too many (likely blinds/fabric pattern)
    if len(peaks) < 3 or len(peaks) > 14:
        return []

    # Find the longest contiguous run of regularly spaced peaks
    gaps = [peaks[i + 1] - peaks[i] for i in range(len(peaks) - 1)]
    # Evaluate all sub-runs of >= 3 peaks to ignore 1 stray ceiling/curb line
    best_run: List[int] = []
    for start in range(len(peaks) - 2):
        for end in range(start + 3, len(peaks) + 1):
            sub_gaps = gaps[start:end - 1]
            mean_gap = float(np.mean(sub_gaps))
            if mean_gap < min_peak_sep:
                continue
            cv_gap = float(np.std(sub_gaps)) / mean_gap
            # Stairs in perspective may narrow gradually upward, so allow CV <= 0.55
            if cv_gap <= 0.55 and (end - start) > len(best_run):
                best_run = peaks[start:end]

    if len(best_run) < 3:
        return []

    # Verify horizontal column overlap: the detected step lines must share a wide common span
    col_hits = horiz_mask[best_run].mean(axis=0)
    shared_cols = np.where(col_hits >= 0.5)[0]
    if shared_cols.size < int(0.32 * w):
        return []

    # Restrict bounding box to the contiguous horizontal span covering the steps
    x1 = int(shared_cols[0])
    x2 = int(shared_cols[-1])
    span_w = x2 - x1 + 1
    if span_w < int(0.32 * w):
        return []

    y1 = max(0, r0 + best_run[0] - 5)
    y2 = min(h - 1, r0 + best_run[-1] + 6)
    avg_strength = float(np.mean([row_strength[p] for p in best_run]))
    conf = round(min(0.64, 0.30 + min(0.18, (len(best_run) - 2) * 0.045) + avg_strength * 0.22), 3)
    inv = 1.0 / scale
    return [{
        "label": "stairs",
        "conf": conf,
        "bbox": [round(x1 * inv, 1), round(y1 * inv, 1), round((x2 + 1) * inv, 1), round((y2 + 1) * inv, 1)],
        "source": "heuristic",
        "category": "hazard",
    }]


def _boxes_overlap_vert(a: List[float], b: List[float]) -> bool:
    inter_x = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    inter_y = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    if inter_x <= 0 or inter_y <= 0:
        return False
    area_b = max(1.0, (b[2] - b[0]) * (b[3] - b[1]))
    return (inter_x * inter_y) / area_b >= 0.45


def detect_hazards_image(
    img: Image.Image,
    include_tactile: bool = True,
    include_curb: bool = True,
    include_pothole: bool = True,
    include_stairs: bool = True,
) -> Tuple[List[Dict], int, int]:
    """Run classical fallback detectors for specialized surface hazards on a PIL Image."""
    ow, oh = img.size
    rgb_img = img.convert("RGB")
    detections: List[Dict] = []

    if include_tactile:
        boxes, _, _ = detect_tactile_color(rgb_img)
        for b in boxes:
            detections.append({
                "label": "tactile_paving",
                "conf": round(float(b[4]), 3),
                "bbox": [round(float(v), 1) for v in b[:4]],
                "source": "heuristic",
                "category": "paving",
            })

    if include_curb or include_pothole or include_stairs:
        scale = WORK_WIDTH / float(ow) if ow > WORK_WIDTH else 1.0
        small = rgb_img.resize((max(1, int(ow * scale)), max(1, int(oh * scale))))
        gray = _to_gray(np.asarray(small))
        stairs_dets = _detect_stairs_candidates(gray, scale) if include_stairs else []
        detections.extend(stairs_dets)
        if include_curb:
            for curb in _detect_curb_edges(gray, scale):
                # Avoid reporting a single curb edge right inside a detected staircase
                if any(_boxes_overlap_vert(st["bbox"], curb["bbox"]) for st in stairs_dets):
                    continue
                detections.append(curb)
        if include_pothole:
            detections.extend(_detect_pothole_candidates(gray, scale))

    return detections, ow, oh


def detect_hazards(image_bytes: bytes, **kwargs) -> Tuple[List[Dict], int, int]:
    img = Image.open(io.BytesIO(image_bytes))
    img.load()
    return detect_hazards_image(img, **kwargs)
