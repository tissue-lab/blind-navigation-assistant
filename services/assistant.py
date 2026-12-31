"""Multi-agent assistive router: Router -> Scene / Map / Settings / Family / Chat agents.

Works completely offline with deterministic intent handling, and optionally upgrades
the ChatAgent to any OpenAI-compatible endpoint (e.g., DeepSeek) if configured in `config.py`.
"""
import json
import re
import urllib.request
from typing import Dict, List, Optional, Tuple

from models import database as db
from services import route_provider
from services.voice_guidance import summarize_scene


def route_intent(text: str) -> str:
    """Classify user utterance into one of: settings, scene, map, family, help, chat."""
    q = (text or "").strip().lower()
    if q.rstrip('.!') == 'stop':
        return "map"
    if re.search(r"\b(faster|slower|louder|quieter|volume|speed|concise|detailed|standard mode|call me|preferred name|encourag)", q):
        return "settings"
    if re.search(r"\b(ahead|in front|obstacle|detect|what do you see|what is there|safe to walk|lighting|camera|scene|hazard|pothole|curb)", q):
        return "scene"
    if re.search(r"\b(route to|navigate to|take me to|walk to|where am i|next step|next turn|stop navigation|how far|my location|destination)", q):
        return "map"
    if re.search(r"\b(family|mom|dad|sister|brother|guardian|message family|tell family|read messages|share location)", q):
        return "family"
    if re.search(r"\b(help|commands|what can you do)\b", q):
        return "help"
    return "chat"


def _handle_settings(user_id: int, text: str) -> Tuple[str, Dict]:
    q = text.lower()
    settings = db.get_settings(user_id)
    speed = float(settings.get("voice_speed", 1.0))
    volume = float(settings.get("voice_volume", 1.0))
    updates: Dict = {}
    notes: List[str] = []

    if "faster" in q or "speed up" in q:
        speed = round(min(2.0, speed + 0.15), 2)
        updates["voice_speed"] = speed
        notes.append(f"Voice speed set to {speed:.2f}.")
    elif "slower" in q or "slow down" in q:
        speed = round(max(0.5, speed - 0.15), 2)
        updates["voice_speed"] = speed
        notes.append(f"Voice speed set to {speed:.2f}.")

    if "louder" in q or "volume up" in q:
        volume = round(min(1.0, volume + 0.15), 2)
        updates["voice_volume"] = volume
        notes.append(f"Volume set to {int(round(volume * 100))} percent.")
    elif "quieter" in q or "softer" in q or "volume down" in q:
        volume = round(max(0.1, volume - 0.15), 2)
        updates["voice_volume"] = volume
        notes.append(f"Volume set to {int(round(volume * 100))} percent.")

    if "concise" in q or "short mode" in q:
        updates["user_mode"] = "concise"
        notes.append("Switched to concise guidance mode.")
    elif "detailed" in q:
        updates["user_mode"] = "detailed"
        notes.append("Switched to detailed guidance mode.")
    elif "standard" in q or "normal mode" in q:
        updates["user_mode"] = "standard"
        notes.append("Switched to standard guidance mode.")

    if "no encouragement" in q or "turn off encouragement" in q or "disable encouragement" in q:
        updates["encouragement"] = 0
        notes.append("Encouragement prompts turned off.")
    elif "turn on encouragement" in q or "enable encouragement" in q:
        updates["encouragement"] = 1
        notes.append("Encouragement prompts turned on.")

    m = re.search(r"call me\s+([a-zA-Z][a-zA-Z\s'-]{0,24})", text, flags=re.IGNORECASE)
    if m:
        name = m.group(1).strip().rstrip(".!?")
        updates["preferred_name"] = name
        notes.append(f"Okay, I will call you {name}.")

    if updates:
        db.update_settings(user_id, **updates)
        return " ".join(notes), {"settings": db.get_settings(user_id)}
    return (
        f"Your current settings are: speed {speed:.2f}, volume {int(round(volume * 100))} percent, "
        f"mode {settings.get('user_mode', 'standard')}. Say 'speak slower', 'louder', or 'concise mode' to change them.",
        {"settings": settings},
    )


