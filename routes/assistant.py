"""Multi-agent voice/chat assistant endpoints."""
from urllib.parse import urlsplit

from flask import Blueprint, current_app, jsonify, request, session

from models import database as db
from routes import guidance
from services import assistant as assistant_svc
from services import local_speech
from utils.decorators import login_required

bp = Blueprint("assistant", __name__, url_prefix="/api/assistant")


def local_speech_available():
    return bool(local_speech.POWERSHELL and request.remote_addr in {"127.0.0.1", "::1"}
                and urlsplit(request.host_url).hostname in {"127.0.0.1", "::1", "localhost"})


@bp.post("/transcribe-local")
@login_required
def transcribe_local():
    if not local_speech_available():
        return jsonify({"error": "Local Windows speech recognition is unavailable."}), 503
    if request.mimetype != "audio/wav":
        return jsonify({"error": "A WAV microphone clip is required."}), 415
    audio = request.stream.read(local_speech.MAX_AUDIO_BYTES + 1)
    if len(audio) > local_speech.MAX_AUDIO_BYTES:
        return jsonify({"error": "Microphone clip is too large."}), 413
    try:
        transcript = local_speech.transcribe(audio)
    except local_speech.QuietMicrophoneError as error:
        return jsonify({"error": str(error)}), 422
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    except RuntimeError as error:
        return jsonify({"error": str(error)}), 503
    if not transcript:
        return jsonify({"error": "No speech recognized. Try again closer to the microphone."}), 422
    return jsonify({"text": transcript})


@bp.post("/chat")
@login_required
def chat():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    if data.get("message") is not None and not isinstance(data["message"], str):
        return jsonify({"error": "message must be text"}), 400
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
    if result.get("data", {}).get("action") == "stop_navigation":
        guidance.stop_session(uid, announce=False)
    # Optionally push reply to guidance bus for voice playback
    if data.get("speak", False):
        guidance.bus.publish(uid, {"type": "assistant_reply", "text": result["reply"], "priority": 4})
    return jsonify(result)


@bp.get("/history")
@login_required
def history():
    uid = session["user_id"]
    return jsonify({"messages": db.list_assistant_messages(uid, limit=40)})
