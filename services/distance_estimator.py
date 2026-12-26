"""Approximate monocular distance estimation for detected obstacles and hazards.

Uses a pinhole-camera height heuristic when a class has a reliable typical height:
    distance_m = (known_height_m * focal_length_px) / bbox_height_px

For flat ground-plane hazards (potholes, curbs, tactile paving) or unknown classes,
it falls back to a ground-plane vertical-anchor heuristic derived from camera height
and vertical field of view.

Note: Monocular distance estimates are APPROXIMATE and depend on camera focal length,
mounting height, tilt, and actual object size. They must be used only as assistive cues.
"""
import math
from typing import Dict, Optional, Tuple

# Default calibrated focal length in pixels for a typical 640x480 webcam (~60° HFOV).
# Scales proportionally when image height differs from REFERENCE_HEIGHT_PX.
DEFAULT_FOCAL_PX = 554.0
REFERENCE_HEIGHT_PX = 480.0
DEFAULT_CAMERA_HEIGHT_M = 1.45
DEFAULT_VFOV_DEG = 46.0
DEFAULT_PITCH_DEG = 10.0  # slight downward tilt for chest/handheld walking camera

MIN_DISTANCE_M = 0.3
MAX_DISTANCE_M = 30.0

# Typical real-world object heights in meters (COCO + custom navigation classes).
KNOWN_HEIGHTS_M: Dict[str, float] = {
    "person": 1.68,
    "chair": 0.85,
    "couch": 0.85,
    "sofa": 0.85,
    "bed": 0.60,
    "dining table": 0.76,
    "table": 0.76,
    "desk": 0.76,
    "bench": 0.48,
    "potted plant": 0.65,
    "backpack": 0.45,
    "handbag": 0.32,
    "bag": 0.42,
    "suitcase": 0.62,
    "umbrella": 0.90,
    "bottle": 0.25,
    "cup": 0.12,
    "laptop": 0.25,
    "tv": 0.58,
    "monitor": 0.40,
    "cell phone": 0.15,
    "bicycle": 1.05,
    "motorcycle": 1.15,
    "car": 1.50,
    "truck": 3.00,
    "bus": 3.10,
    "train": 3.60,
    "dog": 0.50,
    "cat": 0.28,
    "fire hydrant": 0.75,
    "stop sign": 0.75,
    "traffic light": 0.90,
    "parking meter": 1.25,
    "bollard": 0.85,
    "pole": 2.40,
    "trash_bin": 0.85,
    "door": 2.05,
    "sign": 0.70,
    "obstacle": 0.80,
}

# Flat or ground-hugging classes where vertical bbox bottom is more reliable than height.
GROUND_PLANE_CLASSES = {"pothole", "curb", "tactile_paving", "stairs", "step"}

# Proximity thresholds in meters (used for alert urgency and bounding-box colors).
VERY_CLOSE_M = 1.5
NEAR_M = 3.0
MEDIUM_M = 6.0


def classify_proximity(distance_m: Optional[float]) -> str:
    """Categorize an approximate distance into an urgency band."""
    if distance_m is None:
        return "unknown"
    if distance_m <= VERY_CLOSE_M:
        return "very_close"
    if distance_m <= NEAR_M:
        return "near"
    if distance_m <= MEDIUM_M:
        return "medium"
    return "far"


def classify_zone(x_center: float, image_width: int) -> str:
    """Categorize horizontal position as 'left', 'centre', or 'right' (image thirds)."""
    if image_width <= 0:
        return "centre"
    ratio = x_center / float(image_width)
    if ratio < 1.0 / 3.0:
        return "left"
    if ratio > 2.0 / 3.0:
        return "right"
    return "centre"


def calibrate_focal_length(
    known_height_m: float, known_distance_m: float, bbox_height_px: float
) -> float:
    """Compute focal length (px) from a single reference object measurement."""
    if known_height_m <= 0 or known_distance_m <= 0 or bbox_height_px <= 0:
        raise ValueError("known_height_m, known_distance_m, and bbox_height_px must be > 0")
    return (bbox_height_px * known_distance_m) / known_height_m


def _ground_plane_distance(
    y2: float,
    image_height: int,
    camera_height_m: float = DEFAULT_CAMERA_HEIGHT_M,
    vfov_deg: float = DEFAULT_VFOV_DEG,
    pitch_deg: float = DEFAULT_PITCH_DEG,
) -> float:
    """Estimate horizontal ground distance from the bottom edge of a bounding box."""
    if image_height <= 0:
        return MAX_DISTANCE_M
    norm_y = max(0.0, min(1.0, y2 / float(image_height)))
    # Angle below camera optical axis for pixel row y2.
    ray_offset_deg = (norm_y - 0.5) * vfov_deg
    depression_deg = pitch_deg + ray_offset_deg
    if depression_deg <= 1.5:
        return MAX_DISTANCE_M
    dist = camera_height_m / math.tan(math.radians(depression_deg))
    return max(MIN_DISTANCE_M, min(MAX_DISTANCE_M, dist))


def estimate_distance(
    label: str,
    bbox: Tuple[float, float, float, float],
    image_height: int,
    focal_px: Optional[float] = None,
    camera_height_m: float = DEFAULT_CAMERA_HEIGHT_M,
) -> Tuple[float, str]:
    """Return (approx_distance_m, method) for a detection bounding box (x1, y1, x2, y2).

    `method` is 'pinhole' when derived from known object height or 'ground_plane' fallback.
    """
    _x1, y1, _x2, y2 = bbox
    box_h = max(1.0, float(y2 - y1))
    key = (label or "").strip().lower()

    if key in GROUND_PLANE_CLASSES:
        dist = _ground_plane_distance(y2, image_height, camera_height_m=camera_height_m)
        return round(dist, 2), "ground_plane"

    known_h = KNOWN_HEIGHTS_M.get(key)
    if known_h is not None and image_height > 0:
        eff_focal = focal_px if focal_px is not None else (
            DEFAULT_FOCAL_PX * (image_height / REFERENCE_HEIGHT_PX)
        )
        dist = (known_h * eff_focal) / box_h
        # Blend slightly if box bottom is cropped/extreme to avoid absurd values
        dist = max(MIN_DISTANCE_M, min(MAX_DISTANCE_M, dist))
        return round(dist, 2), "pinhole"

    dist = _ground_plane_distance(y2, image_height, camera_height_m=camera_height_m)
    return round(dist, 2), "ground_plane"
