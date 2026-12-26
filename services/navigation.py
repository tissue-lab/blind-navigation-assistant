"""Route-aware navigation + tactile-path alignment state machine.

Baidu walking routes/GPS own macro decisions (steps, turns, crossings, deviation).
Vision gives local lateral observations. Route context and safety outrank micro-corrections.
"""
import math
import time
from collections import deque
from typing import Callable, Dict, List, Optional

from services.path_alignment import (CENTERED_THRESHOLD, CORRECTION_THRESHOLD,
                                     HISTORY_LEN, SEVERE_THRESHOLD)

# Event priorities (lower = more urgent) – mirrors static/js/guidance.js
P_SAFETY, P_ALIGN, P_ROUTE, P_FAMILY, P_ASSISTANT, P_BACKGROUND = range(6)

# --- Alignment constants ---
CONSISTENCY_WINDOW = 4
REQUIRED_CONSISTENT = 3
RECOVERY_FRAMES = 3
SEVERE_FRAMES = 3
TURN_SUPPRESSION_M = 12.0
CORRECTION_REPEAT_S = 10.0
POSITIVE_COOLDOWN_S = 20.0
ALIGN_TTL_S = 3.0
LOST_FRAMES = 6

# --- Route constants ---
ADVISORY_DISTANCES_M = (50.0, 15.0)
SEVERE_DEVIATION_M = 40.0
ARRIVAL_M = 15.0
ADVANCE_RADIUS_M = 6.0
MAX_ACCURACY_M = 50.0      # GPS fixes worse than this are ignored
CONFIRM_FIXES = 2          # consecutive good fixes needed to advance / arrive / flag deviation


def haversine_m(lat1, lng1, lat2, lng2) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi, dlmb = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _point_to_segment_m(lat, lng, a, b) -> float:
    """Distance from point to segment a-b (local equirectangular projection)."""
    k = math.cos(math.radians(lat)) * 111320.0
    ax, ay = (a[1] - lng) * k, (a[0] - lat) * 110540.0
    bx, by = (b[1] - lng) * k, (b[0] - lat) * 110540.0
    dx, dy = bx - ax, by - ay
    seg = dx * dx + dy * dy
    t = 0.0 if seg == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / seg))
    return math.hypot(ax + t * dx, ay + t * dy)


