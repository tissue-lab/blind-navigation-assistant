"""Performance evaluation across lighting conditions, latency/FPS, and optional ground-truth IoU metrics.

Covers the PPT 'Performance Evaluation' and 'Safety & Usability Testing' requirements:
- Synthetic condition perturbations: normal, low_light, very_dark, bright_glare, motion_blur, low_contrast
- Latency distribution (mean, p50, p95, estimated FPS)
- Detection consistency & confidence stats vs. normal baseline
- Frame-quality warning trigger verification
- Ground-truth Precision / Recall / F1 / mean IoU when YOLO-format labels are provided
- Structured Safety & Usability Testing checklist
"""
import io
import math
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from services.obstacle_detector import ObstacleDetector, bbox_iou

LIGHTING_CONDITIONS = (
    "normal",
    "low_light",
    "very_dark",
    "bright_glare",
    "motion_blur",
    "low_contrast",
)

SAFETY_USABILITY_CHECKLIST = [
    {"id": "S1", "category": "Safety", "item": "Safety disclaimer is clearly visible before and during navigation."},
    {"id": "S2", "category": "Safety", "item": "Very close obstacles in the centre lane trigger P0 safety warnings."},
    {"id": "S3", "category": "Safety", "item": "Weak GPS (>50 m accuracy) is ignored and announced once instead of misguiding."},
    {"id": "S4", "category": "Safety", "item": "Occluded / very dark / glare frames produce quality warnings rather than silent failure."},
    {"id": "S5", "category": "Safety", "item": "Stale (>1.5 s) and out-of-order camera frames are rejected."},
    {"id": "U1", "category": "Usability", "item": "Voice speed, volume, and verbosity mode (concise/standard/detailed) adjust live."},
    {"id": "U2", "category": "Usability", "item": "Priority speech scheduler interrupts low-priority chatter for urgent hazards."},
    {"id": "U3", "category": "Usability", "item": "Keyboard navigation, high-contrast mode, and ARIA live regions work with screen readers."},
    {"id": "U4", "category": "Usability", "item": "Voice commands ('What's ahead?', 'Where am I?', 'Speak slower') return accurate spoken responses."},
    {"id": "U5", "category": "Usability", "item": "Family accounts can view shared location and send P3 priority messages."},
]


def apply_condition(img: Image.Image, condition: str) -> Image.Image:
    """Create a deterministic lighting/degradation variant of `img`."""
    rgb = img.convert("RGB")
    if condition == "normal":
        return rgb
    if condition == "low_light":
        return ImageEnhance.Brightness(rgb).enhance(0.38)
    if condition == "very_dark":
        return ImageEnhance.Brightness(rgb).enhance(0.14)
    if condition == "bright_glare":
        bright = ImageEnhance.Brightness(rgb).enhance(1.9)
        return ImageEnhance.Contrast(bright).enhance(0.85)
    if condition == "motion_blur":
        return rgb.filter(ImageFilter.GaussianBlur(radius=3.5))
    if condition == "low_contrast":
        return ImageEnhance.Contrast(rgb).enhance(0.35)
    raise ValueError(f"Unknown condition: {condition}")


def make_synthetic_scene(width: int = 640, height: int = 480) -> Image.Image:
    """Generate a synthetic sidewalk scene with yellow tactile paving, a curb line, and a dark pothole."""
    img = Image.new("RGB", (width, height), (185, 200, 215))  # sky / upper backdrop
    draw = ImageDraw.Draw(img)
    horizon = int(height * 0.45)
    draw.rectangle([0, horizon, width, height], fill=(128, 130, 134))  # pavement
    # Crisp horizontal curb band
    curb_y = int(height * 0.62)
    draw.rectangle([0, curb_y, width, curb_y + 10], fill=(205, 205, 200))
    draw.rectangle([0, curb_y + 10, width, curb_y + 18], fill=(60, 62, 65))
    # Centered yellow tactile paving strip
    px1, px2 = int(width * 0.44), int(width * 0.56)
    draw.rectangle([px1, int(height * 0.48), px2, height - 1], fill=(240, 200, 25))
    # Simulated pothole on the left lane
    draw.ellipse([int(width * 0.16), int(height * 0.72), int(width * 0.30), int(height * 0.84)], fill=(22, 24, 28))
    return img


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = (len(s) - 1) * (pct / 100.0)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return float(s[lo])
    return float(s[lo] + (s[hi] - s[lo]) * (idx - lo))


def match_predictions_to_gt(
    preds: List[Dict],
    gts: List[Dict],
    iou_threshold: float = 0.5,
) -> Tuple[int, int, int, List[float]]:
    """Greedy class-aware matching for Precision/Recall/F1/mean-IoU."""
    matched_gt = set()
    ious: List[float] = []
    tp = 0
    fp = 0
    for pred in sorted(preds, key=lambda d: -float(d.get("conf", 0.0))):
        best_iou, best_idx = 0.0, -1
        for idx, gt in enumerate(gts):
            if idx in matched_gt or gt["label"] != pred["label"]:
                continue
            iou = bbox_iou(pred["bbox"], gt["bbox"])
            if iou > best_iou:
                best_iou, best_idx = iou, idx
        if best_idx >= 0 and best_iou >= iou_threshold:
            matched_gt.add(best_idx)
            tp += 1
            ious.append(best_iou)
        else:
            fp += 1
    fn = len(gts) - len(matched_gt)
    return tp, fp, fn, ious


