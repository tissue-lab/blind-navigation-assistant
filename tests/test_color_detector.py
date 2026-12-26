import io
import unittest

from PIL import Image, ImageDraw

from services.color_detector import detect, detect_image
from services.path_alignment import PathGeometryEstimator
from services.vision_observer import VisionObserver

W, H = 640, 480
YELLOW = (240, 200, 20)


def make_image(cx=None, half=40, color=YELLOW, noise=False):
    img = Image.new("RGB", (W, H), (110, 110, 115))          # grey pavement
    d = ImageDraw.Draw(img)
    if cx is not None:
        d.rectangle([cx - half, int(0.45 * H), cx + half, H - 1], fill=color)
    if noise:
        d.rectangle([5, 5, 30, 25], fill=YELLOW)             # small yellow sign, far field
    return img


def png(img):
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


class ColorDetectorTests(unittest.TestCase):
    def offset_for(self, cx):
        boxes, w, h = detect_image(make_image(cx))
        self.assertEqual(len(boxes), 1, f"expected a detection for cx={cx}")
        return PathGeometryEstimator().estimate(boxes, w, h).offset

    def test_centered_band(self):
        self.assertAlmostEqual(self.offset_for(320), 0.0, delta=0.03)

    def test_band_on_right_is_positive(self):
        self.assertAlmostEqual(self.offset_for(448), 0.2, delta=0.03)

    def test_band_on_left_is_negative(self):
        self.assertAlmostEqual(self.offset_for(192), -0.2, delta=0.03)

    def test_no_yellow_means_no_detection(self):
        self.assertEqual(detect_image(make_image(None))[0], [])

    def test_grey_band_is_not_paving(self):
        self.assertEqual(detect_image(make_image(320, color=(150, 150, 150)))[0], [])

    def test_small_far_field_yellow_is_ignored(self):
        self.assertEqual(detect_image(make_image(None, noise=True))[0], [])

    def test_detect_from_bytes_returns_original_size(self):
        boxes, w, h = detect(png(make_image(320)))
        self.assertEqual((w, h), (W, H))
        self.assertTrue(0 <= boxes[0][0] < boxes[0][2] <= W)

    def test_observer_falls_back_to_color_and_handles_bad_frames(self):
        obs = VisionObserver(weights="does/not/exist.pt")
        self.assertIn(obs.detector_name, ("color", "yolo"))
        if obs.detector_name == "color":
            r = obs.observe(png(make_image(448)), "s", 1)
            self.assertTrue(r["accepted"])
            self.assertTrue(r["observation"]["valid"])
            bad = obs.observe(b"not an image", "s", 2)
            self.assertFalse(bad["accepted"])
            self.assertEqual(bad["reason"], "decode_error")


if __name__ == "__main__":
    unittest.main()
