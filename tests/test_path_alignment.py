import unittest

from services.path_alignment import PathGeometryEstimator, classify_offset

W, H = 640, 480


def box(cx, conf=0.9, y1=0.55, y2=0.88, half=0.05):
    return [(cx - half) * W, y1 * H, (cx + half) * W, y2 * H, conf]


class PathAlignmentTests(unittest.TestCase):
    def test_centered(self):
        o = PathGeometryEstimator().estimate([box(0.5)], W, H)
        self.assertTrue(o.valid)
        self.assertAlmostEqual(o.offset, 0.0, places=3)
        self.assertEqual(o.state, "centered")

    def test_right_is_positive(self):
        o = PathGeometryEstimator().estimate([box(0.7)], W, H)
        self.assertAlmostEqual(o.offset, 0.2, places=3)
        self.assertEqual(o.state, "correct")

    def test_left_is_negative_and_severe(self):
        o = PathGeometryEstimator().estimate([box(0.2)], W, H)
        self.assertLess(o.offset, 0)
        self.assertEqual(o.state, "severe")

    def test_low_confidence_ignored(self):
        self.assertFalse(PathGeometryEstimator().estimate([box(0.5, conf=0.2)], W, H).valid)

    def test_far_field_box_ignored(self):
        far = [100, 0.0, 200, 0.3 * H, 0.95]
        self.assertFalse(PathGeometryEstimator().estimate([far], W, H).valid)

    def test_prefers_near_field_row_crossing(self):
        good = box(0.6, conf=0.8)
        bad = box(0.2, conf=0.9, y1=0.82, y2=0.89)  # doesn't cross row 0.70H
        o = PathGeometryEstimator().estimate([bad, good], W, H)
        self.assertAlmostEqual(o.offset, 0.1, places=2)

    def test_streams_are_isolated(self):
        e = PathGeometryEstimator()
        e.estimate([box(0.7)], W, H, "a")
        o = e.estimate([box(0.5)], W, H, "b")
        self.assertEqual(len(o.history), 1)

    def test_history_capped(self):
        e = PathGeometryEstimator()
        for _ in range(9):
            o = e.estimate([box(0.5)], W, H)
        self.assertEqual(len(o.history), 5)

    def test_classify_bands(self):
        self.assertEqual(classify_offset(0.09), "drift")
        self.assertEqual(classify_offset(-0.12), "correct")


if __name__ == "__main__":
    unittest.main()