def parse_yolo_label_file(label_path: str, class_names: Dict[int, str], width: int, height: int) -> List[Dict]:
    """Read a YOLO-format .txt label file into pixel-coordinate dicts."""
    gts: List[Dict] = []
    with open(label_path, "r", encoding="utf-8") as f:
        for line in f:
            parts = line.strip().split()
            if len(parts) < 5:
                continue
            cls_id = int(float(parts[0]))
            cx, cy, bw, bh = [float(v) for v in parts[1:5]]
            x1 = (cx - bw / 2.0) * width
            y1 = (cy - bh / 2.0) * height
            x2 = (cx + bw / 2.0) * width
            y2 = (cy + bh / 2.0) * height
            gts.append({"label": class_names.get(cls_id, str(cls_id)).lower(), "bbox": [x1, y1, x2, y2]})
    return gts


def evaluate_lighting_suite(
    detector: ObstacleDetector,
    images: Optional[Sequence[Image.Image]] = None,
    conf_threshold: Optional[float] = None,
    conditions: Sequence[str] = LIGHTING_CONDITIONS,
) -> Dict:
    """Benchmark detector latency, detection retention, confidence, and quality warnings across conditions."""
    test_images = list(images) if images else [make_synthetic_scene()]
    per_condition: Dict[str, Dict] = {}
    all_latencies: List[float] = []
    baseline_labels_per_img: List[List[str]] = []

    for cond in conditions:
        latencies: List[float] = []
        det_counts: List[int] = []
        confs: List[float] = []
        quality_statuses: List[str] = []
        warnings_triggered = 0
        sample_labels: List[str] = []
        retention_scores: List[float] = []

        for idx, base_img in enumerate(test_images):
            variant = apply_condition(base_img, cond)
            res = detector.detect_image(variant, conf_threshold=conf_threshold)
            latencies.append(float(res["latency_ms"]))
            all_latencies.append(float(res["latency_ms"]))
            dets = res["detections"]
            det_counts.append(len(dets))
            confs.extend(float(d["conf"]) for d in dets)
            quality_statuses.append(res["quality"]["status"])
            if res["quality"].get("warning"):
                warnings_triggered += 1
            cur_labels = [d["label"] for d in dets]
            if idx == 0:
                sample_labels = cur_labels
            if cond == "normal":
                baseline_labels_per_img.append(cur_labels)
            elif idx < len(baseline_labels_per_img) and baseline_labels_per_img[idx]:
                base_set = set(baseline_labels_per_img[idx])
                cur_set = set(cur_labels)
                retention_scores.append(len(base_set & cur_set) / float(len(base_set)))

        mean_lat = round(sum(latencies) / len(latencies), 1) if latencies else 0.0
        per_condition[cond] = {
            "images": len(test_images),
            "avg_detections": round(sum(det_counts) / len(det_counts), 2) if det_counts else 0.0,
            "avg_confidence": round(sum(confs) / len(confs), 3) if confs else 0.0,
            "avg_latency_ms": mean_lat,
            "p95_latency_ms": round(_percentile(latencies, 95), 1),
            "estimated_fps": round(1000.0 / mean_lat, 1) if mean_lat > 0 else 0.0,
            "quality_statuses": quality_statuses,
            "quality_warning_rate": round(warnings_triggered / len(test_images), 3) if test_images else 0.0,
            "retention_vs_normal": round(sum(retention_scores) / len(retention_scores), 3) if retention_scores else (1.0 if cond == "normal" else None),
            "sample_labels": sample_labels,
        }

    overall_mean = round(sum(all_latencies) / len(all_latencies), 1) if all_latencies else 0.0
    return {
        "detector": detector.object_model_name,
        "hazard_detector": detector.status()["hazard_detector"],
        "image_count": len(test_images),
        "conditions": per_condition,
        "overall": {
            "mean_latency_ms": overall_mean,
            "p50_latency_ms": round(_percentile(all_latencies, 50), 1),
            "p95_latency_ms": round(_percentile(all_latencies, 95), 1),
            "estimated_fps": round(1000.0 / overall_mean, 1) if overall_mean > 0 else 0.0,
        },
    }


def evaluate_bytes(image_bytes: bytes, detector: ObstacleDetector, conf_threshold: Optional[float] = None) -> Dict:
    img = Image.open(io.BytesIO(image_bytes))
    img.load()
    return evaluate_lighting_suite(detector, images=[img], conf_threshold=conf_threshold)
