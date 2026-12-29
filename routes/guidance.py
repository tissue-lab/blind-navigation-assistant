"""Live navigation endpoints: session, GPS, camera frames, object/hazard alerts, event stream, receipts."""
import time
from typing import Dict

from flask import Blueprint, current_app, jsonify, request, session

from models import database as db
from services import route_provider
from services.guidance_bus import GuidanceBus
from services.location_store import LocationStore
from services.navigation import NavigationManager
from services.obstacle_detector import ObstacleDetector
from services.vision_observer import VisionObserver
from services.voice_guidance import ObstacleAlertEngine
from utils.decorators import login_required

bp = Blueprint("guidance", __name__, url_prefix="/api/navigation")

# In-process runtime state
bus = GuidanceBus()
locations = LocationStore()
sessions: Dict[int, NavigationManager] = {}
alert_engine = ObstacleAlertEngine()
_observer: VisionObserver = None
_settings_cache: Dict[int, tuple] = {}  # uid -> (settings_dict, fetched_at)
SETTINGS_CACHE_TTL_S = 5.0


def invalidate_settings(uid: int = None) -> None:
    if uid is None:
        _settings_cache.clear()
    else:
        _settings_cache.pop(uid, None)


def _get_cached_settings(uid: int) -> Dict:
    now = time.time()
    hit = _settings_cache.get(uid)
    if hit and now - hit[1] < SETTINGS_CACHE_TTL_S:
        return hit[0]
    s = db.get_settings(uid)
    _settings_cache[uid] = (s, now)
    return s


def get_observer() -> VisionObserver:
    global _observer
    if _observer is None:
        cfg = current_app.config
        obj_detector = ObstacleDetector(
            object_weights=cfg.get("OBJECT_MODEL_WEIGHTS", "yolo26n.pt"),
            hazard_weights=cfg.get("HAZARD_MODEL_WEIGHTS", "yolo/hazards_best.pt"),
            tactile_weights=cfg.get("MODEL_WEIGHTS", "yolo/best.pt"),
            conf_threshold=float(cfg.get("CONF_THRESHOLD", 0.35)),
            allow_download=bool(cfg.get("ALLOW_YOLO_DOWNLOAD", False)),
        )
        _observer = VisionObserver(
            weights=cfg.get("MODEL_WEIGHTS", "yolo/best.pt"),
            object_weights=cfg.get("OBJECT_MODEL_WEIGHTS", "yolo26n.pt"),
            hazard_weights=cfg.get("HAZARD_MODEL_WEIGHTS", "yolo/hazards_best.pt"),
            obstacle_detector=obj_detector,
        )
    return _observer


def set_observer(obs: VisionObserver) -> None:
    global _observer
    _observer = obs


def get_obstacle_detector() -> ObstacleDetector:
    obs = get_observer()
    if obs.obstacle_detector is not None:
        return obs.obstacle_detector
    cfg = current_app.config
    return ObstacleDetector(
        object_weights=cfg.get("OBJECT_MODEL_WEIGHTS", "yolo26n.pt"),
        hazard_weights=cfg.get("HAZARD_MODEL_WEIGHTS", "yolo/hazards_best.pt"),
        tactile_weights=cfg.get("MODEL_WEIGHTS", "yolo/best.pt"),
        allow_download=bool(cfg.get("ALLOW_YOLO_DOWNLOAD", False)),
    )


def _validate_steps(steps):
    if not isinstance(steps, list) or not steps:
        return "steps must be a non-empty list"
    for s in steps:
        if not all(k in s for k in ("instruction", "start", "end")):
            return "each step needs instruction, start, end"
        if len(s["start"]) != 2 or len(s["end"]) != 2:
            return "start/end must be [lat, lng]"
    return None


@bp.post("/start")
@login_required
def start():
    data = request.get_json(silent=True) or {}
    err = _validate_steps(data.get("steps"))
    if err:
        return jsonify({"error": err}), 400
    uid = session["user_id"]
    bus.clear(uid)
    alert_engine.reset_user(uid)
    get_observer().reset_stream(f"live-{uid}")
    mgr = NavigationManager(data["steps"])
    sessions[uid] = mgr
    bus.publish_many(uid, mgr.start())
    return jsonify(mgr.status()), 201


@bp.post("/stop")
@login_required
def stop():
    uid = session["user_id"]
    alert_engine.reset_user(uid)
    mgr = sessions.pop(uid, None)
    if mgr:
        bus.publish_many(uid, mgr.stop())
    return jsonify({"ok": True})


