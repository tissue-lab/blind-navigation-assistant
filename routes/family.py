"""Family account linking, live location sharing, and priority-3 family messages."""
from flask import Blueprint, jsonify, request, session

from models import database as db
from routes import guidance
from services.navigation import P_FAMILY
from utils.decorators import login_required

bp = Blueprint("family", __name__, url_prefix="/api/family")


@bp.get("/links")
@login_required
def links():
    uid = session["user_id"]
    raw = db.get_family_links(uid)
    items = []
    for r in raw:
        if r["user_id"] == uid:
            peer_id, peer_name, peer_role = r["family_user_id"], r["family_username"], r["family_role"]
        else:
            peer_id, peer_name, peer_role = r["user_id"], r["user_username"], r["user_role"]
        loc = guidance.locations.latest(peer_id) or db.latest_location(peer_id)
        mgr = guidance.sessions.get(peer_id)
        items.append({
            "link_id": r["id"],
            "peer_id": peer_id,
            "peer_username": peer_name,
            "peer_role": peer_role,
            "relation": r["relation"],
            "status": r["status"],
            "latest_location": loc,
            "navigation_status": mgr.status() if mgr else {"active": False},
        })
    return jsonify({"links": items})


@bp.post("/link")
@login_required
def link():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()
    relation = (data.get("relation") or "family").strip()[:30]
    if not username:
        return jsonify({"error": "username is required"}), 400
    peer = db.get_user_by_username(username)
    if not peer:
        return jsonify({"error": f"user '{username}' not found"}), 404
    if peer["id"] == uid:
        return jsonify({"error": "cannot link your own account"}), 400
    me = db.get_user(uid)
    if me["role"] == "family":
        lnk = db.link_family(peer["id"], uid, relation=relation)
    else:
        lnk = db.link_family(uid, peer["id"], relation=relation)
    return jsonify({"ok": True, "link": lnk, "peer_username": peer["username"]}), 201


@bp.delete("/link/<int:peer_id>")
@login_required
def unlink(peer_id: int):
    db.unlink_family(session["user_id"], peer_id)
    return jsonify({"ok": True})


@bp.post("/message")
@login_required
def send_message():
    uid = session["user_id"]
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    recipient_id = data.get("recipient_id")
    if not text:
        return jsonify({"error": "message text required"}), 400
    try:
        recipient_id = int(recipient_id)
    except (TypeError, ValueError):
        return jsonify({"error": "recipient_id required"}), 400
    if not db.is_family_linked(uid, recipient_id):
        return jsonify({"error": "accounts are not linked"}), 403
    msg = db.create_family_message(uid, recipient_id, text[:300])
    # Push straight into the recipient's live speech queue at priority P3 (P_FAMILY)
    guidance.bus.publish(recipient_id, {
        "type": "family_message",
        "text": f"Message from {msg['sender_username']}: {msg['text']}",
        "priority": P_FAMILY,
    })
    return jsonify(msg), 201


@bp.get("/messages")
@login_required
def messages():
    return jsonify({"messages": db.list_family_messages(session["user_id"], limit=40)})


@bp.get("/location/<int:peer_id>")
@login_required
def peer_location(peer_id: int):
    uid = session["user_id"]
    if uid != peer_id and not db.is_family_linked(uid, peer_id):
        return jsonify({"error": "not authorized to view this user's location"}), 403
    loc = guidance.locations.latest(peer_id) or db.latest_location(peer_id)
    recent = guidance.locations.recent(peer_id, 10)
    mgr = guidance.sessions.get(peer_id)
    return jsonify({
        "user_id": peer_id,
        "latest": loc,
        "recent": recent,
        "navigation_status": mgr.status() if mgr else {"active": False},
    })
