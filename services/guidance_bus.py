"""Per-user guidance event stream with playback receipts (thread-safe, in-process)."""
import threading
import time
from collections import defaultdict, deque
from typing import Dict, List

from services.navigation import P_ALIGN, P_ROUTE


class GuidanceBus:
    def __init__(self, max_events: int = 200):
        self._lock = threading.Lock()
        self._events: Dict[int, deque] = defaultdict(lambda: deque(maxlen=max_events))
        self._next_id: Dict[int, int] = defaultdict(lambda: 1)
        self._receipts: Dict[int, Dict[int, Dict]] = defaultdict(dict)

    def publish(self, user_id: int, event: Dict) -> Dict:
        with self._lock:
            ev = dict(event)
            ev["id"] = self._next_id[user_id]
            ev.setdefault("created_at", time.time())
            self._next_id[user_id] += 1
            self._events[user_id].append(ev)
            return ev

    def publish_many(self, user_id: int, events: List[Dict]) -> List[Dict]:
        return [self.publish(user_id, e) for e in events]

    def poll(self, user_id: int, since: int = 0) -> List[Dict]:
        with self._lock:
            return [e for e in self._events[user_id] if e["id"] > since]

    def receipt(self, user_id: int, event_id: int, status: str, progress: float = 1.0) -> None:
        with self._lock:
            self._receipts[user_id][event_id] = {"status": status, "progress": progress,
                                                 "at": time.time()}

    def get_receipt(self, user_id: int, event_id: int):
        with self._lock:
            return self._receipts[user_id].get(event_id)

    def clear(self, user_id: int) -> None:
        with self._lock:
            self._events.pop(user_id, None)
            self._receipts.pop(user_id, None)

    def discard_route_events(self, user_id: int) -> None:
        with self._lock:
            events = self._events[user_id]
            self._events[user_id] = deque(
                (event for event in events if event.get("priority") not in (P_ALIGN, P_ROUTE)),
                maxlen=events.maxlen,
            )
