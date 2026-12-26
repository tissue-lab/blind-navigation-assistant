import unittest

from services.navigation import NavigationManager

STEPS = [
    {"instruction": "Walk straight", "kind": "left", "start": [31.2300, 121.4700], "end": [31.2309, 121.4700]},
    {"instruction": "Turn left", "kind": "straight", "start": [31.2309, 121.4700], "end": [31.2309, 121.4691]},
]


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def obs(offset):
    return {"valid": True, "offset": offset, "confidence": 0.9}


NONE = {"valid": False, "offset": None}


def types(events):
    return [e["type"] for e in events]


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.nav = NavigationManager(STEPS, clock=self.clock)

    def feed(self, offsets):
        out = []
        for o in offsets:
            out += self.nav.update_alignment(obs(o) if o is not None else NONE)
        return out

    def test_start_event(self):
        self.assertEqual(types(self.nav.start()), ["route_start"])

    def test_advisories_fire_once_in_order(self):
        ev = self.nav.update_position(31.2300, 121.4700)   # ~100 m out
        self.assertEqual(ev, [])
        ev = self.nav.update_position(31.23049, 121.4700)  # ~50 m
        self.assertEqual(types(ev), ["route_advisory"])
        self.assertIn("50", ev[0]["text"])
        self.assertEqual(self.nav.update_position(31.23051, 121.4700), [])
        ev = self.nav.update_position(31.23078, 121.4700)  # ~12 m
        self.assertIn("15", ev[0]["text"])

    def test_step_advance_bumps_context(self):
        v = self.nav.context_version
        first = self.nav.update_position(31.23088, 121.4700)
        self.assertNotIn("step_advance", types(first))        # needs 2 fixes
        ev = self.nav.update_position(31.23088, 121.4700)
        self.assertEqual(types(ev), ["step_advance"])
        self.assertGreater(self.nav.context_version, v)
        self.assertEqual(self.nav.step_index, 1)

    def test_arrival(self):
        self.nav.step_index = 1
        self.assertEqual(self.nav.update_position(31.2309, 121.46915), [])   # needs 2 fixes
        ev = self.nav.update_position(31.2309, 121.46915)
        self.assertEqual(types(ev), ["arrived"])
        self.assertEqual(self.nav.update_position(31.2309, 121.4691), [])

    def test_deviation_is_safety_priority_once(self):
        first = self.nav.update_position(31.2305, 121.4710)  # ~95 m east of the segment
        self.assertNotIn("route_deviation", types(first))     # one bad fix is not enough
        ev = self.nav.update_position(31.2305, 121.4710)
        dev = [e for e in ev if e["type"] == "route_deviation"]
        self.assertEqual(len(dev), 1)
        self.assertEqual(dev[0]["priority"], 0)
        ev2 = self.nav.update_position(31.2305, 121.4711)
        self.assertNotIn("route_deviation", types(ev2))

    def test_weak_gps_is_ignored_and_announced_once(self):
        ev = self.nav.update_position(31.23088, 121.4700, accuracy=120)
        self.assertEqual(types(ev), ["gps_weak"])
        self.assertEqual(self.nav.update_position(31.23088, 121.4700, accuracy=120), [])
        self.assertIsNone(self.nav.position)
        self.assertEqual(self.nav.step_index, 0)

    def test_weak_fix_does_not_count_toward_confirmation(self):
        self.nav.update_position(31.23088, 121.4700, accuracy=5)
        self.nav.update_position(31.23088, 121.4700, accuracy=120)      # ignored
        self.assertEqual(self.nav.step_index, 0)
        self.nav.update_position(31.23088, 121.4700, accuracy=5)
        self.assertEqual(self.nav.step_index, 1)

    def test_isolated_jump_does_not_advance(self):
        self.nav.update_position(31.23088, 121.4700)   # one fix near the turn
        self.nav.update_position(31.2301, 121.4700)    # next fix far away again
        self.nav.update_position(31.23088, 121.4700)
        self.assertEqual(self.nav.step_index, 0)

    def test_poor_accuracy_widens_deviation_threshold(self):
        # ~60 m off route with 45 m accuracy is within the noise, so no deviation alert
        self.nav.update_position(31.2305, 121.47055, accuracy=45)
        ev = self.nav.update_position(31.2305, 121.47055, accuracy=45)
        self.assertNotIn("route_deviation", types(ev))

    def test_no_correction_for_single_frame(self):
        self.assertEqual(self.feed([0.2]), [])

    def test_correction_after_consistent_frames(self):
        ev = self.feed([0.15, 0.16, 0.15])
        self.assertEqual(types(ev), ["alignment_correction"])
        self.assertIn("right", ev[0]["text"])
        self.assertEqual(ev[0]["priority"], 1)
        self.assertEqual(ev[0]["ttl"], 3.0)

    def test_left_correction_text(self):
        ev = self.feed([-0.15, -0.14, -0.16])
        self.assertIn("left", ev[0]["text"])

    def test_severe_correction(self):
        ev = self.feed([0.25, 0.25, 0.26])
        self.assertTrue(ev[0]["severe"])
        self.assertIn("Stop", ev[0]["text"])

    def test_no_repeat_inside_interval_then_repeats(self):
        self.feed([0.15, 0.15, 0.15])
        self.assertEqual(self.feed([0.15, 0.15, 0.15]), [])
        self.clock.t += 10.5
        self.assertEqual(types(self.feed([0.15])), ["alignment_correction"])

    def test_recovery_gives_positive_feedback_with_cooldown(self):
        self.feed([0.15, 0.15, 0.15])
        ev = self.feed([0.0, 0.0, 0.0])
        self.assertEqual(types(ev), ["alignment_recovered"])
        # second episode within 20 s: closes silently
        self.feed([0.15, 0.15, 0.15])
        self.assertEqual(self.feed([0.0, 0.0, 0.0]), [])
        self.clock.t += 21
        self.feed([0.15, 0.15, 0.15])
        self.assertEqual(types(self.feed([0.0, 0.0, 0.0])), ["alignment_recovered"])

    def test_alignment_suppressed_near_turn(self):
        self.nav.update_position(31.23081, 121.4700)  # ~10 m from the turn point (inside 12 m)
        self.assertEqual(self.nav.step_index, 0)
        self.assertEqual(self.feed([0.2, 0.2, 0.2, 0.2]), [])

    def test_paving_lost_once(self):
        ev = self.feed([None] * 6)
        self.assertEqual(types(ev), ["paving_lost"])
        self.assertEqual(self.feed([None] * 6), [])

    def test_inactive_after_stop(self):
        self.nav.stop()
        self.assertEqual(self.feed([0.2, 0.2, 0.2]), [])


if __name__ == "__main__":
    unittest.main()
