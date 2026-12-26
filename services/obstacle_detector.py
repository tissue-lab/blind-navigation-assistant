"""Unified object, hazard, and frame-quality detection pipeline.

Features aligned with project requirements:
- Primary detector: Ultralytics YOLO26 (`yolo26n.pt` by default) or custom-trained `yolo/best.pt`.
- Optional secondary custom hazard model (`yolo/hazards_best.pt`) for potholes/curbs/tactile paving.
- Classical fallback detectors (`services.hazard_detector`) for yellow tactile paving and
  experimental curb/pothole cues when custom hazard weights are absent.
- Position estimation: horizontal thirds -> 'left', 'centre', 'right'.
- Distance estimation: approximate monocular pinhole / ground-plane meters (`distance_estimator`).
- Accuracy / false-positive reduction:
    * per-class confidence thresholds
    * minimum bbox area & sanity filtering
    * class-aware NMS across merged model outputs
    * per-stream temporal stabilization (multi-frame confirmation + jitter smoothing)
- Frame quality diagnostics: low light, very dark/occluded lens, bright glare, blur detection.
"""
import io
import os
import time
from collections import deque
from typing import Callable, Deque, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

from services.distance_estimator import classify_proximity, classify_zone, estimate_distance
from services.hazard_detector import HAZARD_CLASSES, detect_hazards_image

DEFAULT_CONF_THRESHOLD = 0.35
DEFAULT_IOU_NMS = 0.50

# Per-class overrides to curb noisy small-object false positives while keeping critical classes responsive.
CLASS_CONF_OVERRIDES: Dict[str, float] = {
    "person": 0.32,
    "car": 0.35,
    "bus": 0.35,
    "truck": 0.35,
    "motorcycle": 0.35,
    "bicycle": 0.35,
    "stairs": 0.32,
    "pothole": 0.30,
    "curb": 0.30,
    "tactile_paving": 0.35,
    "chair": 0.38,
    "bench": 0.38,
    "backpack": 0.42,
    "handbag": 0.45,
    "bottle": 0.48,
    "cup": 0.50,
    "cell phone": 0.50,
    "book": 0.55,
    "clock": 0.55,
}

# Relevance filter: prioritize navigation-relevant objects (all custom hazard classes pass through).
HIGH_PRIORITY_CLASSES = {
    "person", "bicycle", "car", "motorcycle", "bus", "truck", "train", "dog",
    "fire hydrant", "stop sign", "traffic light", "parking meter", "bench",
    "chair", "couch", "bed", "dining table", "table", "potted plant",
    "backpack", "handbag", "suitcase", "umbrella", "door", "stairs", "step",
    "pothole", "curb", "tactile_paving", "bollard", "pole", "trash_bin", "obstacle", "sign",
}

# Frame quality thresholds
DARK_LUMA_THRESH = 28.0
LOW_LIGHT_LUMA_THRESH = 60.0
GLARE_LUMA_THRESH = 215.0
BLUR_LAPLACIAN_THRESH = 40.0
OCCLUDED_STD_THRESH = 3.5


def assess_frame_quality(img: Image.Image) -> Dict:
    """Assess brightness, contrast, glare, occlusion, and sharpness of a camera frame."""
    small = img.convert("L").resize((160, 120))
    arr = np.asarray(small, dtype=np.float32)
    mean_luma = float(arr.mean())
    std_luma = float(arr.std())
    glare_frac = float((arr >= 245.0).mean())

    # Fast discrete Laplacian variance for blur estimation (no OpenCV required).
    lap = (
        arr[:-2, 1:-1] + arr[2:, 1:-1] + arr[1:-1, :-2] + arr[1:-1, 2:]
        - 4.0 * arr[1:-1, 1:-1]
    )
    blur_var = float(lap.var())

    issues: List[str] = []
    status = "good"
    warning: Optional[str] = None

    if std_luma < OCCLUDED_STD_THRESH:
        status = "occluded"
        issues.append("occluded")
        warning = "Camera view looks blocked or uniform. Check the lens."
    elif mean_luma < DARK_LUMA_THRESH:
        status = "very_dark"
        issues.append("very_dark")
        warning = "Lighting is very dark. Detection reliability is reduced."
    elif mean_luma < LOW_LIGHT_LUMA_THRESH:
        status = "low_light"
        issues.append("low_light")
        warning = "Low light detected. Move carefully; accuracy may drop."
    elif mean_luma > GLARE_LUMA_THRESH or glare_frac > 0.35:
        status = "glare"
        issues.append("glare")
        warning = "Strong glare detected. Detection reliability may be reduced."

    if blur_var < BLUR_LAPLACIAN_THRESH and status != "occluded":
        issues.append("blurry")
        if status == "good":
            status = "blurry"
            warning = "Image looks blurry. Hold the camera steady."

    return {
        "status": status,
        "issues": issues,
        "warning": warning,
        "brightness": round(mean_luma, 1),
        "contrast": round(std_luma, 1),
        "sharpness": round(blur_var, 1),
        "glare_ratio": round(glare_frac, 3),
    }


