import unittest

from apps.sensing.zones import camera_evidence


class ZoneTest(unittest.TestCase):
    def test_boundaries(self):
        event = dict(camera="gate", label="person", start_time=80, end_time=99,
                     data={"description": "private"}, false_positive=False)
        feeds = {"gate": 5, "lane": 0}
        rows = camera_evidence([event, dict(event, start_time=70, end_time=75),
                                dict(event, camera="lane")], feeds, 100)
        self.assertEqual(rows, {"gate": 99})
        self.assertEqual(camera_evidence([event], feeds, 219), {})

    def test_open_events_use_start_not_poll_time(self):
        event = dict(camera="gate", label="person", start_time=50, end_time=None)
        self.assertEqual(camera_evidence([event], {"gate": 5}, 100), {"gate": 50})
        self.assertEqual(camera_evidence([event], {"gate": 5}, 200), {})

    def test_bad_evidence(self):
        base = dict(camera="gate", label="person", start_time=70, end_time=80)
        for change in (dict(camera="outside"), dict(false_positive=True),
                       dict(label="car"), dict(end_time=101), dict(start_time=90),
                       dict(end_time=float("nan")), dict(start_time=True)):
            self.assertEqual(camera_evidence([base | change], {"gate": 5}, 100), {})
