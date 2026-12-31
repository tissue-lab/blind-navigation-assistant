import io
import os
import tempfile
import time
import unittest

from app import create_app
from routes import guidance
from services.vision_observer import VisionObserver

STEPS = [
    {"instruction": "Walk straight", "kind": "left", "start": [31.2300, 121.4700], "end": [31.2309, 121.4700]},
    {"instruction": "Turn left", "kind": "straight", "start": [31.2309, 121.4700], "end": [31.2309, 121.4691]},
]


def fake_detector_factory(state):
    def detect(_bytes):
        return [[state["cx"] * 640 - 30, 0.55 * 480, state["cx"] * 640 + 30, 0.88 * 480, 0.9]], 640, 480
    return detect


class HttpGuidanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.app = create_app({"DATABASE_PATH": os.path.join(self.tmp, "t.db"), "TESTING": True})
        self.state = {"cx": 0.5}
        guidance.set_observer(VisionObserver(detector=fake_detector_factory(self.state)))
        guidance.sessions.clear()
        self.c = self.app.test_client()

    def login(self, name="alice"):
        self.c.post("/api/auth/register", json={"username": name, "password": "secret1"})
        return self.c.post("/api/auth/login", json={"username": name, "password": "secret1"})

    def frame(self, seq, captured=None):
        data = {"frame": (io.BytesIO(b"x"), "f.jpg"), "seq": str(seq)}
        if captured is not None:
            data["captured_at"] = str(captured)
        return self.c.post("/api/navigation/frame", data=data, content_type="multipart/form-data")

    # ---- auth ----
    def test_auth_required(self):
        self.assertEqual(self.c.post("/api/navigation/start", json={"steps": STEPS}).status_code, 401)

    def test_register_login_me(self):
        self.assertEqual(self.login().status_code, 200)
        me = self.c.get("/api/auth/me").get_json()
        self.assertEqual(me["username"], "alice")
        self.assertIn("voice_speed", me["settings"])

    def test_duplicate_and_bad_login(self):
        self.login()
        self.assertEqual(self.c.post("/api/auth/register", json={"username": "alice", "password": "secret1"}).status_code, 409)
        self.assertEqual(self.c.post("/api/auth/login", json={"username": "alice", "password": "nope123"}).status_code, 401)

    # ---- navigation ----
    def test_start_validation(self):
        self.login()
        self.assertEqual(self.c.post("/api/navigation/start", json={"steps": [{"x": 1}]}).status_code, 400)
        for steps in ([None], [{**STEPS[0], "start": None}], [{**STEPS[0], "end": [100, 0]}],
                      [{**STEPS[0], "end": [float("nan"), 0]}], [{**STEPS[0], "end": ["31", "121"]}]):
            with self.subTest(steps=steps):
                self.assertEqual(self.c.post("/api/navigation/start", json={"steps": steps}).status_code, 400)

    def test_malformed_camera_and_receipt_fields(self):
        self.login()
        for fields in ({"width": "abc", "height": "480"}, {"width": "640"},
                       {"width": "-1", "height": "480"}, {"captured_at": "nan"}):
            with self.subTest(fields=fields):
                self.assertEqual(self.c.post("/api/navigation/frame", data={"seq": "1", **fields}).status_code, 400)
        for payload in ({"event_id": "bad"}, {"event_id": 1, "progress": -1}):
            with self.subTest(payload=payload):
                self.assertEqual(self.c.post("/api/navigation/receipt", json=payload).status_code, 400)

    def test_logout_ends_navigation(self):
        self.login()
        self.c.post("/api/navigation/start", json={"steps": STEPS})
        self.assertEqual(self.c.post("/api/auth/logout").status_code, 200)
        self.assertEqual(self.c.get("/api/navigation/events").status_code, 401)
        self.login()
        self.assertFalse(self.c.get("/api/navigation/events").get_json()["status"]["active"])

    def test_assistant_stop_ends_navigation(self):
        self.login()
        self.c.post("/api/navigation/start", json={"steps": STEPS})
        result = self.c.post("/api/assistant/chat", json={"message": "Stop!"}).get_json()
        self.assertEqual(result["reply"], "Navigation stopped.")
        self.assertFalse(self.c.get("/api/navigation/events").get_json()["status"]["active"])

    def test_start_publishes_event(self):
        self.login()
        self.assertEqual(self.c.post("/api/navigation/start", json={"steps": STEPS}).status_code, 201)
        ev = self.c.get("/api/navigation/events?since=0").get_json()["events"]
        self.assertEqual(ev[0]["type"], "route_start")
        later = self.c.get(f"/api/navigation/events?since={ev[0]['id']}").get_json()["events"]
        self.assertEqual(later, [])

    def test_position_validation_and_advisory(self):
        self.login()
        self.c.post("/api/navigation/start", json={"steps": STEPS})
        self.assertEqual(self.c.post("/api/navigation/position", json={"lat": 999, "lng": 0}).status_code, 400)
        self.c.post("/api/navigation/position", json={"lat": 31.23049, "lng": 121.47})
        types = [e["type"] for e in self.c.get("/api/navigation/events").get_json()["events"]]
        self.assertIn("route_advisory", types)
        self.assertIsNotNone(guidance.locations.latest(1))

    def test_frames_drive_alignment_events(self):
        self.login()
        self.c.post("/api/navigation/start", json={"steps": STEPS})
        self.state["cx"] = 0.68
        for i in range(1, 4):
            r = self.frame(i).get_json()
            self.assertTrue(r["accepted"])
        types = [e["type"] for e in self.c.get("/api/navigation/events").get_json()["events"]]
        self.assertIn("alignment_correction", types)

    def test_out_of_order_and_stale_frames_rejected(self):
        self.login()
        self.c.post("/api/navigation/start", json={"steps": STEPS})
        self.assertTrue(self.frame(5).get_json()["accepted"])
        self.assertEqual(self.frame(4).get_json()["reason"], "out_of_order")
        self.assertEqual(self.frame(6, captured=time.time() - 5).get_json()["reason"], "stale")

    def test_receipt_and_stop(self):
        self.login()
        self.c.post("/api/navigation/start", json={"steps": STEPS})
        self.assertEqual(self.c.post("/api/navigation/receipt", json={}).status_code, 400)
        self.assertEqual(self.c.post("/api/navigation/receipt", json={"event_id": 1}).status_code, 200)
        self.assertEqual(guidance.bus.get_receipt(1, 1)["status"], "played")
        self.c.post("/api/navigation/stop")
        self.assertFalse(self.c.get("/api/navigation/events").get_json()["status"]["active"])

    def test_sessions_isolated_between_users(self):
        self.login("alice")
        self.c.post("/api/navigation/start", json={"steps": STEPS})
        other = self.app.test_client()
        other.post("/api/auth/register", json={"username": "bob", "password": "secret1"})
        other.post("/api/auth/login", json={"username": "bob", "password": "secret1"})
        self.assertEqual(other.get("/api/navigation/events").get_json()["events"], [])

    def test_route_endpoint_success_and_errors(self):
        from services import route_provider as rp
        self.login()
        orig_geo, orig_route = rp.geocode, rp.walking_route
        try:
            rp.geocode = lambda q, near=None, fetch=None: (12.9731, 77.5921, "Test Place")
            rp.walking_route = lambda o, d, fetch=None: {"steps": STEPS, "distance_m": 410, "duration_s": 300}
            r = self.c.post("/api/navigation/route", json={"origin": {"lat": 12.97, "lng": 77.59}, "destination": "Test Place"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.get_json()["destination"]["label"], "Test Place")

            def boom(*a, **k):
                raise rp.RouteError("no walking route found")
            rp.walking_route = boom
            r = self.c.post("/api/navigation/route", json={"origin": {"lat": 12.97, "lng": 77.59}, "destination": "Test Place"})
            self.assertEqual(r.status_code, 502)
        finally:
            rp.geocode, rp.walking_route = orig_geo, orig_route
        self.assertEqual(self.c.post("/api/navigation/route", json={"destination": "x"}).status_code, 400)
        self.assertEqual(self.c.post("/api/navigation/route", json={"origin": {"lat": 1, "lng": 1}}).status_code, 400)

    def test_weak_gps_via_http(self):
        self.login()
        self.c.post("/api/navigation/start", json={"steps": STEPS})
        self.c.post("/api/navigation/position", json={"lat": 31.2305, "lng": 121.47, "accuracy": 200})
        types = [e["type"] for e in self.c.get("/api/navigation/events").get_json()["events"]]
        self.assertIn("gps_weak", types)

    def test_index_page(self):
        self.assertEqual(self.c.get("/").status_code, 200)


if __name__ == "__main__":
    unittest.main()