def _handle_scene(user_id: int, snapshot: Optional[Dict], user_mode: str) -> Tuple[str, Dict]:
    if not snapshot:
        return (
            "No recent camera frame is available yet. Enable the camera in Live Navigation or analyze an image first.",
            {"has_snapshot": False},
        )
    text = summarize_scene(
        snapshot.get("detections", []),
        alignment_obs=snapshot.get("observation"),
        quality=snapshot.get("quality"),
        user_mode=user_mode,
    )
    return text, {
        "has_snapshot": True,
        "detection_count": len(snapshot.get("detections", [])),
        "quality": snapshot.get("quality"),
    }


def _handle_map(
    user_id: int,
    text: str,
    nav_mgr,
    latest_loc: Optional[Dict],
) -> Tuple[str, Dict]:
    q = text.lower()
    if "stop navigation" in q or q.rstrip('.!') == 'stop':
        if not nav_mgr or not nav_mgr.active:
            return "Navigation is already stopped.", {"action": "stop_navigation"}
        return "Navigation stopped.", {"action": "stop_navigation"}

    if "where am i" in q or "my location" in q:
        if not latest_loc:
            return "I do not have a GPS fix yet. Please allow location access.", {"has_location": False}
        acc = latest_loc.get("accuracy")
        acc_txt = f" within about {int(round(acc))} meters" if acc is not None else ""
        return (
            f"Your latest position is latitude {latest_loc['lat']:.5f}, longitude {latest_loc['lng']:.5f}{acc_txt}.",
            {"location": latest_loc},
        )

    if any(k in q for k in ("next step", "next turn", "how far")):
        if not nav_mgr or not nav_mgr.active:
            return "No active navigation session. Search for a destination or say 'find route to Cubbon Park'.", {"active": False}
        step = nav_mgr.steps[nav_mgr.step_index]
        dist = nav_mgr.distance_to_maneuver()
        dist_txt = f" about {int(round(dist))} meters to the next maneuver." if dist is not None else ""
        return f"Step {nav_mgr.step_index + 1} of {len(nav_mgr.steps)}: {step['instruction']}{dist_txt}", {"status": nav_mgr.status()}

    m = re.search(r"(?:route to|navigate to|take me to|walk to)\s+(.+)", text, flags=re.IGNORECASE)
    if m:
        dest = m.group(1).strip().rstrip(".!?")
        if not latest_loc:
            return f"I need your current GPS location before finding a route to {dest}.", {"destination": dest, "action": "request_route"}
        try:
            origin = (float(latest_loc["lat"]), float(latest_loc["lng"]))
            dlat, dlng, label = route_provider.geocode(dest, near=origin)
            res = route_provider.walking_route(origin, (dlat, dlng))
            km = res["distance_m"] / 1000.0
            mins = max(1, int(round(res["duration_s"] / 60.0)))
            res["destination"] = {"lat": dlat, "lng": dlng, "label": label}
            return (
                f"Found a walking route to {label}: {km:.2f} kilometers, about {mins} minutes, "
                f"{len(res['steps'])} steps. Ready when you press Start navigation.",
                {"action": "load_route", "route": res},
            )
        except Exception as e:
            return f"Sorry, I could not find a walking route to {dest}: {e}", {"error": str(e)}

    if nav_mgr and nav_mgr.active:
        st = nav_mgr.status()
        return f"Navigation is active on step {st['step_index'] + 1} of {st['steps']}.", {"status": st}
    return "Say 'where am I', 'next step', or 'find route to' followed by a place name.", {}


