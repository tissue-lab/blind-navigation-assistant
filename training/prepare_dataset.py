"""Validate and split a custom YOLO-format dataset for ARIADNE fine-tuning.

Usage:
    python training/prepare_dataset.py --images raw_images --labels raw_labels --out training/dataset
    python training/prepare_dataset.py --validate training/dataset --yaml training/data.yaml
"""
import argparse
import json
import os
import random
import shutil
from collections import Counter
from pathlib import Path
from typing import Dict, List, Tuple

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def load_class_names(yaml_path: str) -> Dict[int, str]:
    names: Dict[int, str] = {}
    in_names = False
    with open(yaml_path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.split("#", 1)[0].rstrip()
            if not line.strip():
                continue
            if line.strip() == "names:":
                in_names = True
                continue
            if in_names:
                if not raw.startswith((" ", "\t")):
                    in_names = False
                    continue
                if ":" in line:
                    k, v = line.strip().split(":", 1)
                    names[int(k.strip())] = v.strip().strip("'\"")
    return names


def validate_label_file(path: Path, max_class_id: int) -> Tuple[List[int], List[str]]:
    classes: List[int] = []
    errors: List[str] = []
    with open(path, "r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            stripped = line.strip()
            if not stripped:
                continue
            parts = stripped.split()
            if len(parts) != 5:
                errors.append(f"{path.name}:{lineno}: expected 5 values, got {len(parts)}")
                continue
            try:
                cls_id = int(parts[0])
                cx, cy, bw, bh = [float(x) for x in parts[1:]]
            except ValueError:
                errors.append(f"{path.name}:{lineno}: non-numeric value")
                continue
            if not (0 <= cls_id <= max_class_id):
                errors.append(f"{path.name}:{lineno}: class id {cls_id} out of range 0..{max_class_id}")
            if not (0.0 <= cx <= 1.0 and 0.0 <= cy <= 1.0 and 0.0 < bw <= 1.0 and 0.0 < bh <= 1.0):
                errors.append(f"{path.name}:{lineno}: bbox out of normalized (0,1] range")
            classes.append(cls_id)
    return classes, errors


def validate_dataset(dataset_dir: str, yaml_path: str) -> Dict:
    root = Path(dataset_dir)
    names = load_class_names(yaml_path)
    max_cid = max(names.keys()) if names else 0
    class_counts: Counter = Counter()
    errors: List[str] = []
    split_stats: Dict[str, Dict] = {}

    for split in ("train", "val", "test"):
        img_dir = root / "images" / split
        lbl_dir = root / "labels" / split
        if not img_dir.exists():
            continue
        imgs = [p for p in img_dir.iterdir() if p.suffix.lower() in IMAGE_EXTS]
        missing_labels = 0
        for img in imgs:
            lbl = lbl_dir / f"{img.stem}.txt"
            if not lbl.exists():
                missing_labels += 1
                continue
            cids, errs = validate_label_file(lbl, max_cid)
            class_counts.update(cids)
            errors.extend(errs)
        split_stats[split] = {"images": len(imgs), "missing_labels": missing_labels}

    return {
        "dataset": str(root),
        "splits": split_stats,
        "class_distribution": {names.get(k, str(k)): v for k, v in sorted(class_counts.items())},
        "error_count": len(errors),
        "errors_preview": errors[:20],
    }


def split_dataset(
    images_dir: str,
    labels_dir: str,
    out_dir: str,
    train_ratio: float = 0.7,
    val_ratio: float = 0.2,
    seed: int = 42,
) -> Dict:
    img_root = Path(images_dir)
    lbl_root = Path(labels_dir)
    out_root = Path(out_dir)

    pairs = []
    for img in sorted(img_root.iterdir()):
        if img.suffix.lower() not in IMAGE_EXTS:
            continue
        lbl = lbl_root / f"{img.stem}.txt"
        pairs.append((img, lbl if lbl.exists() else None))
    if not pairs:
        raise ValueError(f"No images found in {images_dir}")

    rng = random.Random(seed)
    rng.shuffle(pairs)
    n = len(pairs)
    n_train = max(1, int(n * train_ratio))
    n_val = max(0, int(n * val_ratio))
    splits = {
        "train": pairs[:n_train],
        "val": pairs[n_train:n_train + n_val],
        "test": pairs[n_train + n_val:],
    }

    counts = {}
    for split, items in splits.items():
        (out_root / "images" / split).mkdir(parents=True, exist_ok=True)
        (out_root / "labels" / split).mkdir(parents=True, exist_ok=True)
        for img, lbl in items:
            shutil.copy2(img, out_root / "images" / split / img.name)
            if lbl is not None:
                shutil.copy2(lbl, out_root / "labels" / split / lbl.name)
        counts[split] = len(items)
    return counts


def main():
    ap = argparse.ArgumentParser(description="Prepare or validate a YOLO dataset for ARIADNE.")
    ap.add_argument("--images", help="Folder with raw images (for splitting).")
    ap.add_argument("--labels", help="Folder with raw YOLO .txt labels (for splitting).")
    ap.add_argument("--out", default="training/dataset", help="Output dataset directory.")
    ap.add_argument("--validate", help="Validate an existing split dataset directory.")
    ap.add_argument("--yaml", default="training/data.yaml", help="Path to data.yaml.")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    if args.validate:
        report = validate_dataset(args.validate, args.yaml)
        print(json.dumps(report, indent=2))
        return

    if not args.images or not args.labels:
        ap.error("Provide either --validate DIR or both --images and --labels.")
    counts = split_dataset(args.images, args.labels, args.out, seed=args.seed)
    report = validate_dataset(args.out, args.yaml)
    print(json.dumps({"split_counts": counts, "validation": report}, indent=2))


if __name__ == "__main__":
    main()