@bp.post("/position")
@login_required
def position():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    try:
        lat, lng = float(data["lat"]), float(data["lng"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "lat and lng required"}), 400
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return jsonify({"error": "coordinates out of range"}), 400
    accuracy = data.get("accuracy")
    try:
        accuracy = float(accuracy) if accuracy is not None else None
    except (TypeError, ValueError):
        accuracy = None
    locations.add(uid, lat, lng, accuracy)
    db.record_location(uid, lat, lng, accuracy)
    mgr = sessions.get(uid)
    if not mgr:
        return jsonify({"active": False})
    bus.publish_many(uid, mgr.update_position(lat, lng, accuracy))
    return jsonify(mgr.status())


@bp.post("/route")
@login_required
def route():
    """Find a walking route. Body: {origin:{lat,lng}, destination:"text" | {lat,lng}}."""
    data = request.get_json(silent=True) or {}
    try:
        o = data["origin"]
        origin = (float(o["lat"]), float(o["lng"]))
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "origin {lat, lng} required"}), 400
    dest = data.get("destination")
    try:
        if isinstance(dest, str) and dest.strip():
            dlat, dlng, label = route_provider.geocode(dest.strip(), near=origin)
        elif isinstance(dest, dict):
            dlat, dlng, label = float(dest["lat"]), float(dest["lng"]), "destination"
        else:
            return jsonify({"error": "destination required"}), 400
        result = route_provider.walking_route(origin, (dlat, dlng))
    except route_provider.RouteError as e:
        return jsonify({"error": str(e)}), 502
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "invalid destination"}), 400
    result["destination"] = {"lat": dlat, "lng": dlng, "label": label}
    return jsonify(result)


@bp.post("/frame")
@login_required
def frame():
    """Latest-frame processing: client sends one frame at a time with a monotonic seq.

    Optional form flags:
      detect_objects=1   -> run YOLO26 object + specialized hazard + quality pipeline
      annotate=1         -> return base64 JPEG overlay with zone lines & distance labels
    """
    uid = session["user_id"]
    f = request.files.get("frame")
    try:
        seq = int(request.form["seq"])
    except (KeyError, ValueError):
        return jsonify({"error": "seq required"}), 400
    size = None
    if request.form.get("width") and request.form.get("height"):
        size = (int(request.form["width"]), int(request.form["height"]))
    captured = request.form.get("captured_at", type=float)
    detect_objects = request.form.get("detect_objects", "0").lower() in ("1", "true", "yes")
    include_annotated = request.form.get("annotate", "0").lower() in ("1", "true", "yes")

    settings = _get_cached_settings(uid)
    user_mode = settings.get("user_mode", "standard")
    conf = request.form.get("conf_threshold", type=float)
    if conf is None:
        conf = float(settings.get("conf_threshold", 0.35))
    hfov = float(settings.get("camera_hfov", 70.0) or 70.0)
    imgsz = request.form.get("imgsz", 416, type=int) or 416
    imgsz = max(160, min(640, imgsz))

    result = get_observer().observe(
        f.read() if f else b"",
        f"live-{uid}",
        seq,
        captured,
        size,
        detect_objects=detect_objects,
        conf_threshold=conf,
        include_annotated=include_annotated,
        user_mode=user_mode,
        imgsz=imgsz,
        hfov_deg=hfov,
    )
    mgr = sessions.get(uid)
    if result.get("accepted"):
        if mgr:
            bus.publish_many(uid, mgr.update_alignment(result["observation"]))
        if detect_objects:
            ctx_ver = mgr.context_version if mgr else 1
            alerts = alert_engine.build_events(
                uid,
                result.get("detections", []),
                quality=result.get("quality"),
                user_mode=user_mode,
                context_version=ctx_ver,
            )
            if alerts:
                # Return the ID-stamped events so client plays them immediately without duplicates on /events poll
                result["alerts"] = bus.publish_many(uid, alerts)
    return jsonify(result)


@bp.get("/events")
@login_required
def events():
    uid = session["user_id"]
    since = request.args.get("since", 0, type=int)
    mgr = sessions.get(uid)
    return jsonify({"events": bus.poll(uid, since), "server_time": time.time(),
                    "status": mgr.status() if mgr else {"active": False}})


@bp.post("/receipt")
@login_required
def receipt():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    if "event_id" not in data:
        return jsonify({"error": "event_id required"}), 400
    bus.receipt(uid, int(data["event_id"]), data.get("status", "played"),
                float(data.get("progress", 1.0)))
    return jsonify({"ok": True})
