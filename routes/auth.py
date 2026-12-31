"""Account, settings, and password-reset endpoints."""
import hashlib
import secrets

from flask import Blueprint, current_app, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from models import database as db
from services.mailer import send_email
from utils.decorators import login_required

bp = Blueprint("auth", __name__, url_prefix="/api/auth")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@bp.post("/register")
def register():
    data = request.get_json(silent=True) or {}
    if any(data.get(field) is not None and not isinstance(data[field], str) for field in ("username", "password", "email")):
        return jsonify({"error": "username, password and email must be text"}), 400
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if len(username) < 3 or len(password) < 6:
        return jsonify({"error": "username >= 3 chars and password >= 6 chars required"}), 400
    if db.get_user_by_username(username):
        return jsonify({"error": "username already taken"}), 409
    role = data.get("role") if data.get("role") in ("user", "family") else "user"
    email = (data.get("email") or "").strip() or None
    uid = db.create_user(username, generate_password_hash(password), email, role)
    return jsonify({"id": uid, "username": username, "role": role}), 201


@bp.post("/login")
def login():
    data = request.get_json(silent=True) or {}
    if any(data.get(field) is not None and not isinstance(data[field], str) for field in ("username", "password")):
        return jsonify({"error": "username and password must be text"}), 400
    user = db.get_user_by_username((data.get("username") or "").strip())
    if not user or not check_password_hash(user["password_hash"], data.get("password") or ""):
        return jsonify({"error": "invalid credentials"}), 401
    session.clear()
    session["user_id"] = user["id"]
    return jsonify({"id": user["id"], "username": user["username"], "role": user["role"]})


@bp.post("/logout")
def logout():
    uid = session.get("user_id")
    if uid is not None:
        from routes import guidance
        guidance.stop_session(uid, announce=False)
    session.clear()
    return jsonify({"ok": True})


@bp.get("/me")
@login_required
def me():
    user = db.get_user(session["user_id"])
    return jsonify({
        "id": user["id"], "username": user["username"], "role": user["role"],
        "email": user.get("email"),
        "settings": db.get_settings(user["id"]),
    })


@bp.put("/settings")
@login_required
def update_settings():
    data = request.get_json(silent=True) or {}
    updates = {}
    if "preferred_name" in data:
        updates["preferred_name"] = str(data["preferred_name"] or "").strip()[:40]
    if "voice_speed" in data:
        try:
            updates["voice_speed"] = round(max(0.5, min(2.0, float(data["voice_speed"]))), 2)
        except (TypeError, ValueError):
            return jsonify({"error": "voice_speed must be numeric"}), 400
    if "voice_volume" in data:
        try:
            updates["voice_volume"] = round(max(0.1, min(1.0, float(data["voice_volume"]))), 2)
        except (TypeError, ValueError):
            return jsonify({"error": "voice_volume must be numeric"}), 400
    if "conf_threshold" in data:
        try:
            updates["conf_threshold"] = round(max(0.15, min(0.85, float(data["conf_threshold"]))), 2)
        except (TypeError, ValueError):
            return jsonify({"error": "conf_threshold must be numeric"}), 400
    if "camera_hfov" in data:
        try:
            updates["camera_hfov"] = round(max(45.0, min(100.0, float(data["camera_hfov"]))), 1)
        except (TypeError, ValueError):
            return jsonify({"error": "camera_hfov must be numeric"}), 400
    if "user_mode" in data:
        mode = str(data["user_mode"]).strip().lower()
        if mode not in ("concise", "standard", "detailed"):
            return jsonify({"error": "user_mode must be concise, standard, or detailed"}), 400
        updates["user_mode"] = mode
    for flag in ("encouragement", "high_contrast", "audio_alerts"):
        if flag in data:
            updates[flag] = 1 if bool(data[flag]) else 0

    db.update_settings(session["user_id"], **updates)
    from routes import guidance
    guidance.invalidate_settings(session["user_id"])
    return jsonify({"ok": True, "settings": db.get_settings(session["user_id"])})


@bp.post("/forgot-password")
def forgot_password():
    """Issue a time-limited reset token; sends SMTP email if configured, else returns preview in dev mode."""
    data = request.get_json(silent=True) or {}
    if data.get("username") is not None and not isinstance(data["username"], str):
        return jsonify({"error": "username must be text"}), 400
    username = (data.get("username") or "").strip()
    user = db.get_user_by_username(username) if username else None
    resp = {"ok": True, "message": "If the account exists and email is configured, a reset token will be sent."}
    if not user:
        return jsonify(resp)

    raw_token = secrets.token_urlsafe(24)
    db.create_reset_token(user["id"], _hash_token(raw_token), ttl_seconds=1800)

    sent, info = (False, "no email on file")
    if user.get("email"):
        sent, info = send_email(
            current_app.config.get("EMAIL_CONFIG", {}),
            user["email"],
            "ARIADNE password reset",
            f"Your ARIADNE password reset token (valid 30 minutes):\n\n{raw_token}\n",
        )
    if not sent and current_app.config.get("ALLOW_DEV_RESET_PREVIEW", False):
        resp["dev_reset_token"] = raw_token
        resp["note"] = f"Prototype mode ({info}): use dev_reset_token with /api/auth/reset-password."
    return jsonify(resp)


@bp.post("/reset-password")
def reset_password():
    data = request.get_json(silent=True) or {}
    if any(data.get(field) is not None and not isinstance(data[field], str) for field in ("token", "new_password")):
        return jsonify({"error": "token and new_password must be text"}), 400
    token = (data.get("token") or "").strip()
    new_password = data.get("new_password") or ""
    if not token or len(new_password) < 6:
        return jsonify({"error": "token and new_password (>= 6 chars) required"}), 400
    uid = db.consume_reset_token(_hash_token(token))
    if not uid:
        return jsonify({"error": "invalid or expired reset token"}), 400
    db.update_password_hash(uid, generate_password_hash(new_password))
    return jsonify({"ok": True, "message": "Password updated. You can now sign in."})
