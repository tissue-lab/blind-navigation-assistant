"""Multi-agent voice/chat assistant endpoints."""
from flask import Blueprint, current_app, jsonify, request, session

from models import database as db
from routes import guidance
from services import assistant as assistant_svc
from utils.decorators import login_required

bp = Blueprint("assistant", __name__, url_prefix="/api/assistant")


@bp.post("/chat")
@login_required
def chat():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    text = (data.get("message") or "").strip()
    if not text:
        return jsonify({"error": "message is required"}), 400

    snapshot = guidance.get_observer().latest_snapshots.get(f"live-{uid}")
    nav_mgr = guidance.sessions.get(uid)
    latest_loc = guidance.locations.latest(uid) or db.latest_location(uid)

    result = assistant_svc.handle_message(
        user_id=uid,
        text=text,
        snapshot=snapshot,
        nav_mgr=nav_mgr,
        latest_loc=latest_loc,
        llm_config=current_app.config.get("DEEPSEEK_CONFIG"),
        publish_fn=guidance.bus.publish,
    )
    if result.get("agent") == "settings":
        guidance.invalidate_settings(uid)
    # Optionally push reply to guidance bus for voice playback
    if data.get("speak", False):
        guidance.bus.publish(uid, {"type": "assistant_reply", "text": result["reply"], "priority": 4})
    return jsonify(result)


@bp.get("/history")
@login_required
def history():
    uid = session["user_id"]
    return jsonify({"messages": db.list_assistant_messages(uid, limit=40)})
