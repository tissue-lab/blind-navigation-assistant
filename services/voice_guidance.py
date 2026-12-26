"""Advanced voice-guidance alert engine for object, hazard, and quality observations.

Aligns with the priority hierarchy in `services/navigation.py` and `static/js/guidance.js`:
  0 (P_SAFETY)     - Immediate collision / very close obstacle or severe hazard ahead
  1 (P_ALIGN)      - Tactile-paving alignment corrections
  2 (P_ROUTE)      - Walking route guidance + near-field obstacle warnings
  3 (P_FAMILY)     - Family messages
  4 (P_ASSISTANT)  - Assistant replies + medium-distance informational detections
  5 (P_BACKGROUND) - Positive feedback, encouragement, low-urgency info
"""
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple

P_SAFETY, P_ALIGN, P_ROUTE, P_FAMILY, P_ASSISTANT, P_BACKGROUND = range(6)

PROXIMITY_RANK = {"unknown": 0, "far": 1, "medium": 2, "near": 3, "very_close": 4}
HAZARD_LABELS = {"pothole", "curb", "stairs", "step", "bollard", "crack"}

COOLDOWN_S = {
    P_SAFETY: 4.0,
    P_ALIGN: 8.0,
    P_ROUTE: 7.5,
    P_ASSISTANT: 12.0,
    P_BACKGROUND: 18.0,
}
QUALITY_COOLDOWN_S = 20.0


def _zone_phrase(zone: str) -> str:
    if zone == "left":
        return "on your left"
    if zone == "right":
        return "on your right"
    return "ahead"


def _human_label(label: str) -> str:
    return (label or "object").replace("_", " ").strip()


def format_obstacle_alert(det: Dict, user_mode: str = "standard") -> Tuple[str, int, float]:
    """Return (spoken_text, priority, ttl_seconds) for a single enriched detection."""
    label = _human_label(det.get("label", "object"))
    zone = det.get("zone", "centre")
    dist = det.get("distance_m")
    prox = det.get("proximity", "unknown")
    conf = float(det.get("conf", 0.0))
    is_hazard = det.get("label") in HAZARD_LABELS or det.get("category") == "hazard"
    is_heuristic = det.get("source") == "heuristic"
    where = _zone_phrase(zone)

    # Determine priority based on zone, proximity, and hazard type
    if (prox == "very_close" and (zone == "centre" or is_hazard)) or (is_hazard and prox == "near" and zone == "centre"):
        priority, ttl = P_SAFETY, 2.5
    elif prox in ("very_close", "near") or is_hazard:
        priority, ttl = P_ROUTE, 4.0
    elif prox == "medium":
        priority, ttl = P_ASSISTANT, 5.0
    else:
        priority, ttl = P_BACKGROUND, 6.0

    qualifier = "possible " if is_heuristic else ""
    dist_short = f"{dist:.1f} m" if dist is not None else ""
    dist_spoken = f"about {dist:.1f} meters" if dist is not None else ""

    if user_mode == "concise":
        prefix = "Stop, " if priority == P_SAFETY else ""
        text = f"{prefix}{qualifier}{label} {where}" + (f", {dist_short}" if dist_short else "") + "."
        return text, priority, ttl

    if user_mode == "detailed":
        pct = int(round(conf * 100))
        prefix = "Danger: " if priority == P_SAFETY else ("Warning: " if priority <= P_ROUTE else "")
        zone_word = "directly ahead in the centre" if zone == "centre" else where
        dist_part = f", approximately {dist:.1f} meters away" if dist is not None else ""
        suffix = " Please stop and check." if priority == P_SAFETY else ""
        text = f"{prefix}{qualifier}{label} {zone_word}{dist_part}, confidence {pct} percent.{suffix}"
        return text, priority, ttl

    # standard mode (matches ARIADNE guidance log style from project slides)
    if priority == P_SAFETY:
        dist_part = f", {dist_spoken}" if dist_spoken else ""
        return f"Danger: {qualifier}{label} very close {where}{dist_part}. Stop.", priority, ttl
    if priority == P_ROUTE:
        dist_part = f", {dist_spoken}" if dist_spoken else ""
        return f"Warning: {qualifier}{label} {where}{dist_part}.", priority, ttl
    if priority == P_ASSISTANT:
        dist_part = f", {dist_spoken}" if dist_spoken else ""
        return f"{qualifier}{label} {where}{dist_part}.", priority, ttl
    return f"{qualifier}{label} detected {where}.", priority, ttl


