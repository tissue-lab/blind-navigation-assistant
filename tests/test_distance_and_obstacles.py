import io
import unittest

from PIL import Image, ImageDraw, ImageFilter

from services.distance_estimator import (
    calibrate_focal_length,
    classify_proximity,
    classify_zone,
    estimate_distance,
)
from services.evaluator import apply_condition, evaluate_lighting_suite, make_synthetic_scene, match_predictions_to_gt
from services.hazard_detector import detect_hazards_image
from services.image_annotator import annotate_image, annotate_image_bytes
from services.obstacle_detector import (
    DetectionStabilizer,
    ObstacleDetector,
    assess_frame_quality,
    suppress_duplicates,
)


class DistanceAndZoneTests(unittest.TestCase):
    def test_zone_thirds(self):
        self.assertEqual(classify_zone(50, 640), "left")
        self.assertEqual(classify_zone(320, 640), "centre")
        self.assertEqual(classify_zone(590, 640), "right")

    def test_pinhole_distance_person(self):
        # Tall bounding box (~380 px in 480 px image) -> close person (~2.4 m)
        dist_close, method = estimate_distance("person", (220, 50, 420, 430), 480)
        dist_far, _ = estimate_distance("person", (300, 150, 340, 270), 480)
        self.assertEqual(method, "pinhole")
        self.assertLess(dist_close, dist_far)
        self.assertEqual(classify_proximity(1.2), "very_close")
        self.assertEqual(classify_proximity(2.5), "near")
        self.assertEqual(classify_proximity(5.0), "medium")
        self.assertEqual(classify_proximity(9.0), "far")

    def test_ground_plane_hazard_distance(self):
        near_d, method = estimate_distance("pothole", (200, 390, 350, 450), 480)
        far_d, _ = estimate_distance("pothole", (200, 250, 350, 280), 480)
        self.assertEqual(method, "ground_plane")
        self.assertLess(near_d, far_d)

    def test_focal_calibration(self):
        f = calibrate_focal_length(known_height_m=1.7, known_distance_m=2.0, bbox_height_px=476.0)
        self.assertAlmostEqual(f, 560.0, places=2)


class QualityAndStabilizationTests(unittest.TestCase):
    def test_quality_flags_occluded_dark_glare_blur(self):
        flat = Image.new("RGB", (320, 240), (15, 15, 15))
        self.assertEqual(assess_frame_quality(flat)["status"], "occluded")

        scene = make_synthetic_scene(320, 240)
        self.assertEqual(assess_frame_quality(apply_condition(scene, "very_dark"))["status"], "very_dark")
        self.assertEqual(assess_frame_quality(apply_condition(scene, "bright_glare"))["status"], "glare")
        self.assertIn("blurry", assess_frame_quality(scene.filter(ImageFilter.GaussianBlur(radius=6)))["issues"])

    def test_nms_prefers_yolo_over_heuristic(self):
        dets = [
            {"label": "pothole", "conf": 0.60, "bbox": [100, 300, 200, 380], "source": "heuristic"},
            {"label": "pothole", "conf": 0.55, "bbox": [102, 302, 198, 378], "source": "yolo"},
            {"label": "chair", "conf": 0.80, "bbox": [300, 200, 420, 400], "source": "yolo"},
        ]
        out = suppress_duplicates(dets)
        self.assertEqual(len(out), 2)
        potholes = [d for d in out if d["label"] == "pothole"]
        self.assertEqual(potholes[0]["source"], "yolo")

    def test_stabilizer_confirms_after_two_frames_and_bypasses_urgent_yolo(self):
        stab = DetectionStabilizer(window=4, min_hits=2)
        far_person = [{"label": "chair", "zone": "left", "proximity": "near", "conf": 0.7, "source": "yolo"}]
        self.assertEqual(stab.update("s1", far_person), [])
        self.assertEqual(len(stab.update("s1", far_person)), 1)

        urgent = [{"label": "person", "zone": "centre", "proximity": "very_close", "conf": 0.85, "source": "yolo"}]
        self.assertEqual(len(stab.update("s2", urgent)), 1)


class HazardAndAnnotationTests(unittest.TestCase):
    def test_synthetic_scene_triggers_tactile_and_curb_heuristics(self):
        scene = make_synthetic_scene(640, 480)
        dets, w, h = detect_hazards_image(scene)
        self.assertEqual((w, h), (640, 480))
        labels = {d["label"] for d in dets}
        self.assertIn("tactile_paving", labels)
        self.assertIn("curb", labels)

    def test_obstacle_detector_custom_fn_and_annotator(self):
        def fake_obj(_img):
            return [{
                "label": "person", "conf": 0.94, "bbox": [240, 60, 400, 450], "source": "yolo"
            }]

        det = ObstacleDetector(custom_object_fn=fake_obj, enable_heuristics=True)
        res = det.detect_image(make_synthetic_scene(640, 480))
        persons = [d for d in res["detections"] if d["label"] == "person"]
        self.assertEqual(len(persons), 1)
        self.assertEqual(persons[0]["zone"], "centre")
        self.assertGreater(persons[0]["distance_m"], 0.3)

        ann = annotate_image(make_synthetic_scene(640, 480), res["detections"], quality=res["quality"], banner_text="test")
        self.assertEqual(ann.size, (640, 480))
        buf = io.BytesIO()
        make_synthetic_scene(320, 240).save(buf, "PNG")
        jpeg_bytes = annotate_image_bytes(buf.getvalue(), res["detections"])
        self.assertTrue(jpeg_bytes.startswith(b"\xff\xd8"))

    def test_evaluator_and_gt_matching(self):
        det = ObstacleDetector(object_weights="missing.pt", enable_heuristics=True, allow_download=False)
        report = evaluate_lighting_suite(det)
        self.assertIn("normal", report["conditions"])
        self.assertIn("very_dark", report["conditions"])
        self.assertEqual(report["conditions"]["very_dark"]["quality_statuses"], ["very_dark"])

        preds = [{"label": "person", "conf": 0.9, "bbox": [10, 10, 100, 200]}]
        gts = [{"label": "person", "bbox": [12, 12, 102, 202]}]
        tp, fp, fn, ious = match_predictions_to_gt(preds, gts)
        self.assertEqual((tp, fp, fn), (1, 0, 0))
        self.assertGreater(ious[0], 0.8)


if __name__ == "__main__":
    unittest.main()
