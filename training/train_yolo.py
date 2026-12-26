"""Fine-tune a pretrained YOLO26 model on the custom ARIADNE dataset.

Usage:
    python training/train_yolo.py --data training/data.yaml --model yolo26n.pt --epochs 50 --imgsz 640
    python training/train_yolo.py --data training/data.yaml --model yolo26n.pt --epochs 30 --export-onnx

Upon completion, the best checkpoint is copied to `yolo/best.pt` (or --output) and
validation metrics are saved alongside it as JSON so ARIADNE loads it automatically.
"""
import argparse
import json
import os
import shutil
from pathlib import Path


def train(
    data_yaml: str,
    base_model: str = "yolo26n.pt",
    epochs: int = 50,
    imgsz: int = 640,
    batch: int = 16,
    device: str = "",
    project: str = "runs/detect",
    name: str = "ariadne_yolo26",
    output_weights: str = "yolo/best.pt",
    export_onnx: bool = False,
):
    from ultralytics import YOLO  # type: ignore

    model = YOLO(base_model)
    # Navigation-tuned augmentations: lighting/HSV jitter simulates indoor/outdoor/dusk changes.
    train_kwargs = dict(
        data=data_yaml,
        epochs=epochs,
        imgsz=imgsz,
        batch=batch,
        project=project,
        name=name,
        hsv_h=0.015,
        hsv_s=0.65,
        hsv_v=0.45,
        degrees=5.0,
        translate=0.1,
        scale=0.5,
        fliplr=0.5,
        mosaic=1.0,
        patience=15,
    )
    if device:
        train_kwargs["device"] = device

    results = model.train(**train_kwargs)
    best_src = Path(results.save_dir) / "weights" / "best.pt"
    if not best_src.exists():
        raise FileNotFoundError(f"Expected trained checkpoint not found: {best_src}")

    dst = Path(output_weights)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(best_src, dst)

    metrics_obj = model.val(data=data_yaml, imgsz=imgsz)
    summary = {
        "base_model": base_model,
        "data_yaml": data_yaml,
        "epochs": epochs,
        "imgsz": imgsz,
        "output_weights": str(dst),
        "mAP50": round(float(metrics_obj.box.map50), 4),
        "mAP50_95": round(float(metrics_obj.box.map), 4),
        "precision": round(float(metrics_obj.box.mp), 4),
        "recall": round(float(metrics_obj.box.mr), 4),
    }
    metrics_path = dst.with_suffix(".metrics.json")
    metrics_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    if export_onnx:
        best_model = YOLO(str(dst))
        best_model.export(format="onnx", imgsz=imgsz)

    print(f"\nSaved best weights to: {dst}")
    print(f"Saved metrics to:      {metrics_path}")
    print(json.dumps(summary, indent=2))
    return summary


def main():
    ap = argparse.ArgumentParser(description="Fine-tune YOLO26 for ARIADNE Blind Navigation Assistant.")
    ap.add_argument("--data", default="training/data.yaml", help="Path to YOLO data.yaml.")
    ap.add_argument("--model", default="yolo26n.pt", help="Base weights (e.g. yolo26n.pt, yolo26s.pt).")
    ap.add_argument("--epochs", type=int, default=50)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--device", default="", help="'' (auto), 'cpu', or '0' for CUDA GPU.")
    ap.add_argument("--output", default="yolo/best.pt", help="Destination path for trained weights.")
    ap.add_argument("--export-onnx", action="store_true", help="Also export ONNX for edge deployment.")
    args = ap.parse_args()

    if not os.path.exists(args.data):
        raise SystemExit(f"Dataset YAML not found: {args.data}")
    train(
        data_yaml=args.data,
        base_model=args.model,
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        device=args.device,
        output_weights=args.output,
        export_onnx=args.export_onnx,
    )


if __name__ == "__main__":
    main()
