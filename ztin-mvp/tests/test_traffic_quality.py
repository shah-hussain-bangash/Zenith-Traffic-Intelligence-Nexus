import unittest
from ztin.traffic_quality import review


def obs(key, value):
    return {"state": "ready", "values": {key: value}}


def check(sessions, prior, clicks, previous):
    return review(obs("sessions", sessions), obs("sessions", prior),
                  obs("clicks", clicks), obs("clicks", previous))


class TrafficReviewTests(unittest.TestCase):
    def test_spike_and_flat_search(self):
        r = check(900, 100, 0, 4)
        self.assertEqual(r["state"], "review")
        self.assertEqual(r["flags"], ["session_spike", "search_clicks_not_increasing", "zero_search_clicks"])
        self.assertTrue(r["complete"])

    def test_normal(self):
        self.assertEqual(check(150, 100, 10, 7)["state"], "no_flags")

    def test_spike_positive_search(self):
        self.assertEqual(check(300, 100, 50, 10)["flags"], ["session_spike"])

    def test_missing_not_zero(self):
        r = check(150, None, None, 0)
        self.assertEqual(r["state"], "missing_evidence")
        self.assertIsNone(r["current_clicks"])
        self.assertEqual(r["flags"], [])

    def test_limited_evidence(self):
        r = review({"state": "limited", "values": {"sessions": 999}},
                   obs("sessions", 100), obs("clicks", 0), obs("clicks", 2))
        self.assertEqual(r["state"], "missing_evidence")
        self.assertIsNone(r["current_sessions"])

    def test_threshold_and_zero_baseline(self):
        self.assertEqual(check(199, 100, 5, 5)["flags"], [])
        self.assertEqual(check(500, 0, 7, 1)["flags"], [])
        self.assertEqual(check(200, 100, 5, 5)["flags"],
                         ["session_spike", "search_clicks_not_increasing"])

    def test_partial_context(self):
        r = check(200, None, 0, None)
        self.assertEqual(r["flags"], ["zero_search_clicks"])
        self.assertFalse(r["complete"])

    def test_invalid_counts(self):
        for value in (True, -1, float("nan"), "10"):
            self.assertIsNone(check(value, 100, 0, 0)["current_sessions"])
