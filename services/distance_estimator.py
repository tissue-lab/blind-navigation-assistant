"""Approximate monocular distance estimation for detected obstacles and hazards.

Uses a crop-aware pinhole-camera estimator:
- Computes focal length from horizontal field of view (`hfov_deg`) and `image_width`:
      focal_px = (image_width / 2) / tan(hfov_deg / 2)
  This stays consistent across 4:3, 16:9, and portrait phone cameras.
- Uncropped standing/full objects use typical real-world height:
      distance_h = (known_height_m * focal_px) / bbox_height_px
- Vertically cropped objects (touching top/bottom edge) or seated/upper-body `person`
  boxes (squat aspect ratio h/w < 1.9) fall back to typical real-world width (e.g.
  adult shoulder width ~0.46 m) so close/seated subjects are NOT massively over-estimated.
- Flat ground-plane hazards (potholes, curbs, tactile paving, stairs) use camera
  mounting height, pitch, and vertical FOV derived from `hfov_deg` and aspect ratio.

Note: Monocular distance estimates are APPROXIMATE and depend on camera FOV,
mounting height, tilt, and actual object size. Adjust `camera_hfov` in Settings
if your webcam/phone lens is narrower (~55°) or wider (~80°).
"""
import math
from typing import Dict, Optional, Tuple

DEFAULT_HFOV_DEG = 70.0           # typical modern laptop webcam / phone rear camera
REFERENCE_WIDTH_PX = 640.0
REFERENCE_HEIGHT_PX = 480.0
# Focal length at 640px width for 70° HFOV (~457 px)
DEFAULT_FOCAL_PX = (REFERENCE_WIDTH_PX / 2.0) / math.tan(math.radians(DEFAULT_HFOV_DEG / 2.0))

DEFAULT_CAMERA_HEIGHT_M = 1.25    # typical chest / handheld walking camera height
DEFAULT_PITCH_DEG = 14.0          # slight downward tilt

MIN_DISTANCE_M = 0.3
MAX_DISTANCE_M = 30.0

# Typical real-world object heights in meters (COCO + custom navigation classes).
KNOWN_HEIGHTS_M: Dict[str, float] = {
    "person": 1.68,
    "chair": 0.85,
    "couch": 0.85,
    "sofa": 0.85,
    "bed": 0.60,
    "dining table": 0.75,
    "table": 0.75,
    "desk": 0.75,
    "bench": 0.48,
    "potted plant": 0.60,
    "backpack": 0.43,
    "handbag": 0.30,
    "bag": 0.40,
    "suitcase": 0.60,
    "umbrella": 0.90,
    "bottle": 0.23,
    "cup": 0.10,
    "laptop": 0.23,
    "tv": 0.50,
    "monitor": 0.40,
    "cell phone": 0.15,
    "bicycle": 1.05,
    "motorcycle": 1.15,
    "car": 1.50,
    "truck": 3.00,
    "bus": 3.10,
    "train": 3.60,
    "dog": 0.48,
    "cat": 0.26,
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

# Typical real-world widths in meters (used when height is cropped or person is seated/upper-body).
KNOWN_WIDTHS_M: Dict[str, float] = {
    "person": 0.46,       # average adult shoulder width
    "chair": 0.48,
    "couch": 1.80,
    "sofa": 1.80,
    "dining table": 1.20,
    "table": 1.10,
    "desk": 1.10,
    "bench": 1.40,
    "backpack": 0.30,
    "handbag": 0.28,
    "bag": 0.32,
    "suitcase": 0.44,
    "bottle": 0.07,
    "cup": 0.08,
    "laptop": 0.33,
    "tv": 0.88,
    "monitor": 0.58,
    "cell phone": 0.072,
    "bicycle": 0.60,
    "motorcycle": 0.80,
    "car": 1.80,
    "truck": 2.45,
    "bus": 2.50,
    "dog": 0.25,
    "cat": 0.16,
    "door": 0.88,
    "trash_bin": 0.42,
    "bollard": 0.16,
}

# Side-profile vehicles can be much wider than their front width; require non-wide aspect for width fallback.
VEHICLE_CLASSES = {"car", "bus", "truck", "bicycle", "motorcycle", "train"}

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


def focal_from_hfov(image_width: float, hfov_deg: float = DEFAULT_HFOV_DEG) -> float:
    """Compute horizontal/square-pixel focal length in px from frame width and HFOV."""
    fov = max(30.0, min(120.0, float(hfov_deg)))
    return (float(image_width) / 2.0) / math.tan(math.radians(fov / 2.0))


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
    vfov_deg: Optional[float] = None,
    pitch_deg: float = DEFAULT_PITCH_DEG,
    image_width: Optional[int] = None,
    hfov_deg: float = DEFAULT_HFOV_DEG,
) -> float:
    """Estimate horizontal ground distance from the bottom edge of a bounding box."""
    if image_height <= 0:
        return MAX_DISTANCE_M
    if vfov_deg is None:
        eff_w = float(image_width) if image_width and image_width > 0 else (image_height * (4.0 / 3.0))
        f_px = focal_from_hfov(eff_w, hfov_deg)
        vfov_deg = 2.0 * math.degrees(math.atan((image_height / 2.0) / max(f_px, 1e-6)))
    norm_y = max(0.0, min(1.0, y2 / float(image_height)))
    # Angle below camera optical axis for pixel row y2.
    ray_offset_deg = (norm_y - 0.5) * vfov_deg
    depression_deg = pitch_deg + ray_offset_deg
    if depression_deg <= 1.5:
        return MAX_DISTANCE_M
    dist = camera_height_m / math.tan(math.radians(depression_deg))
    return max(MIN_DISTANCE_M, min(MAX_DISTANCE_M, dist))


