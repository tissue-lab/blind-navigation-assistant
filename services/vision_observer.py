"""Runs tactile-paving + object/hazard detection and turns frames into freshness-checked observations."""
import base64
import io
import time
from typing import Callable, Dict, Optional, Tuple

from services.image_annotator import annotate_image_bytes
from services.obstacle_detector import ObstacleDetector
from services.path_alignment import PathGeometryEstimator
from services.voice_guidance import summarize_scene

STALE_FRAME_SECONDS = 1.5


def _load_yolo_detector(weights: str) -> Optional[Callable]:
    """Legacy helper: returns detect(image_bytes) -> (boxes, w, h) for tactile paving."""
    try:
        from PIL import Image
        from ultralytics import YOLO  # type: ignore
    except Exception:
        return None
    try:
        model = YOLO(weights)
    except Exception:
        return None

    def detect(image_bytes: bytes):
        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        w, h = img.size
        res = model.predict(img, verbose=False)[0]
        boxes = [[*b.xyxy[0].tolist(), float(b.conf[0])] for b in res.boxes]
        return boxes, w, h

    return detect


def _load_color_detector() -> Optional[Callable]:
    try:
        from services.color_detector import detect
        return detect
    except Exception:
        return None


def load_default_detector(weights: str) -> Tuple[Optional[Callable], str]:
    det = _load_yolo_detector(weights)
    if det is not None:
        return det, "yolo"
    det = _load_color_detector()
    if det is not None:
        return det, "color"
    return None, "none"


class VisionObserver:
    def __init__(
        self,
        detector: Optional[Callable] = None,
        weights: str = "yolo/best.pt",
        object_weights: str = "yolo26n.pt",
        hazard_weights: str = "yolo/hazards_best.pt",
        clock: Callable[[], float] = time.time,
        detector_name: Optional[str] = None,
        obstacle_detector: Optional[ObstacleDetector] = None,
        allow_download: bool = False,
    ):
        if detector is not None:
            self._detector, self.detector_name = detector, detector_name or "custom"
            self._obstacle_detector = obstacle_detector
        else:
            self._detector, self.detector_name = load_default_detector(weights)
            self._obstacle_detector = obstacle_detector or ObstacleDetector(
                object_weights=object_weights,
                hazard_weights=hazard_weights,
                tactile_weights=weights,
                allow_download=allow_download,
            )
        self.estimator = PathGeometryEstimator()
        self._clock = clock
        self._last_seq: Dict[str, int] = {}
        self.latest_snapshots: Dict[str, Dict] = {}

    @property
    def has_detector(self) -> bool:
        return self._detector is not None or (
            self._obstacle_detector is not None and self._obstacle_detector.has_yolo
        )

    @property
    def obstacle_detector(self) -> Optional[ObstacleDetector]:
        return self._obstacle_detector

    def detector_status(self) -> Dict:
        info = {"tactile_detector": self.detector_name}
        if self._obstacle_detector is not None:
            info.update(self._obstacle_detector.status())
        else:
            info.update({
                "object_detector": "custom" if self._detector else "none",
                "hazard_detector": "none",
                "has_yolo": False,
            })
        return info

    def reset_stream(self, stream_id: str) -> None:
        self.estimator.reset(stream_id)
        self._last_seq.pop(stream_id, None)
        if self._obstacle_detector is not None:
            self._obstacle_detector.stabilizer.reset(stream_id)
        self.latest_snapshots.pop(stream_id, None)

    def observe(
        self,
        image_bytes: bytes,
        stream_id: str,
        seq: int,
        captured_at: Optional[float] = None,
        size: Optional[tuple] = None,
        detect_objects: bool = False,
        conf_threshold: Optional[float] = None,
        include_annotated: bool = False,
        user_mode: str = "standard",
        imgsz: int = 320,
        hfov_deg: float = 70.0,
    ) -> Dict:
        """Process one frame. Out-of-order and stale frames are rejected, not applied."""
        t0 = self._clock()
        last = self._last_seq.get(stream_id, -1)
        if seq <= last:
            return {"accepted": False, "reason": "out_of_order", "seq": seq}
        if captured_at is not None and t0 - captured_at > STALE_FRAME_SECONDS:
            self._last_seq[stream_id] = seq
            return {"accepted": False, "reason": "stale", "seq": seq}
        self._last_seq[stream_id] = seq

        # Full object + hazard + quality pipeline when requested and available
        if detect_objects and self._obstacle_detector is not None:
            try:
                det_res = self._obstacle_detector.detect_bytes(
                    image_bytes,
                    conf_threshold=conf_threshold,
                    stream_id=stream_id,
                    stabilize=True,
                    imgsz=imgsz,
                    hfov_deg=hfov_deg,
                )
            except Exception:
                return {"accepted": False, "reason": "decode_error", "seq": seq}

            w, h = size if size is not None else (det_res["width"], det_res["height"])
            paving_boxes = det_res["paving_boxes"]
            obs = self.estimator.estimate(paving_boxes, w, h, stream_id)
            obs_dict = obs.to_dict()
            latency_ms = int((self._clock() - t0) * 1000)
            summary = summarize_scene(
                det_res["detections"], alignment_obs=obs_dict, quality=det_res["quality"], user_mode=user_mode
            )
            payload = {
                "accepted": True,
                "seq": seq,
                "detector": det_res["detector"],
                "tactile_detector": self.detector_name,
                "hazard_detector": det_res["hazard_detector"],
                "observation": obs_dict,
                "detections": det_res["detections"],
                "quality": det_res["quality"],
                "summary": summary,
                "width": w,
                "height": h,
                "latency_ms": latency_ms,
                "observed_at": t0,
            }
            if include_annotated:
                banner = f"{det_res['detector']} | {latency_ms} ms | {len(det_res['detections'])} det"
                ann_bytes = annotate_image_bytes(
                    image_bytes, det_res["detections"], quality=det_res["quality"], banner_text=banner
                )
                payload["annotated_image"] = "data:image/jpeg;base64," + base64.b64encode(ann_bytes).decode("ascii")

            self.latest_snapshots[stream_id] = {
                "detections": det_res["detections"],
                "quality": det_res["quality"],
                "observation": obs_dict,
                "summary": summary,
                "observed_at": t0,
                "detector": det_res["detector"],
            }
            return payload

        # Lightweight Part 1 tactile-paving path (fully backward compatible)
        if self._detector is None:
            if size is None:
                return {"accepted": True, "seq": seq, "observation": {"valid": False, "state": "none"},
                        "detector": "none", "latency_ms": 0}
            boxes, (w, h) = [], size
        else:
            try:
                boxes, w, h = self._detector(image_bytes)
            except Exception:
                return {"accepted": False, "reason": "decode_error", "seq": seq}
            if size is not None:
                w, h = size

        obs = self.estimator.estimate(boxes, w, h, stream_id)
        return {
            "accepted": True, "seq": seq, "detector": self.detector_name,
            "observation": obs.to_dict(),
            "latency_ms": int((self._clock() - t0) * 1000),
            "observed_at": t0,
        }
