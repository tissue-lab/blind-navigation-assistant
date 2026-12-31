"""Recorded-video upload processing: samples frames, detects objects/hazards, and exports summary + annotated video."""
import os
import time
from collections import Counter
from typing import Dict, List, Optional

import numpy as np
from PIL import Image

from services.image_annotator import annotate_image
from services.obstacle_detector import ObstacleDetector
from services.path_alignment import PathGeometryEstimator
from services.voice_guidance import summarize_scene

try:
    import cv2  # type: ignore

    HAS_CV2 = True
except Exception:
    cv2 = None
    HAS_CV2 = False


def process_video(
    input_path: str,
    detector: ObstacleDetector,
    output_path: Optional[str] = None,
    frame_stride: int = 5,
    max_frames: int = 120,
    conf_threshold: Optional[float] = None,
    user_mode: str = "standard",
) -> Dict:
    """Analyze a recorded video file and optionally write an annotated MP4."""
    if not HAS_CV2:
        raise RuntimeError("OpenCV (cv2) is required to decode recorded videos.")
    if not os.path.exists(input_path):
        raise FileNotFoundError(input_path)

    cap = cv2.VideoCapture(input_path)
    if not cap.isOpened():
        cap.release()
        raise ValueError("Could not open video file (unsupported format or corrupted).")

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
    if fps <= 0 or fps > 240:
        fps = 25.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

    stride = max(1, int(frame_stride))
    writer = None
    annotated_written = False
    if output_path and width > 0 and height > 0:
        out_fps = max(1.0, fps / stride)
        for fourcc_name in ("mp4v", "avc1", "XVID"):
            try:
                fourcc = cv2.VideoWriter_fourcc(*fourcc_name)
                cand = cv2.VideoWriter(output_path, fourcc, out_fps, (width, height))
                if cand.isOpened():
                    writer = cand
                    break
                cand.release()
            except Exception:
                continue

    estimator = PathGeometryEstimator()
    stream_id = f"video-{int(time.time() * 1000)}"
    detector.stabilizer.reset(stream_id)

    frame_idx = 0
    processed = 0
    label_counts: Counter = Counter()
    zone_counts: Counter = Counter()
    quality_counts: Counter = Counter()
    latencies: List[int] = []
    timeline: List[Dict] = []
    closest_obstacle: Optional[Dict] = None
    paving_valid_frames = 0

    try:
        while processed < max_frames:
            ok, bgr = cap.read()
            if not ok:
                break
            if frame_idx % stride != 0:
                frame_idx += 1
                continue

            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            pil_img = Image.fromarray(rgb)
            res = detector.detect_image(
                pil_img,
                conf_threshold=conf_threshold,
                stream_id=stream_id,
                stabilize=True,
            )
            obs = estimator.estimate(res["paving_boxes"], res["width"], res["height"], stream_id)
            if obs.valid:
                paving_valid_frames += 1

            ts = round(frame_idx / fps, 2)
            latencies.append(res["latency_ms"])
            quality_counts[res["quality"]["status"]] += 1

            non_paving = [d for d in res["detections"] if d["label"] != "tactile_paving"]
            for d in res["detections"]:
                label_counts[d["label"]] += 1
                zone_counts[d["zone"]] += 1
            for d in non_paving:
                if closest_obstacle is None or d["distance_m"] < closest_obstacle["distance_m"]:
                    closest_obstacle = {**d, "timestamp_s": ts, "frame": frame_idx}

            timeline.append({
                "frame": frame_idx,
                "timestamp_s": ts,
                "count": len(res["detections"]),
                "quality": res["quality"]["status"],
                "paving_state": obs.state,
                "paving_offset": round(obs.offset, 3) if obs.offset is not None else None,
                "top_objects": [
                    f"{d['label']} ({d['zone']}, ~{d['distance_m']:.1f}m)" for d in non_paving[:3]
                ],
                "summary": summarize_scene(
                    res["detections"], alignment_obs=obs.to_dict(), quality=res["quality"], user_mode=user_mode
                ),
            })

            if writer is not None:
                banner = f"t={ts:.1f}s | {res['detector']} | {res['latency_ms']}ms | {len(res['detections'])} det"
                ann_pil = annotate_image(pil_img, res["detections"], quality=res["quality"], banner_text=banner)
                ann_bgr = cv2.cvtColor(np.asarray(ann_pil), cv2.COLOR_RGB2BGR)
                if ann_bgr.shape[1] != width or ann_bgr.shape[0] != height:
                    ann_bgr = cv2.resize(ann_bgr, (width, height))
                writer.write(ann_bgr)
                annotated_written = True

            processed += 1
            frame_idx += 1
    finally:
        cap.release()
        detector.stabilizer.reset(stream_id)
        if writer is not None:
            writer.release()

    if not processed:
        raise ValueError("No video frames could be decoded.")

    avg_latency = round(sum(latencies) / len(latencies), 1) if latencies else 0.0
    est_fps = round(1000.0 / avg_latency, 1) if avg_latency > 0 else 0.0
    return {
        "total_frames": total_frames,
        "processed_frames": processed,
        "frame_stride": stride,
        "video_fps": round(fps, 2),
        "duration_s": round(total_frames / fps, 2) if fps > 0 and total_frames > 0 else None,
        "resolution": f"{width}x{height}",
        "avg_latency_ms": avg_latency,
        "estimated_processing_fps": est_fps,
        "detector": detector.object_model_name,
        "label_counts": dict(label_counts.most_common()),
        "zone_counts": dict(zone_counts),
        "quality_counts": dict(quality_counts),
        "paving_detected_ratio": round(paving_valid_frames / processed, 3) if processed else 0.0,
        "closest_obstacle": closest_obstacle,
        "annotated_video": os.path.basename(output_path) if (output_path and annotated_written) else None,
        "timeline": timeline,
    }