class NavigationManager:
    """One instance per user navigation session.

    route steps: [{"instruction": str, "kind": "straight|left|right|crossing|arrive",
                   "start": [lat,lng], "end": [lat,lng]}]
    The *end* of each non-final step is where its maneuver (turn/crossing) happens.
    """

    def __init__(self, steps: List[Dict], clock: Callable[[], float] = time.time):
        if not steps:
            raise ValueError("route has no steps")
        self.steps = steps
        self._clock = clock
        self.active = True
        self.step_index = 0
        self.context_version = 1           # bumps whenever route/alignment context changes
        self.position: Optional[tuple] = None
        self._advised: set = set()
        self._arrived = False
        self._confirm = {"advance": 0, "arrive": 0, "deviation": 0}
        self._gps_weak = False
        # alignment state
        self._dirs: deque = deque(maxlen=CONSISTENCY_WINDOW)
        self._centered_run = 0
        self._severe_run = 0
        self._miss_run = 0
        self._episode: Optional[Dict] = None
        self._last_positive = -1e9
        self._lost_announced = False
        self.last_alignment: Dict = {}

    # ---------- helpers ----------
    def _event(self, typ, text, priority, ttl=None, **extra) -> Dict:
        ev = {"type": typ, "text": text, "priority": priority,
              "context_version": self.context_version}
        if ttl is not None:
            ev["ttl"] = ttl
        ev.update(extra)
        return ev

    def _bump(self):
        self.context_version += 1

    def distance_to_maneuver(self) -> Optional[float]:
        if self.position is None:
            return None
        return haversine_m(*self.position, *self.steps[self.step_index]["end"])

    def _near_maneuver(self) -> bool:
        step = self.steps[self.step_index]
        d = self.distance_to_maneuver()
        return (d is not None and d <= TURN_SUPPRESSION_M
                and step.get("kind") in ("left", "right", "crossing"))

    def _deviation_m(self) -> Optional[float]:
        if self.position is None:
            return None
        s = self.steps[self.step_index]
        return _point_to_segment_m(*self.position, s["start"], s["end"])

    # ---------- public API ----------
    def start(self) -> List[Dict]:
        first = self.steps[0]
        return [self._event("route_start", f"Navigation started. {first['instruction']}", P_ROUTE)]

    def stop(self) -> List[Dict]:
        self.active = False
        self._bump()
        return [self._event("route_stop", "Navigation stopped.", P_ROUTE)]

    def _confirmed(self, key: str, condition: bool) -> bool:
        """True once `condition` held for CONFIRM_FIXES consecutive good GPS fixes."""
        self._confirm[key] = self._confirm[key] + 1 if condition else 0
        return self._confirm[key] >= CONFIRM_FIXES

    def update_position(self, lat: float, lng: float, accuracy: Optional[float] = None) -> List[Dict]:
        events: List[Dict] = []
        if not self.active or self._arrived:
            return events

        # ignore poor GPS fixes instead of acting on them
        if accuracy is not None and accuracy > MAX_ACCURACY_M:
            if not self._gps_weak:
                self._gps_weak = True
                events.append(self._event(
                    "gps_weak", "GPS signal is weak. Walk carefully; guidance may be delayed.",
                    P_ROUTE, ttl=6.0))
            return events
        self._gps_weak = False
        self.position = (lat, lng)

        dist = self.distance_to_maneuver()
        last_step = self.step_index == len(self.steps) - 1
        # a fix with accuracy of, say, 12 m can't resolve a 6 m radius: widen it a little
        radius = max(ADVANCE_RADIUS_M, min(accuracy or 0.0, 15.0))

        # arrival
        if self._confirmed("arrive", last_step and dist is not None and dist <= ARRIVAL_M):
            self._arrived = True
            self._bump()
            return [self._event("arrived", "You have arrived at your destination.", P_ROUTE)]

        # advance to next step when the maneuver point is reached
        if self._confirmed("advance", (not last_step) and dist is not None and dist <= radius):
            self.step_index += 1
            self._advised.clear()
            self._episode = None
            self._dirs.clear()
            self._confirm = {"advance": 0, "arrive": 0, "deviation": 0}
            self._bump()
            nxt = self.steps[self.step_index]
            events.append(self._event("step_advance", nxt["instruction"], P_ROUTE))
            return events

        # severe deviation from the planned step
        dev = self._deviation_m()
        off_route = dev is not None and dev >= max(SEVERE_DEVIATION_M, 2 * (accuracy or 0.0))
        if self._confirmed("deviation", off_route) and "deviation" not in self._advised:
            self._advised.add("deviation")
            self._bump()
            events.append(self._event(
                "route_deviation", "You appear to be off the route. Stop and wait while I re-plan.",
                P_SAFETY))
        elif dev is not None and dev < SEVERE_DEVIATION_M:
            self._advised.discard("deviation")

        # distance advisories before the maneuver
        step = self.steps[self.step_index]
        if dist is not None and not last_step:
            for threshold in ADVISORY_DISTANCES_M:
                key = ("adv", threshold)
                if dist <= threshold and key not in self._advised:
                    self._advised.add(key)
                    # mark farther advisories as done too if we skipped them
                    for t2 in ADVISORY_DISTANCES_M:
                        if t2 > threshold:
                            self._advised.add(("adv", t2))
                    what = {"left": "turn left", "right": "turn right",
                            "crossing": "a crossing", "straight": "the next point"}[
                        step.get("kind", "straight")]
                    events.append(self._event(
                        "route_advisory", f"In {int(round(threshold))} meters, {what}.",
                        P_ROUTE, ttl=8.0))
                    break
        return events

    def update_alignment(self, obs: Dict) -> List[Dict]:
        """Feed a vision observation dict (Observation.to_dict()). Returns guidance events."""
        events: List[Dict] = []
        if not self.active or self._arrived:
            return events
        now = self._clock()
        self.last_alignment = obs

        valid = bool(obs.get("valid")) and obs.get("offset") is not None

        # paving loss
        if not valid:
            self._miss_run += 1
            self._dirs.clear()
            self._centered_run = 0
            self._severe_run = 0
            if self._miss_run >= LOST_FRAMES and not self._lost_announced:
                self._lost_announced = True
                self._episode = None
                events.append(self._event(
                    "paving_lost", "Tactile paving not detected. Walk slowly and carefully.",
                    P_ALIGN, ttl=ALIGN_TTL_S * 2))
            return events
        self._miss_run = 0
        self._lost_announced = False

        # near turns/crossings the route context takes precedence over micro-corrections
        if self._near_maneuver():
            self._episode = None
            self._dirs.clear()
            self._centered_run = self._severe_run = 0
            return events

        offset = obs["offset"]
        a = abs(offset)
        sign = 1 if offset > 0 else -1

        self._dirs.append(sign if a >= CORRECTION_THRESHOLD else 0)
        self._centered_run = self._centered_run + 1 if a <= CENTERED_THRESHOLD else 0
        self._severe_run = self._severe_run + 1 if a >= SEVERE_THRESHOLD else 0

        consistent = sum(1 for d in self._dirs if d == sign) >= REQUIRED_CONSISTENT

        def correction_text(severe: bool) -> str:
            side = "right" if sign > 0 else "left"
            return (f"Tactile path is far to your {side}. Stop and move {side}."
                    if severe else f"Move slightly {side}.")

        if self._episode is None:
            if consistent and a >= CORRECTION_THRESHOLD:
                severe = self._severe_run >= SEVERE_FRAMES
                self._episode = {"sign": sign, "last_prompt": now, "severe": severe}
                self._bump()
                events.append(self._event("alignment_correction", correction_text(severe),
                                          P_ALIGN, ttl=ALIGN_TTL_S, severe=severe))
        else:
            ep = self._episode
            if self._centered_run >= RECOVERY_FRAMES:
                self._episode = None
                self._bump()
                if now - self._last_positive >= POSITIVE_COOLDOWN_S:
                    self._last_positive = now
                    events.append(self._event("alignment_recovered", "Good, you are back on the path.",
                                              P_BACKGROUND, ttl=ALIGN_TTL_S))
            elif (not ep["severe"] and self._severe_run >= SEVERE_FRAMES):
                ep["severe"] = True
                ep["last_prompt"] = now
                events.append(self._event("alignment_correction", correction_text(True),
                                          P_ALIGN, ttl=ALIGN_TTL_S, severe=True))
            elif consistent and a >= CORRECTION_THRESHOLD and now - ep["last_prompt"] >= CORRECTION_REPEAT_S:
                ep["last_prompt"] = now
                events.append(self._event("alignment_correction", correction_text(ep["severe"]),
                                          P_ALIGN, ttl=ALIGN_TTL_S, severe=ep["severe"]))
        return events

    def status(self) -> Dict:
        return {"active": self.active, "arrived": self._arrived, "step_index": self.step_index,
                "steps": len(self.steps), "distance_to_maneuver": self.distance_to_maneuver(),
                "context_version": self.context_version, "episode_open": self._episode is not None}
