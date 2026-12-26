import os
import tempfile
import unittest

from models import database as db
from services import assistant
from services.navigation import NavigationManager
from services.voice_guidance import (
    ObstacleAlertEngine,
    P_ASSISTANT,
    P_ROUTE,
    P_SAFETY,
    format_obstacle_alert,
    summarize_scene,
)


class Clock:
    t = 5000.0

    def __call__(self):
        return self.t


class VoiceGuidanceTests(unittest.TestCase):
    def test_priority_and_modes(self):
        close_center = {"label": "person", "zone": "centre", "distance_m": 1.1, "proximity": "very_close", "conf": 0.92, "source": "yolo", "category": "object"}
        text_std, prio, _ = format_obstacle_alert(close_center, "standard")
        self.assertEqual(prio, P_SAFETY)
        self.assertIn("Danger", text_std)
        self.assertIn("ahead", text_std)

        text_concise, _, _ = format_obstacle_alert(close_center, "concise")
        self.assertIn("Stop", text_concise)
        text_det, _, _ = format_obstacle_alert(close_center, "detailed")
        self.assertIn("92 percent", text_det)

        near_right = {"label": "chair", "zone": "right", "distance_m": 2.4, "proximity": "near", "conf": 0.85, "source": "yolo", "category": "object"}
        self.assertEqual(format_obstacle_alert(near_right)[1], P_ROUTE)

        med_left = {"label": "bag", "zone": "left", "distance_m": 4.2, "proximity": "medium", "conf": 0.70, "source": "yolo", "category": "object"}
        self.assertEqual(format_obstacle_alert(med_left)[1], P_ASSISTANT)

    def test_cooldown_and_escalation(self):
        clk = Clock()
        eng = ObstacleAlertEngine(clock=clk)
        far_ish = [{"label": "person", "zone": "centre", "distance_m": 4.0, "proximity": "medium", "conf": 0.8, "source": "yolo"}]
        self.assertEqual(len(eng.build_events(1, far_ish)), 1)
        # Same object inside cooldown -> suppressed
        self.assertEqual(eng.build_events(1, far_ish), [])
        # Escalates to very_close -> bypasses cooldown immediately
        very_close = [{"label": "person", "zone": "centre", "distance_m": 1.1, "proximity": "very_close", "conf": 0.9, "source": "yolo"}]
        ev = eng.build_events(1, very_close)
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["priority"], P_SAFETY)

    def test_scene_summary(self):
        dets = [
            {"label": "person", "zone": "centre", "distance_m": 1.8, "proximity": "near", "conf": 0.9, "source": "yolo"},
            {"label": "chair", "zone": "left", "distance_m": 3.2, "proximity": "medium", "conf": 0.75, "source": "yolo"},
        ]
        summary = summarize_scene(dets, alignment_obs={"valid": True, "offset": 0.02}, quality={"warning": None})
        self.assertIn("person ahead", summary)
        self.assertIn("chair on your left", summary)
        self.assertIn("centered", summary)


class AssistantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        db.configure(os.path.join(self.tmp, "a.db"))
        db.init_db()
        self.uid = db.create_user("alex", "hash", role="user")
        self.fid = db.create_user("mom", "hash", role="family")
        db.link_family(self.uid, self.fid, relation="parent")

    def test_intent_routing_and_agents(self):
        self.assertEqual(assistant.route_intent("What's ahead of me?"), "scene")
        self.assertEqual(assistant.route_intent("Speak slower please"), "settings")
        self.assertEqual(assistant.route_intent("Where am I right now?"), "map")
        self.assertEqual(assistant.route_intent("Message family I reached safely"), "family")

        r1 = assistant.handle_message(self.uid, "Speak slower and switch to concise mode")
        self.assertEqual(r1["agent"], "settings")
        s = db.get_settings(self.uid)
        self.assertLess(s["voice_speed"], 1.0)
        self.assertEqual(s["user_mode"], "concise")

        snap = {"detections": [{"label": "chair", "zone": "left", "distance_m": 2.0, "proximity": "near", "conf": 0.85, "source": "yolo"}]}
        r2 = assistant.handle_message(self.uid, "What's ahead?", snapshot=snap)
        self.assertEqual(r2["agent"], "scene")
        self.assertIn("chair", r2["reply"])

        nav = NavigationManager([{"instruction": "Walk straight 50 meters", "kind": "arrive", "start": [12.97, 77.59], "end": [12.9705, 77.59]}])
        r3 = assistant.handle_message(self.uid, "Where am I?", nav_mgr=nav, latest_loc={"lat": 12.97, "lng": 77.59, "accuracy": 8})
        self.assertEqual(r3["agent"], "map")
        self.assertIn("12.97000", r3["reply"])

        pushed = []
        r4 = assistant.handle_message(self.uid, "Message family I arrived safely", publish_fn=lambda pid, ev: pushed.append((pid, ev)))
        self.assertEqual(r4["agent"], "family")
        self.assertEqual(len(pushed), 1)
        self.assertEqual(pushed[0][1]["priority"], 3)


if __name__ == "__main__":
    unittest.main()
