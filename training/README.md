# Custom YOLO26 Training Pipeline

ARIADNE works out of the box with pretrained **Ultralytics YOLO26 (`yolo26n.pt`)** for common indoor/outdoor objects plus classical fallback detectors for yellow tactile paving, potential curbs, and potholes. To achieve higher accuracy on specialized obstacles (**potholes, curbs, stairs, tactile paving, Indian street obstacles**), fine-tune YOLO26 on a labeled dataset:

## 1. Collect & Annotate Data
Recommended tools: **Roboflow**, **CVAT**, or **LabelImg** (export in **YOLO** format).

Suggested class IDs are in [`data.yaml`](data.yaml):
- Indoor: `person`, `chair`, `table`, `bag`, `bottle`, `door`, `stairs`
- Outdoor: `car`, `bicycle`, `motorcycle`, `bus`, `dog`, `pole`, `trash_bin`, `sign`
- Specialized hazards: `pothole`, `curb`, `tactile_paving`

Include diverse lighting (daylight, overcast, indoor fluorescent, dusk/low light, glare) and camera heights (chest/handheld).

## 2. Split & Validate the Dataset
```bash
python training/prepare_dataset.py --images path/to/images --labels path/to/labels --out training/dataset
python training/prepare_dataset.py --validate training/dataset --yaml training/data.yaml
```

## 3. Fine-Tune YOLO26
```bash
# On GPU (recommended, e.g., Google Colab T4):
python training/train_yolo.py --data training/data.yaml --model yolo26n.pt --epochs 60 --imgsz 640 --device 0

# On CPU (for small smoke tests):
python training/train_yolo.py --data training/data.yaml --model yolo26n.pt --epochs 10 --imgsz 416 --device cpu
```

Or train **only** specialized hazards and save to `yolo/hazards_best.pt` so ARIADNE combines them with pretrained `yolo26n.pt`:
```bash
python training/train_yolo.py --data training/data.yaml --model yolo26n.pt --epochs 60 --output yolo/hazards_best.pt
```

## 4. Deploy into ARIADNE
Restart `python app.py` (or `streamlit run streamlit_app.py`).
- If `yolo/best.pt` exists, ARIADNE loads it automatically as the primary model.
- If `yolo/hazards_best.pt` exists, ARIADNE loads it alongside `yolo26n.pt` and merges outputs with class-aware NMS.
