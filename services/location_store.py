"""Recent in-process positions per user (also what family accounts will read later)."""
import threading
import time
from collections import defaultdict, deque


class LocationStore:
    def __init__(self, keep: int = 50):
        self._lock = threading.Lock()
        self._pos = defaultdict(lambda: deque(maxlen=keep))

    def add(self, user_id: int, lat: float, lng: float, accuracy: float = None, ts: float = None):
        with self._lock:
            self._pos[user_id].append({"lat": lat, "lng": lng, "accuracy": accuracy,
                                       "ts": ts or time.time()})

    def latest(self, user_id: int):
        with self._lock:
            return self._pos[user_id][-1] if self._pos[user_id] else None

    def recent(self, user_id: int, n: int = 10):
        with self._lock:
            return list(self._pos[user_id])[-n:]