def summarize_scene(
    detections: Sequence[Dict],
    alignment_obs: Optional[Dict] = None,
    quality: Optional[Dict] = None,
    user_mode: str = "standard",
) -> str:
    """Create a clear spoken summary of the current scene (for image analysis or 'what's ahead?')."""
    parts: List[str] = []
    if quality and quality.get("warning"):
        parts.append(quality["warning"])

    obstacles = [d for d in detections if d.get("label") != "tactile_paving"]
    paving = [d for d in detections if d.get("label") == "tactile_paving"]

    if not obstacles:
        parts.append("No obstacles detected in view.")
    else:
        ordered = sorted(obstacles, key=lambda d: (d.get("distance_m") if d.get("distance_m") is not None else 99.0, -d.get("conf", 0.0)))
        top = ordered[:3]
        if user_mode == "concise":
            items = [
                f"{'possible ' if d.get('source') == 'heuristic' else ''}{_human_label(d['label'])} {_zone_phrase(d.get('zone', 'centre'))}"
                + (f" {d['distance_m']:.1f} m" if d.get("distance_m") is not None else "")
                for d in top
            ]
            parts.append("; ".join(items) + ".")
        else:
            count_word = f"{len(obstacles)} object{'s' if len(obstacles) != 1 else ''}"
            items = [
                f"{'possible ' if d.get('source') == 'heuristic' else ''}{_human_label(d['label'])} {_zone_phrase(d.get('zone', 'centre'))}"
                + (f" at about {d['distance_m']:.1f} meters" if d.get("distance_m") is not None else "")
                for d in top
            ]
            extra = f" Plus {len(obstacles) - len(top)} more further away." if len(obstacles) > len(top) else ""
            parts.append(f"Detected {count_word}: " + ", ".join(items) + "." + extra)

    if alignment_obs and alignment_obs.get("valid") and alignment_obs.get("offset") is not None:
        off = float(alignment_obs["offset"])
        if abs(off) <= 0.07:
            parts.append("Tactile paving is centered ahead.")
        else:
            side = "right" if off > 0 else "left"
            parts.append(f"Tactile paving is slightly to your {side}.")
    elif paving:
        parts.append(f"Tactile paving detected {_zone_phrase(paving[0].get('zone', 'centre'))}.")

    return " ".join(parts)


class ObstacleAlertEngine:
    """Rate-limited, escalation-aware obstacle alert generator scoped per user."""

    def __init__(self, clock: Callable[[], float] = time.time, max_alerts_per_frame: int = 2):
        self._clock = clock
        self._max_alerts = max_alerts_per_frame
        self._last_alert: Dict[Tuple[int, str, str], Tuple[float, int]] = {}
        self._last_quality_alert: Dict[int, float] = {}

    def reset_user(self, user_id: int) -> None:
        for k in [k for k in self._last_alert if k[0] == user_id]:
            del self._last_alert[k]
        self._last_quality_alert.pop(user_id, None)

    def build_events(
        self,
        user_id: int,
        detections: Sequence[Dict],
        quality: Optional[Dict] = None,
        user_mode: str = "standard",
        context_version: int = 1,
        include_background: bool = False,
    ) -> List[Dict]:
        """Turn frame detections and quality diagnostics into prioritized guidance events."""
        now = self._clock()
        events: List[Dict] = []

        # Frame-quality alerts (occluded camera / very dark / glare)
        if quality and quality.get("status") in ("occluded", "very_dark", "low_light", "glare"):
            last_q = self._last_quality_alert.get(user_id, -1e9)
            if now - last_q >= QUALITY_COOLDOWN_S:
                self._last_quality_alert[user_id] = now
                q_prio = P_SAFETY if quality["status"] == "occluded" else P_ROUTE
                events.append({
                    "type": "camera_quality",
                    "text": quality["warning"],
                    "priority": q_prio,
                    "ttl": 5.0,
                    "context_version": context_version,
                    "quality_status": quality["status"],
                })

        # Filter out tactile_paving (handled by NavigationManager alignment state machine)
        candidates = [d for d in detections if d.get("label") != "tactile_paving"]
        # Sort by urgency: lowest priority number first, then closest distance, then highest conf
        scored: List[Tuple[int, float, float, str, float, Dict]] = []
        for d in candidates:
            text, prio, ttl = format_obstacle_alert(d, user_mode=user_mode)
            if prio == P_BACKGROUND and not include_background:
                continue
            dist = float(d["distance_m"]) if d.get("distance_m") is not None else 99.0
            scored.append((prio, dist, -float(d.get("conf", 0.0)), text, ttl, d))

        scored.sort(key=lambda item: (item[0], item[1], item[2]))

        emitted = 0
        for prio, dist, _nconf, text, ttl, d in scored:
            if emitted >= self._max_alerts:
                break
            key = (user_id, str(d.get("label", "")), str(d.get("zone", "centre")))
            prox_rank = PROXIMITY_RANK.get(d.get("proximity", "unknown"), 0)
            prev = self._last_alert.get(key)
            cooldown = COOLDOWN_S.get(prio, 10.0)
            escalated = prev is not None and prox_rank > prev[1] and prox_rank >= PROXIMITY_RANK["near"]
            if prev is not None and not escalated and (now - prev[0] < cooldown):
                continue
            self._last_alert[key] = (now, prox_rank)
            emitted += 1
            events.append({
                "type": "obstacle_warning" if prio <= P_ROUTE else "obstacle_info",
                "text": text,
                "priority": prio,
                "ttl": ttl,
                "context_version": context_version,
                "label": d.get("label"),
                "zone": d.get("zone"),
                "distance_m": d.get("distance_m"),
                "proximity": d.get("proximity"),
                "source": d.get("source"),
                "category": d.get("category"),
            })
        return events
