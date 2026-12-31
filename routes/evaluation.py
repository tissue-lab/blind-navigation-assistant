"""Performance evaluation (lighting robustness, latency/FPS) and safety/usability testing endpoints."""
from flask import Blueprint, jsonify, request, session

from models import database as db
from routes import guidance
from services import evaluator
from utils.decorators import login_required

bp = Blueprint("evaluation", __name__, url_prefix="/api/eval")


@bp.post("/run")
@login_required
def run_eval():
    """Run lighting-condition robustness & latency benchmark on an uploaded image or synthetic scene."""
    uid = session["user_id"]
    detector = guidance.get_obstacle_detector()
    f = request.files.get("image")
    name = (request.form.get("name") or "").strip() or ("Uploaded Image Benchmark" if f else "Synthetic Sidewalk Benchmark")
    conf = request.form.get("conf_threshold", type=float)
    try:
        if f:
            metrics = evaluator.evaluate_bytes(f.read(), detector, conf_threshold=conf)
        else:
            metrics = evaluator.evaluate_lighting_suite(detector, conf_threshold=conf)
    except Exception as e:
        return jsonify({"error": f"evaluation failed: {e}"}), 400

    saved = db.save_evaluation_run(uid, name, metrics["detector"], metrics)
    return jsonify(saved), 201


@bp.get("/runs")
@login_required
def list_runs():
    return jsonify({"runs": db.list_evaluation_runs(limit=20)})


@bp.get("/checklist")
@login_required
def checklist():
    return jsonify({"checklist": evaluator.SAFETY_USABILITY_CHECKLIST})


@bp.post("/feedback")
@login_required
def submit_feedback():
    data = request.get_json(silent=True) or {}
    if any(data.get(field) is not None and not isinstance(data[field], str) for field in ("scenario", "lighting", "notes")):
        return jsonify({"error": "scenario, lighting and notes must be text"}), 400
    scenario = (data.get("scenario") or "").strip()
    lighting = (data.get("lighting") or "normal").strip()
    if not scenario:
        return jsonify({"error": "scenario is required"}), 400
    try:
        clarity = max(1, min(5, int(data.get("clarity_rating", 3))))
        latency = max(1, min(5, int(data.get("latency_rating", 3))))
        safety = max(1, min(5, int(data.get("safety_rating", 3))))
        false_alerts = max(0, int(data.get("false_alert_count", 0)))
    except (TypeError, ValueError, OverflowError):
        return jsonify({"error": "ratings and false_alert_count must be integers"}), 400
    notes = (data.get("notes") or "").strip()[:500]
    row = db.save_usability_feedback(
        session["user_id"], scenario, lighting, clarity, latency, safety, false_alerts, notes
    )
    return jsonify(row), 201


@bp.get("/feedback")
@login_required
def list_feedback():
    rows = db.list_usability_feedback(limit=50)
    summary = {}
    if rows:
        n = len(rows)
        summary = {
            "count": n,
            "avg_clarity": round(sum(r["clarity_rating"] for r in rows) / n, 2),
            "avg_latency": round(sum(r["latency_rating"] for r in rows) / n, 2),
            "avg_safety": round(sum(r["safety_rating"] for r in rows) / n, 2),
            "total_false_alerts": sum(r["false_alert_count"] for r in rows),
        }
    return jsonify({"feedback": rows, "summary": summary})