def _handle_family(user_id: int, text: str, publish_fn=None) -> Tuple[str, Dict]:
    q = text.lower()
    if "read" in q:
        msgs = db.list_family_messages(user_id, limit=3)
        if not msgs:
            return "You have no family messages yet.", {"messages": []}
        lines = [f"From {m['sender_username']}: {m['text']}" for m in msgs]
        return "Latest messages: " + " | ".join(lines), {"messages": msgs}

    m = re.search(r"(?:message|tell)\s+family\s+(?:that\s+)?(.+)", text, flags=re.IGNORECASE)
    if m:
        body = m.group(1).strip()
        links = [link for link in db.get_family_links(user_id) if link["status"] == "accepted"]
        if not links:
            return "No family accounts are linked yet. Add one in the Family tab.", {"sent": 0}
        sent = 0
        for lnk in links:
            peer = lnk["family_user_id"] if lnk["user_id"] == user_id else lnk["user_id"]
            msg = db.create_family_message(user_id, peer, body)
            if publish_fn:
                publish_fn(peer, {"type": "family_message", "text": f"Message from {msg['sender_username']}: {body}", "priority": 3})
            sent += 1
        return f"Sent your message to {sent} linked family account{'s' if sent != 1 else ''}.", {"sent": sent}

    links = [link for link in db.get_family_links(user_id) if link["status"] == "accepted"]
    return (
        f"You have {len(links)} linked family account{'s' if len(links) != 1 else ''}. "
        "Say 'read family messages' or 'message family I am safe'.",
        {"links": len(links)},
    )


def _call_llm(text: str, system_prompt: str, llm_config: Optional[Dict]) -> Optional[str]:
    if not llm_config or not llm_config.get("api_key"):
        return None
    base = (llm_config.get("base_url") or "https://api.deepseek.com").rstrip("/")
    model = llm_config.get("model") or "deepseek-chat"
    url = base + "/v1/chat/completions"
    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": text},
        ],
        "max_tokens": 180,
        "temperature": 0.4,
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {llm_config['api_key']}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"].strip()
    except Exception:
        return None


def handle_message(
    user_id: int,
    text: str,
    snapshot: Optional[Dict] = None,
    nav_mgr=None,
    latest_loc: Optional[Dict] = None,
    llm_config: Optional[Dict] = None,
    publish_fn=None,
) -> Dict:
    """Route a message to the appropriate specialized agent and log history."""
    msg = (text or "").strip()
    if not msg:
        return {"agent": "router", "reply": "Please say or type a command.", "data": {}}

    settings = db.get_settings(user_id)
    user_mode = settings.get("user_mode", "standard")
    name = settings.get("preferred_name") or ""
    agent = route_intent(msg)

    if agent == "settings":
        reply, data = _handle_settings(user_id, msg)
    elif agent == "scene":
        reply, data = _handle_scene(user_id, snapshot, user_mode)
    elif agent == "map":
        reply, data = _handle_map(user_id, msg, nav_mgr, latest_loc)
    elif agent == "family":
        reply, data = _handle_family(user_id, msg, publish_fn=publish_fn)
    elif agent == "help":
        reply = (
            "I can help with: 'What's ahead?', 'Where am I?', 'Next step', "
            "'Find route to <place>', 'Speak slower', 'Concise mode', 'Detailed mode', "
            "'Message family I am safe', and 'Read family messages'."
        )
        data = {}
    else:
        sys_prompt = (
            "You are ARIADNE, a calm, safety-first voice navigation assistant for visually impaired users. "
            "Keep answers concise (1-2 short sentences suitable for text-to-speech). Never guarantee real-world traffic safety."
        )
        llm_reply = _call_llm(msg, sys_prompt, llm_config)
        if llm_reply:
            reply, data = llm_reply, {"source": "llm"}
        else:
            greet = f"Hi {name}! " if name else ""
            reply = (
                f"{greet}I am ARIADNE. Ask 'what's ahead?', 'where am I?', 'speak slower', "
                "'find route to a place', or 'read family messages'."
            )
            data = {"source": "local"}

    db.add_assistant_message(user_id, "user", msg, agent="router")
    db.add_assistant_message(user_id, "assistant", reply, agent=agent)
    return {"agent": agent, "reply": reply, "data": data}