def _clamp(d: float) -> float:
    return round(max(MIN_DISTANCE_M, min(MAX_DISTANCE_M, d)), 2)


def estimate_distance(
    label: str,
    bbox: Tuple[float, float, float, float],
    image_height: int,
    focal_px: Optional[float] = None,
    camera_height_m: float = DEFAULT_CAMERA_HEIGHT_M,
    image_width: Optional[int] = None,
    hfov_deg: float = DEFAULT_HFOV_DEG,
) -> Tuple[float, str]:
    """Return (approx_distance_m, method) for a detection bounding box (x1, y1, x2, y2).

    Methods:
      - 'pinhole'       : uncropped object height
      - 'pinhole_width' : width fallback for cropped/seated/upper-body detections
      - 'ground_plane'  : flat surface hazards or unknown classes
    """
    x1, y1, x2, y2 = [float(v) for v in bbox]
    box_w = max(1.0, x2 - x1)
    box_h = max(1.0, y2 - y1)
    key = (label or "").strip().lower()

    if key in GROUND_PLANE_CLASSES:
        dist = _ground_plane_distance(
            y2, image_height, camera_height_m=camera_height_m,
            image_width=image_width, hfov_deg=hfov_deg,
        )
        return _clamp(dist), "ground_plane"

    if image_height <= 0:
        return MAX_DISTANCE_M, "ground_plane"

    eff_w = float(image_width) if image_width and image_width > 0 else (image_height * (4.0 / 3.0))
    eff_focal = float(focal_px) if focal_px is not None else focal_from_hfov(eff_w, hfov_deg)

    known_h = KNOWN_HEIGHTS_M.get(key)
    known_w = KNOWN_WIDTHS_M.get(key)

    crop_top = y1 <= 0.03 * image_height
    crop_bot = y2 >= 0.96 * image_height
    crop_v = crop_top or crop_bot
    crop_left = x1 <= 0.03 * eff_w
    crop_right = x2 >= 0.97 * eff_w
    crop_h_both = crop_left and crop_right
    aspect = box_h / box_w

    # 1. Person: seated/upper-body boxes (h/w < 1.9) or vertically cropped boxes
    #    cannot be treated as 1.68 m full standing height; use shoulder width (~0.46 m).
    if key == "person" and known_w is not None:
        if crop_v or aspect < 1.9:
            dist_w = (known_w * eff_focal) / box_w
            if crop_h_both and crop_v:
                # Subject fills frame horizontally and vertically — very close to lens
                return _clamp(min(dist_w, 0.55)), "pinhole_width"
            if known_h is not None:
                dist_h = (known_h * eff_focal) / box_h
                return _clamp(min(dist_w, dist_h)), "pinhole_width"
            return _clamp(dist_w), "pinhole_width"

    # 2. Other known-height classes
    if known_h is not None:
        dist_h = (known_h * eff_focal) / box_h
        if crop_v and known_w is not None:
            # For vehicles, skip width fallback if box clearly looks side-on (very wide)
            allow_w = (key not in VEHICLE_CLASSES) or (aspect >= 0.70)
            if allow_w:
                dist_w = (known_w * eff_focal) / box_w
                if crop_h_both and crop_top and crop_bot:
                    return _clamp(min(dist_w, 0.65)), "pinhole_width"
                if dist_w < dist_h:
                    return _clamp(dist_w), "pinhole_width"
        elif crop_top and crop_bot and crop_h_both:
            # Completely fills frame even without known width
            return _clamp(min(dist_h, 0.75)), "pinhole"
        return _clamp(dist_h), "pinhole"

    # 3. Unknown class fallback: ground-plane anchor
    dist = _ground_plane_distance(
        y2, image_height, camera_height_m=camera_height_m,
        image_width=image_width, hfov_deg=hfov_deg,
    )
    return _clamp(dist), "ground_plane"
