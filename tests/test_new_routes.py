import io
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from app import create_app
from routes import guidance
from services.evaluator import make_synthetic_scene
from services.obstacle_detector import ObstacleDetector
from services.vision_observer import VisionObserver
from training.prepare_dataset import split_dataset, validate_dataset


def _png_bytes(img=None):
    img = img or make_synthetic_scene(640, 480)
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


class NewRoutesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.app = create_app({
            "DATABASE_PATH": os.path.join(self.tmp, "t.db"),
            "UPLOAD_FOLDER": os.path.join(self.tmp, "uploads"),
            "TESTING": True,
            "ALLOW_YOLO_DOWNLOAD": False,
            "ALLOW_DEV_RESET_PREVIEW": True,
        })
        fake_obj = ObstacleDetector(
            custom_object_fn=lambda _img: [
                {"label": "person", "conf": 0.91, "bbox": [260, 80, 390, 450], "source": "yolo"}
            ],
            enable_heuristics=True,
        )
        guidance.set_observer(VisionObserver(weights="missing.pt", obstacle_detector=fake_obj))
        guidance.sessions.clear()
        guidance.bus._events.clear()
        self.c = self.app.test_client()

    def register_login(self, client, name, role="user"):
        client.post("/api/auth/register", json={"username": name, "password": "password123", "role": role})
        return client.post("/api/auth/login", json={"username": name, "password": "password123"})

    def test_malformed_json_is_reported_without_an_internal_error(self):
        self.register_login(self.c, "alice")
        for url, field in (("/api/auth/login", "username"), ("/api/auth/register", "email"),
                           ("/api/assistant/chat", "message"), ("/api/family/link", "relation"),
                           ("/api/family/message", "text"), ("/api/eval/feedback", "scenario")):
            with self.subTest(url=url):
                self.assertEqual(self.c.post(url, json=[1]).status_code, 400)
                self.assertEqual(self.c.post(url, json={field: 123}).status_code, 400)

    def test_local_speech_requires_auth_and_loopback(self):
        url = "/api/assistant/transcribe-local"
        self.assertEqual(self.c.post(url).status_code, 401)
        self.register_login(self.c, "alice")
        with patch("services.local_speech.POWERSHELL", "powershell.exe"):
            self.assertEqual(self.c.post(url).status_code, 415)
            self.assertEqual(self.c.post(url, data=b"invalid", content_type="audio/wav").status_code, 400)
            silence = io.BytesIO()
            with wave.open(silence, "wb") as clip:
                clip.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                clip.writeframes(bytes(3200))
            response = self.c.post(url, data=silence.getvalue(), content_type="audio/wav")
            self.assertEqual(response.status_code, 422)
            self.assertIn("signal is too low", response.get_json()["error"])
            self.assertEqual(self.c.post(url, data=b"audio", content_type="audio/wav",
                                         environ_overrides={"REMOTE_ADDR": "192.0.2.1"}).status_code, 503)
            with patch("services.local_speech.transcribe", return_value="Next step") as transcribe:
                result = self.c.post(url, data=b"test clip", content_type="audio/wav")
                self.assertEqual(result.get_json()["text"], "Next step")
                transcribe.assert_called_once_with(b"test clip")

    def test_settings_and_password_reset_flow(self):
        self.register_login(self.c, "alice")
        r = self.c.put("/api/auth/settings", json={
            "preferred_name": "Alice",
            "voice_speed": 1.25,
            "user_mode": "detailed",
            "high_contrast": True,
            "conf_threshold": 0.45,
        })
        self.assertEqual(r.status_code, 200)
        s = r.get_json()["settings"]
        self.assertEqual(s["preferred_name"], "Alice")
        self.assertEqual(s["user_mode"], "detailed")
        self.assertEqual(s["high_contrast"], 1)

        self.app.config["ALLOW_DEV_RESET_PREVIEW"] = False
        known = self.c.post("/api/auth/forgot-password", json={"username": "alice"}).get_json()
        unknown = self.c.post("/api/auth/forgot-password", json={"username": "unknown"}).get_json()
        self.assertEqual(known, unknown)
        self.app.config["ALLOW_DEV_RESET_PREVIEW"] = True

        # Password reset flow (dev preview mode)
        fp = self.c.post("/api/auth/forgot-password", json={"username": "alice"}).get_json()
        tok = fp["dev_reset_token"]
        rp = self.c.post("/api/auth/reset-password", json={"token": tok, "new_password": "newpassword123"})
        self.assertEqual(rp.status_code, 200)
        self.assertEqual(self.c.post("/api/auth/reset-password", json={"token": tok, "new_password": "another123"}).status_code, 400)
        self.assertEqual(self.c.post("/api/auth/login", json={"username": "alice", "password": "password123"}).status_code, 401)
        self.assertEqual(self.c.post("/api/auth/login", json={"username": "alice", "password": "newpassword123"}).status_code, 200)

    def test_vision_analyze_and_live_detect_frame(self):
        self.register_login(self.c, "alice")
        st = self.c.get("/api/vision/status")
        self.assertEqual(st.status_code, 200)

        r = self.c.post(
            "/api/vision/analyze-image",
            data={"image": (io.BytesIO(_png_bytes()), "scene.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["annotated_image"].startswith("data:image/jpeg;base64,"))
        self.assertTrue(any(d["label"] == "person" for d in data["detections"]))
        self.assertIn("person", data["summary"])

        # Live frames with detect_objects=1 & annotate=1: near object stabilizes on frame 2 and emits obstacle_warning
        self.c.post("/api/navigation/start", json={"steps": [{"instruction": "Walk", "kind": "arrive", "start": [12.97, 77.59], "end": [12.98, 77.59]}]})
        fr1 = self.c.post(
            "/api/navigation/frame",
            data={
                "frame": (io.BytesIO(_png_bytes()), "f.png"),
                "seq": "1",
                "detect_objects": "1",
                "annotate": "1",
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(fr1.status_code, 200)
        self.assertTrue(fr1.get_json()["accepted"])
        self.assertIn("annotated_image", fr1.get_json())
        # Second consistent frame confirms the near obstacle
        fr2 = self.c.post(
            "/api/navigation/frame",
            data={
                "frame": (io.BytesIO(_png_bytes()), "f.png"),
                "seq": "2",
                "detect_objects": "1",
                "annotate": "1",
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(fr2.status_code, 200)
        ev_types = [e["type"] for e in self.c.get("/api/navigation/events").get_json()["events"]]
        self.assertIn("obstacle_warning", ev_types)

        # Low-latency path: annotate=0 omits base64 image and returns ID-stamped alerts matching /events
        guidance.alert_engine.reset_user(self.c.get("/api/auth/me").get_json()["id"])
        fr3 = self.c.post(
            "/api/navigation/frame",
            data={
                "frame": (io.BytesIO(_png_bytes()), "f.png"),
                "seq": "3",
                "detect_objects": "1",
                "annotate": "0",
                "imgsz": "320",
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(fr3.status_code, 200)
        j3 = fr3.get_json()
        self.assertNotIn("annotated_image", j3)
        self.assertTrue(j3.get("alerts"))
        self.assertIn("id", j3["alerts"][0])
        bus_ids = {e["id"] for e in self.c.get("/api/navigation/events").get_json()["events"]}
        self.assertIn(j3["alerts"][0]["id"], bus_ids)

        # Assistant "What's ahead?" uses latest snapshot
        chat = self.c.post("/api/assistant/chat", json={"message": "What's ahead?"}).get_json()
        self.assertEqual(chat["agent"], "scene")
        self.assertIn("person", chat["reply"])

    def test_family_linking_location_and_p3_messages(self):
        user_c = self.app.test_client()
        fam_c = self.app.test_client()
        stranger_c = self.app.test_client()
        self.register_login(user_c, "rahul", "user")
        self.register_login(fam_c, "priya", "family")
        self.register_login(stranger_c, "stranger", "family")

        user_id = user_c.get("/api/auth/me").get_json()["id"]
        user_c.post("/api/navigation/position", json={"lat": 12.9716, "lng": 77.5946, "accuracy": 10})

        # Unlinked stranger cannot view location
        self.assertEqual(stranger_c.get(f"/api/family/location/{user_id}").status_code, 403)

        # Sharing only starts after the recipient accepts the request.
        self.assertEqual(fam_c.post("/api/family/link", json={"username": "rahul", "relation": "sister"}).status_code, 201)
        family_id = fam_c.get("/api/auth/me").get_json()["id"]
        pending = fam_c.get("/api/family/links").get_json()["links"][0]
        self.assertEqual(pending["status"], "pending")
        self.assertIsNone(pending["latest_location"])
        self.assertEqual(fam_c.get(f"/api/family/location/{user_id}").status_code, 403)
        self.assertEqual(fam_c.post(f"/api/family/link/{user_id}/accept").status_code, 404)
        self.assertEqual(fam_c.post("/api/family/message", json={"recipient_id": user_id, "text": "Hello"}).status_code, 403)
        self.assertEqual(user_c.post(f"/api/family/link/{family_id}/accept").status_code, 200)
        loc = fam_c.get(f"/api/family/location/{user_id}").get_json()
        self.assertAlmostEqual(loc["latest"]["lat"], 12.9716, places=4)

        sent = fam_c.post("/api/family/message", json={"recipient_id": user_id, "text": "Stay on the footpath"})
        self.assertEqual(sent.status_code, 201)
        evs = user_c.get("/api/navigation/events").get_json()["events"]
        self.assertTrue(any(e["priority"] == 3 and "footpath" in e["text"] for e in evs))
        self.assertEqual(user_c.delete(f"/api/family/link/{family_id}").status_code, 200)
        self.assertEqual(fam_c.get(f"/api/family/location/{user_id}").status_code, 403)

    def test_evaluation_and_usability_endpoints(self):
        self.register_login(self.c, "alice")
        r = self.c.post("/api/eval/run")
        self.assertEqual(r.status_code, 201)
        self.assertIn("normal", r.get_json()["metrics"]["conditions"])
        self.assertEqual(len(self.c.get("/api/eval/runs").get_json()["runs"]), 1)

        cl = self.c.get("/api/eval/checklist").get_json()["checklist"]
        self.assertGreaterEqual(len(cl), 8)

        fb = self.c.post("/api/eval/feedback", json={
            "scenario": "Corridor walk",
            "lighting": "low_light",
            "clarity_rating": 5,
            "latency_rating": 4,
            "safety_rating": 4,
            "false_alert_count": 1,
            "notes": "Clear prompts",
        })
        self.assertEqual(fb.status_code, 201)
        summary = self.c.get("/api/eval/feedback").get_json()["summary"]
        self.assertEqual(summary["count"], 1)
        self.assertEqual(summary["avg_clarity"], 5.0)

    def test_prepare_dataset_split_and_validate(self):
        raw_i = Path(self.tmp) / "raw_images"
        raw_l = Path(self.tmp) / "raw_labels"
        out_d = Path(self.tmp) / "ds"
        raw_i.mkdir(); raw_l.mkdir()
        img = make_synthetic_scene(64, 48)
        for i in range(5):
            img.save(raw_i / f"img_{i}.png")
            (raw_l / f"img_{i}.txt").write_text("0 0.5 0.5 0.2 0.4\n", encoding="utf-8")
        counts = split_dataset(str(raw_i), str(raw_l), str(out_d))
        self.assertEqual(sum(counts.values()), 5)
        rep = validate_dataset(str(out_d), "training/data.yaml")
        self.assertEqual(rep["error_count"], 0)
        self.assertEqual(rep["class_distribution"]["person"], 5)


if __name__ == "__main__":
    unittest.main()