def bbox_iou(a: Sequence[float], b: Sequence[float]) -> float:
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[2], b[2])
    y2 = min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def suppress_duplicates(detections: List[Dict], iou_threshold: float = DEFAULT_IOU_NMS) -> List[Dict]:
    """Class-aware NMS across merged detectors (prefers YOLO over heuristic on ties)."""
    ordered = sorted(
        detections,
        key=lambda d: (0 if d.get("source") == "yolo" else 1, -float(d.get("conf", 0.0))),
    )
    kept: List[Dict] = []
    for cand in ordered:
        duplicate = False
        for existing in kept:
            if existing.get("label") == cand.get("label"):
                if bbox_iou(existing["bbox"], cand["bbox"]) >= iou_threshold:
                    duplicate = True
                    break
        if not duplicate:
            kept.append(cand)
    return kept


def enrich_detection(
    raw: Dict,
    width: int,
    height: int,
    focal_px: Optional[float] = None,
) -> Dict:
    """Attach zone ('left'/'centre'/'right'), approx distance_m, proximity, and category."""
    x1, y1, x2, y2 = [float(v) for v in raw["bbox"][:4]]
    cx = (x1 + x2) / 2.0
    label = str(raw.get("label", "object")).strip().lower()
    zone = classify_zone(cx, width)
    dist_m, method = estimate_distance(label, (x1, y1, x2, y2), height, focal_px=focal_px)
    proximity = classify_proximity(dist_m)
    category = raw.get("category")
    if not category:
        if label == "tactile_paving":
            category = "paving"
        elif label in HAZARD_CLASSES:
            category = "hazard"
        else:
            category = "object"
    return {
        "label": label,
        "conf": round(float(raw.get("conf", 0.0)), 3),
        "bbox": [round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1)],
        "zone": zone,
        "distance_m": dist_m,
        "distance_method": method,
        "proximity": proximity,
        "source": raw.get("source", "yolo"),
        "category": category,
    }


def filter_detections(
    detections: List[Dict],
    width: int,
    height: int,
    conf_threshold: float = DEFAULT_CONF_THRESHOLD,
    min_area_ratio: float = 0.0015,
    only_navigation_relevant: bool = False,
) -> List[Dict]:
    """Filter low-confidence, tiny-speck, or irrelevant detections."""
    img_area = float(max(1, width * height))
    out: List[Dict] = []
    for d in detections:
        label = str(d.get("label", "")).strip().lower()
        conf = float(d.get("conf", 0.0))
        min_conf = max(conf_threshold, CLASS_CONF_OVERRIDES.get(label, conf_threshold)) if conf_threshold <= 0.35 else max(conf_threshold, 0.0)
        # If user raised threshold above override, honor user threshold.
        if d.get("source") == "heuristic":
            # Heuristic detectors already enforce conservative confidence caps (0.30-0.65).
            min_conf = min(min_conf, max(0.28, conf_threshold))
        if conf < min_conf:
            continue
        x1, y1, x2, y2 = d["bbox"][:4]
        bw, bh = max(0.0, x2 - x1), max(0.0, y2 - y1)
        if (bw * bh) / img_area < min_area_ratio:
            continue
        if only_navigation_relevant and label not in HIGH_PRIORITY_CLASSES:
            continue
        out.append(d)
    return out


