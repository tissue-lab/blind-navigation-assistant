"""Image upload / camera snapshot / recorded-video analysis & detector status endpoints."""
import base64
import os
import time
import uuid

from flask import Blueprint, current_app, jsonify, request, send_from_directory, session

from models import database as db
from routes import guidance
from services.image_annotator import annotate_image_bytes
from services.path_alignment import PathGeometryEstimator
from services.video_processor import HAS_CV2, process_video
from services.voice_guidance import summarize_scene
from utils.decorators import login_required

bp = Blueprint("vision", __name__, url_prefix="/api/vision")

ALLOWED_VIDEO_EXT = {".mp4", ".avi", ".mov", ".webm", ".mkv"}


@bp.get("/status")
def status():
    obs = guidance.get_observer()
    info = obs.detector_status()
    info["video_processing_available"] = HAS_CV2
    return jsonify(info)


@bp.post("/analyze-image")
@login_required
def analyze_image():
    """Analyze an uploaded image or webcam snapshot with YOLO26 + hazard detection + distance + voice summary."""
    f = request.files.get("image") or request.files.get("frame")
    if not f:
        return jsonify({"error": "image file required"}), 400
    image_bytes = f.read()
    if not image_bytes:
        return jsonify({"error": "empty image"}), 400

    uid = session["user_id"]
    settings = db.get_settings(uid)
    user_mode = settings.get("user_mode", "standard")
    conf = request.form.get("conf_threshold", type=float)
    if conf is None:
        conf = float(settings.get("conf_threshold", 0.35))
    include_heur = request.form.get("heuristics", "1").lower() not in ("0", "false", "no")
    only_nav = request.form.get("only_navigation", "0").lower() in ("1", "true", "yes")

    detector = guidance.get_obstacle_detector()
    hfov = float(settings.get("camera_hfov", 70.0) or 70.0)
    try:
        res = detector.detect_bytes(
            image_bytes,
            conf_threshold=conf,
            include_heuristics=include_heur,
            only_navigation_relevant=only_nav,
            hfov_deg=hfov,
        )
    except Exception as e:
        return jsonify({"error": f"could not decode image: {e}"}), 400

    obs = PathGeometryEstimator().estimate(res["paving_boxes"], res["width"], res["height"], f"img-{uid}")
    obs_dict = obs.to_dict()
    summary = summarize_scene(
        res["detections"], alignment_obs=obs_dict, quality=res["quality"], user_mode=user_mode
    )
    banner = f"{res['detector']} | {res['latency_ms']} ms | {len(res['detections'])} detected"
    ann_bytes = annotate_image_bytes(
        image_bytes, res["detections"], quality=res["quality"], banner_text=banner
    )

    # Save snapshot so Assistant "What's ahead?" can inspect it too
    guidance.get_observer().latest_snapshots[f"live-{uid}"] = {
        "detections": res["detections"],
        "quality": res["quality"],
        "observation": obs_dict,
        "summary": summary,
        "observed_at": time.time(),
        "detector": res["detector"],
    }

    return jsonify({
        "width": res["width"],
        "height": res["height"],
        "detector": res["detector"],
        "hazard_detector": res["hazard_detector"],
        "latency_ms": res["latency_ms"],
        "detections": res["detections"],
        "paving_observation": obs_dict,
        "quality": res["quality"],
        "summary": summary,
        "annotated_image": "data:image/jpeg;base64," + base64.b64encode(ann_bytes).decode("ascii"),
    })


@bp.post("/analyze-video")
@login_required
def analyze_video():
    """Upload a recorded video and receive object/hazard timeline, stats, and annotated MP4 link."""
    if not HAS_CV2:
        return jsonify({"error": "OpenCV is not installed on the server; video processing unavailable."}), 503
    f = request.files.get("video")
    if not f or not f.filename:
        return jsonify({"error": "video file required"}), 400
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in ALLOWED_VIDEO_EXT:
        return jsonify({"error": f"unsupported video type '{ext}'. Allowed: {sorted(ALLOWED_VIDEO_EXT)}"}), 400

    uploads_dir = current_app.config.get("UPLOAD_FOLDER", "uploads")
    os.makedirs(uploads_dir, exist_ok=True)
    uid = session["user_id"]
    token = uuid.uuid4().hex
    in_path = os.path.join(uploads_dir, f"in_{token}{ext}")
    out_name = f"annotated_{uid}_{token}.mp4"
    out_path = os.path.join(uploads_dir, out_name)
    f.save(in_path)

    settings = db.get_settings(uid)
    stride = min(30, max(1, request.form.get("frame_stride", 5, type=int) or 5))
    max_frames = min(200, max(5, request.form.get("max_frames", 60, type=int) or 60))
    conf = request.form.get("conf_threshold", type=float)
    if conf is None:
        conf = float(settings.get("conf_threshold", 0.35))

    try:
        report = process_video(
            in_path,
            guidance.get_obstacle_detector(),
            output_path=out_path,
            frame_stride=stride,
            max_frames=max_frames,
            conf_threshold=conf,
            user_mode=settings.get("user_mode", "standard"),
        )
    except Exception as e:
        if os.path.isfile(out_path):
            os.remove(out_path)
        return jsonify({"error": f"video analysis failed: {e}"}), 400
    finally:
        try:
            if os.path.exists(in_path):
                os.remove(in_path)
        except OSError:
            pass

    if report.get("annotated_video"):
        report["annotated_video_url"] = f"/api/vision/uploads/{report['annotated_video']}"
    return jsonify(report)


@bp.get("/uploads/<filename>")
@login_required
def serve_upload(filename: str):
    safe = os.path.basename(filename)
    if not safe.startswith(f"annotated_{session['user_id']}_") or not safe.endswith(".mp4"):
        return jsonify({"error": "video not found"}), 404
    uploads_dir = os.path.abspath(current_app.config.get("UPLOAD_FOLDER", "uploads"))
    return send_from_directory(uploads_dir, safe)
