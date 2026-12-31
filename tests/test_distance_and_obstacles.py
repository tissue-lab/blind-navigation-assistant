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
        # Uncropped standing person (~384 px tall, narrow full-body width) at 2.0 m in 640x480
        dist_close, method = estimate_distance("person", (265, 45, 375, 429), 480, image_width=640)
        dist_far, _ = estimate_distance("person", (291, 140, 349, 332), 480, image_width=640)
        self.assertEqual(method, "pinhole")
        self.assertAlmostEqual(dist_close, 2.0, delta=0.2)
        self.assertAlmostEqual(dist_far, 4.0, delta=0.3)
        self.assertLess(dist_close, dist_far)
        self.assertEqual(classify_proximity(1.2), "very_close")
        self.assertEqual(classify_proximity(2.5), "near")
        self.assertEqual(classify_proximity(5.0), "medium")
        self.assertEqual(classify_proximity(9.0), "far")

    def test_seated_and_cropped_person_not_overestimated(self):
        # Seated person at laptop ~0.7 m away: head+shoulders touch bottom edge, w=300, h=329
        d_seated, method = estimate_distance("person", (180, 150, 480, 479), 480, image_width=640)
        self.assertEqual(method, "pinhole_width")
        self.assertLess(d_seated, 0.9)
        self.assertEqual(classify_proximity(d_seated), "very_close")

        # Standing person filling full frame height (top + bottom cropped) -> very_close, NOT >1.9m
        d_full, _ = estimate_distance("person", (205, 0, 435, 480), 480, image_width=640)
        self.assertLess(d_full, 1.1)

        # Very close person touching all 4 edges -> <= 0.55m
        d_lens, _ = estimate_distance("person", (0, 0, 640, 480), 480, image_width=640)
        self.assertLessEqual(d_lens, 0.55)

        # Seated person behind desk (not touching bottom edge, squat aspect h/w < 1.9)
        d_desk, m_desk = estimate_distance("person", (230, 120, 410, 340), 480, image_width=640)
        self.assertEqual(m_desk, "pinhole_width")
        self.assertLess(d_desk, 1.5)

    def test_aspect_ratio_and_hfov_consistency(self):
        # Same physical standing person occupying same fraction of 640-wide frame: 4:3 vs 16:9
        d_43, _ = estimate_distance("person", (270, 50, 370, 434), 480, image_width=640, hfov_deg=70.0)
        d_169, _ = estimate_distance("person", (270, 15, 370, 399), 420, image_width=640, hfov_deg=70.0)
        self.assertAlmostEqual(d_43, d_169, delta=0.05)
        # Raising HFOV lowers estimated distance
        d_wide, _ = estimate_distance("person", (270, 50, 370, 434), 480, image_width=640, hfov_deg=85.0)
        self.assertLess(d_wide, d_43)

    def test_side_view_car_skips_front_width_fallback(self):
        # Wide side-profile car cropped slightly at bottom should use height, not narrow front width
        d_car, method = estimate_distance("car", (40, 240, 600, 470), 480, image_width=640)
        self.assertEqual(method, "pinhole")
        self.assertGreater(d_car, 2.0)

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

        # Moving a held bottle across zone thirds stays confirmed by label
        stab.update("s3", [{"label": "bottle", "zone": "left", "proximity": "near", "conf": 0.35, "source": "yolo"}])
        moved = stab.update("s3", [{"label": "bottle", "zone": "centre", "proximity": "near", "conf": 0.36, "source": "yolo"}])
        self.assertEqual(len(moved), 1)

    def test_bottle_threshold_and_slider_respected(self):
        from services.obstacle_detector import filter_detections
        bottle_32 = [{"label": "bottle", "conf": 0.32, "bbox": [100, 100, 150, 260], "source": "yolo"}]
        self.assertEqual(len(filter_detections(bottle_32, 640, 480, conf_threshold=0.35)), 1)
        bottle_22 = [{"label": "bottle", "conf": 0.22, "bbox": [100, 100, 150, 260], "source": "yolo"}]
        self.assertEqual(len(filter_detections(bottle_22, 640, 480, conf_threshold=0.20)), 1)
        self.assertEqual(len(filter_detections(bottle_22, 640, 480, conf_threshold=0.35)), 0)


class HazardAndAnnotationTests(unittest.TestCase):
    def test_synthetic_scene_triggers_tactile_and_curb_heuristics(self):
        scene = make_synthetic_scene(640, 480)
        dets, w, h = detect_hazards_image(scene)
        self.assertEqual((w, h), (640, 480))
        labels = {d["label"] for d in dets}
        self.assertIn("tactile_paving", labels)
        self.assertIn("curb", labels)
        self.assertNotIn("stairs", labels)

    def test_stairs_heuristic_detects_regular_steps_and_suppresses_curb(self):
        # Synthetic staircase: 5 evenly spaced contrasting horizontal steps spanning center width
        img = Image.new("RGB", (640, 480), (190, 195, 200))
        d = ImageDraw.Draw(img)
        for i in range(5):
            y_top = 190 + i * 48
            d.rectangle([100, y_top, 540, y_top + 22], fill=(215, 212, 205))  # tread
            d.rectangle([100, y_top + 22, 540, y_top + 48], fill=(95, 95, 102))  # riser
        dets, _, _ = detect_hazards_image(img, include_tactile=False, include_pothole=False)
        labels = {x["label"] for x in dets}
        self.assertIn("stairs", labels)
        self.assertNotIn("curb", labels)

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