class DetectionStabilizer:
    """Temporal multi-frame confirmation to suppress one-frame flicker/false positives.

    High-confidence very-close safety hazards bypass confirmation so urgent warnings
    are never delayed.
    """

    def __init__(self, window: int = 4, min_hits: int = 2):
        self.window = window
        self.min_hits = min_hits
        self._history: Dict[str, Deque[List[Dict]]] = {}

    def reset(self, stream_id: str) -> None:
        self._history.pop(stream_id, None)

    def update(self, stream_id: str, detections: List[Dict]) -> List[Dict]:
        hist = self._history.setdefault(stream_id, deque(maxlen=self.window))
        hist.append(detections)
        confirmed: List[Dict] = []
        for det in detections:
            key = (det["label"], det["zone"])
            # Immediate pass-through for very close high-confidence obstacles/hazards
            if det.get("proximity") == "very_close" and det.get("conf", 0.0) >= 0.50 and det.get("source") == "yolo":
                det_copy = dict(det)
                det_copy["confirmed"] = True
                confirmed.append(det_copy)
                continue
            hits = sum(
                1 for frame in hist
                if any((prev["label"], prev["zone"]) == key for prev in frame)
            )
            if hits >= self.min_hits:
                det_copy = dict(det)
                det_copy["confirmed"] = True
                det_copy["hits"] = hits
                confirmed.append(det_copy)
        return confirmed


def _try_load_ultralytics(weights: str):
    """Attempt to load an Ultralytics YOLO model. Returns (model, resolved_name) or (None, None)."""
    try:
        from ultralytics import YOLO  # type: ignore
    except Exception:
        return None, None
    try:
        model = YOLO(weights)
        return model, os.path.basename(weights)
    except Exception:
        return None, None


