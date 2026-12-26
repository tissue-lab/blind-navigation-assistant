"""CLI performance evaluation runner across lighting conditions and optional ground-truth labels.

Usage:
    python scripts/evaluate.py
    python scripts/evaluate.py --images path/to/test_images --out eval_report.json
    python scripts/evaluate.py --images dataset/images/val --labels dataset/labels/val --yaml training/data.yaml
"""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image

from services.evaluator import (
    evaluate_lighting_suite,
    match_predictions_to_gt,
    parse_yolo_label_file,
)
from services.obstacle_detector import ObstacleDetector
from training.prepare_dataset import load_class_names

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def evaluate_ground_truth(detector: ObstacleDetector, images_dir: str, labels_dir: str, yaml_path: str, conf: float):
    names = load_class_names(yaml_path)
    total_tp = total_fp = total_fn = 0
    all_ious = []
    img_root, lbl_root = Path(images_dir), Path(labels_dir)
    count = 0
    for img_path in sorted(img_root.iterdir()):
        if img_path.suffix.lower() not in IMAGE_EXTS:
            continue
        lbl_path = lbl_root / f"{img_path.stem}.txt"
        if not lbl_path.exists():
            continue
        img = Image.open(img_path).convert("RGB")
        res = detector.detect_image(img, conf_threshold=conf, include_heuristics=False)
        gts = parse_yolo_label_file(str(lbl_path), names, img.width, img.height)
        tp, fp, fn, ious = match_predictions_to_gt(res["detections"], gts, iou_threshold=0.5)
        total_tp += tp
        total_fp += fp
        total_fn += fn
        all_ious.extend(ious)
        count += 1
    precision = total_tp / float(total_tp + total_fp) if (total_tp + total_fp) else 0.0
    recall = total_tp / float(total_tp + total_fn) if (total_tp + total_fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    mean_iou = sum(all_ious) / len(all_ious) if all_ious else 0.0
    return {
        "images_evaluated": count,
        "tp": total_tp,
        "fp": total_fp,
        "fn": total_fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "mean_iou": round(mean_iou, 4),
    }


def main():
    ap = argparse.ArgumentParser(description="Evaluate ARIADNE detection robustness, latency, and accuracy.")
    ap.add_argument("--images", help="Folder of test images (uses synthetic sidewalk scene if omitted).")
    ap.add_argument("--labels", help="Optional YOLO-format ground-truth labels folder.")
    ap.add_argument("--yaml", default="training/data.yaml", help="Class map YAML for ground-truth evaluation.")
    ap.add_argument("--weights", default="yolo26n.pt", help="Primary YOLO weights.")
    ap.add_argument("--conf", type=float, default=0.35, help="Confidence threshold.")
    ap.add_argument("--out", default="eval_report.json", help="Output JSON report path.")
    args = ap.parse_args()

    detector = ObstacleDetector(object_weights=args.weights, conf_threshold=args.conf, allow_download=False)
    imgs = []
    if args.images and os.path.isdir(args.images):
        for p in sorted(Path(args.images).iterdir()):
            if p.suffix.lower() in IMAGE_EXTS:
                imgs.append(Image.open(p).convert("RGB"))

    report = evaluate_lighting_suite(detector, images=imgs or None, conf_threshold=args.conf)
    if args.images and args.labels and os.path.isdir(args.labels):
        report["ground_truth"] = evaluate_ground_truth(detector, args.images, args.labels, args.yaml, args.conf)

    Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"\nReport saved to {args.out}")


if __name__ == "__main__":
    main()
