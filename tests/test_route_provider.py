import unittest

from services import route_provider as rp

OSRM = {
    "code": "Ok",
    "routes": [{
        "distance": 410.0, "duration": 300.0,
        "legs": [{"steps": [
            {"distance": 120.0, "name": "MG Road", "maneuver": {"type": "depart", "location": [77.5946, 12.9716]}},
            {"distance": 200.0, "name": "Church Street", "maneuver": {"type": "turn", "modifier": "left", "location": [77.5946, 12.9727]}},
            {"distance": 90.0, "name": "", "maneuver": {"type": "turn", "modifier": "slight right", "location": [77.5928, 12.9727]}},
            {"distance": 0.0, "name": "", "maneuver": {"type": "arrive", "location": [77.5921, 12.9731]}},
        ]}],
    }],
}


class RouteProviderTests(unittest.TestCase):
    def test_steps_conversion(self):
        steps = rp.osrm_to_steps(OSRM["routes"][0])
        self.assertEqual(len(steps), 3)
        # step 0 ends where the next maneuver (turn left) happens
        self.assertEqual(steps[0]["kind"], "left")
        self.assertEqual(steps[0]["end"], steps[1]["start"])
        self.assertEqual(steps[0]["start"], [12.9716, 77.5946])   # lat, lng order
        self.assertIn("MG Road", steps[0]["instruction"])
        self.assertIn("120 meters", steps[0]["instruction"])
        self.assertEqual(steps[1]["kind"], "right")
        self.assertIn("Turn left onto Church Street", steps[1]["instruction"])
        self.assertEqual(steps[2]["kind"], "arrive")
        self.assertIn("slightly right", steps[2]["instruction"])

    def test_steps_work_with_navigation_manager(self):
        from services.navigation import NavigationManager
        nav = NavigationManager(rp.osrm_to_steps(OSRM["routes"][0]))
        self.assertEqual(nav.start()[0]["type"], "route_start")

    def test_walking_route_builds_url_and_returns_summary(self):
        seen = {}

        def fake(url):
            seen["url"] = url
            return OSRM

        res = rp.walking_route((12.9716, 77.5946), (12.9731, 77.5921), fetch=fake)
        self.assertIn("77.5946,12.9716;77.5921,12.9731", seen["url"])   # lng,lat order for OSRM
        self.assertEqual(res["distance_m"], 410)
        self.assertEqual(len(res["steps"]), 3)

    def test_no_route(self):
        with self.assertRaises(rp.RouteError):
            rp.walking_route((0, 0), (1, 1), fetch=lambda u: {"code": "NoRoute", "routes": []})

    def test_geocode(self):
        lat, lng, label = rp.geocode("Cubbon Park", near=(12.97, 77.59),
                                     fetch=lambda u: [{"lat": "12.9763", "lon": "77.5929", "display_name": "Cubbon Park, Bengaluru"}])
        self.assertAlmostEqual(lat, 12.9763)
        self.assertEqual(label, "Cubbon Park, Bengaluru")

    def test_geocode_not_found(self):
        with self.assertRaises(rp.RouteError):
            rp.geocode("zzzzzz", fetch=lambda u: [])


if __name__ == "__main__":
    unittest.main()