class ObstacleDetector:
    """Unified multi-backend obstacle + specialized hazard detector."""

    def __init__(
        self,
        object_weights: str = "yolo26n.pt",
        hazard_weights: str = "yolo/hazards_best.pt",
        tactile_weights: str = "yolo/best.pt",
        conf_threshold: float = DEFAULT_CONF_THRESHOLD,
        enable_heuristics: bool = True,
        allow_download: bool = True,
        custom_object_fn: Optional[Callable] = None,
    ):
        self.conf_threshold = conf_threshold
        self.enable_heuristics = enable_heuristics
        self.stabilizer = DetectionStabilizer()
        self.object_model = None
        self.object_model_name = "none"
        self.hazard_model = None
        self.hazard_model_name = "none"
        self._custom_object_fn = custom_object_fn

        if custom_object_fn is not None:
            self.object_model_name = "custom"
            return

        # 1. Prefer user's custom-trained unified model if it exists on disk
        if tactile_weights and os.path.exists(tactile_weights):
            model, name = _try_load_ultralytics(tactile_weights)
            if model is not None:
                self.object_model = model
                self.object_model_name = f"custom:{name}"

        # 2. Otherwise load pretrained YOLO26 (or configured weights)
        if self.object_model is None and object_weights:
            if os.path.exists(object_weights) or allow_download:
                model, name = _try_load_ultralytics(object_weights)
                if model is not None:
                    self.object_model = model
                    self.object_model_name = name

        # 3. Optional dedicated hazard weights (potholes / curbs / stairs / tactile paving)
        if hazard_weights and os.path.exists(hazard_weights):
            model, name = _try_load_ultralytics(hazard_weights)
            if model is not None:
                self.hazard_model = model
                self.hazard_model_name = f"custom:{name}"

    @property
    def has_yolo(self) -> bool:
        return self.object_model is not None or self._custom_object_fn is not None

    def status(self) -> Dict:
        classes = []
        if self.object_model is not None and hasattr(self.object_model, "names"):
            classes = list(self.object_model.names.values())
        hazard_classes = []
        if self.hazard_model is not None and hasattr(self.hazard_model, "names"):
            hazard_classes = list(self.hazard_model.names.values())
        return {
            "object_detector": self.object_model_name,
            "hazard_detector": self.hazard_model_name if self.hazard_model else ("heuristic" if self.enable_heuristics else "none"),
            "has_yolo": self.has_yolo,
            "heuristics_enabled": self.enable_heuristics,
            "conf_threshold": self.conf_threshold,
            "object_class_count": len(classes),
            "hazard_classes": hazard_classes or (["tactile_paving", "curb", "pothole"] if self.enable_heuristics else []),
        }

    def _run_yolo(self, model, img: Image.Image, conf: float) -> List[Dict]:
        res = model.predict(img, conf=min(conf, 0.25), verbose=False)[0]
        names = getattr(model, "names", {})
        out: List[Dict] = []
        for box in res.boxes:
            cls_id = int(box.cls[0])
            label = str(names.get(cls_id, cls_id)).strip().lower()
            coords = [float(v) for v in box.xyxy[0].tolist()]
            score = float(box.conf[0])
            out.append({
                "label": label,
                "conf": score,
                "bbox": coords,
                "source": "yolo",
                "category": "paving" if label == "tactile_paving" else ("hazard" if label in HAZARD_CLASSES else "object"),
            })
        return out

    def detect_image(
        self,
        img: Image.Image,
        conf_threshold: Optional[float] = None,
        include_heuristics: Optional[bool] = None,
        stream_id: Optional[str] = None,
        stabilize: bool = False,
        only_navigation_relevant: bool = False,
        focal_px: Optional[float] = None,
    ) -> Dict:
        """Analyze a PIL image and return detections, quality, paving boxes, and timing."""
        t0 = time.perf_counter()
        rgb = img.convert("RGB")
        w, h = rgb.size
        conf = self.conf_threshold if conf_threshold is None else float(conf_threshold)
        use_heur = self.enable_heuristics if include_heuristics is None else bool(include_heuristics)

        quality = assess_frame_quality(rgb)
        raw: List[Dict] = []

        if self._custom_object_fn is not None:
            raw.extend(self._custom_object_fn(rgb))
        else:
            if self.object_model is not None:
                raw.extend(self._run_yolo(self.object_model, rgb, conf))
            if self.hazard_model is not None:
                raw.extend(self._run_yolo(self.hazard_model, rgb, conf))

        if use_heur:
            # Skip heuristic surface cues when YOLO already found tactile_paving/pothole/curb
            found_labels = {d.get("label") for d in raw if d.get("source") == "yolo"}
            heur_dets, _, _ = detect_hazards_image(
                rgb,
                include_tactile="tactile_paving" not in found_labels,
                include_curb="curb" not in found_labels,
                include_pothole="pothole" not in found_labels,
            )
            raw.extend(heur_dets)

        filtered = filter_detections(
            raw, w, h, conf_threshold=conf, only_navigation_relevant=only_navigation_relevant
        )
        deduped = suppress_duplicates(filtered)
        enriched = [enrich_detection(d, w, h, focal_px=focal_px) for d in deduped]
        enriched.sort(key=lambda d: (d["distance_m"], -d["conf"]))

        # Extract tactile paving boxes in VisionObserver format [x1, y1, x2, y2, conf]
        paving_boxes = [
            [*d["bbox"], d["conf"]] for d in enriched if d["label"] == "tactile_paving"
        ]
        # Keep non-paving detections for obstacle warnings (tactile paving handled separately too)
        if stabilize and stream_id:
            output_dets = self.stabilizer.update(stream_id, enriched)
        else:
            output_dets = enriched

        latency_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "width": w,
            "height": h,
            "detections": output_dets,
            "raw_count": len(enriched),
            "paving_boxes": paving_boxes,
            "quality": quality,
            "latency_ms": latency_ms,
            "detector": self.object_model_name,
            "hazard_detector": self.hazard_model_name if self.hazard_model else ("heuristic" if use_heur else "none"),
        }

    def detect_bytes(self, image_bytes: bytes, **kwargs) -> Dict:
        img = Image.open(io.BytesIO(image_bytes))
        img.load()
        return self.detect_image(img, **kwargs)
