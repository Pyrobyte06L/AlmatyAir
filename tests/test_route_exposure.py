import unittest

import networkx as nx
import pandas as pd

from src.map_routing.exposure import Exposure
from src.map_routing.release import HOUR, TO_WGS84
from src.map_routing.routing import Router, Traversal


class ExposureTests(unittest.TestCase):
    def setUp(self):
        self.hour = pd.Timestamp("2026-12-15T06:00Z")
        self.x, self.y = 655000, 4790000
        graph = nx.MultiDiGraph()
        for key, (x, y) in enumerate([(100, 490), (900, 490), (100, 530), (900, 530)]):
            graph.add_node(key, x=self.x + x, y=self.y + y)
        graph.add_edges_from([(0, 1), (1, 0), (0, 2), (2, 3), (3, 1)])
        self.router = Router(graph)
        rows = []
        for hour, values in [(self.hour, [20, 40, 10, 10]),
                             (self.hour + HOUR, [100, 140, 10, 10])]:
            for i, (x, y) in enumerate([(250, 250), (750, 250), (250, 750), (750, 750)]):
                lon, lat = self.coords(x, y)
                rows.append(dict(location_id=-i - 1, lon=lon, lat=lat, time_utc=hour,
                                 pm25=values[i], coverage="reliable"))
        self.data = pd.DataFrame(rows)
        self.exposure = Exposure(self.router, self.data)

    def coords(self, x, y):
        return TO_WGS84.transform(self.x + x, self.y + y)

    def test_segments_follow_direction_and_boundary(self):
        forward = list(self.exposure.intervals([Traversal((0, 1, 0), 200, 550)]))
        reverse = list(self.exposure.intervals([Traversal((1, 0, 0), 0, 800)]))
        self.assertEqual([cell for cell, _ in forward], [-1, -2])
        self.assertAlmostEqual(forward[0][1], 200, places=5)
        self.assertAlmostEqual(forward[1][1], 150, places=5)
        self.assertEqual([cell for cell, _ in reverse], [-2, -1])

    def test_time_rollover_and_missing_data(self):
        departure = self.hour + pd.Timedelta(minutes=59, seconds=30)
        legs = [Traversal((0, 1, 0), 0, 800)]
        result = self.exposure.score(legs, departure, 7.2)
        self.assertEqual([h["seconds"] for h in result["hours"]], [30, 370])
        self.assertAlmostEqual(result["exposure"], (20 * 30 + 100 * 170 + 140 * 200) / 60, places=5)
        self.assertAlmostEqual(result["mean_pm25"], 114)
        missing = Exposure(self.router, self.data[self.data.time_utc.eq(self.hour)])
        result = missing.score(legs, departure, 7.2)
        self.assertIsNone(result["exposure"])
        self.assertAlmostEqual(result["coverage_pct"], 7.5)

    def test_lower_exposure_route_within_detour_limit(self):
        result = self.exposure.compare(self.coords(100, 490), self.coords(900, 490),
                                       self.hour, 4.5)
        self.assertEqual(result["status"], "improved")
        self.assertAlmostEqual(result["shortest"]["properties"]["distance_m"], 800)
        self.assertAlmostEqual(result["cleaner"]["properties"]["distance_m"], 880)
        self.assertGreater(result["reduction_pct"], 50)

    def test_weak_reference_has_no_claim(self):
        self.data.loc[self.data.location_id.eq(-1), "coverage"] = "weak"
        result = Exposure(self.router, self.data).compare(
            self.coords(100, 490), self.coords(900, 490), self.hour, 4.5
        )
        self.assertEqual(result["status"], "insufficient_coverage")
        self.assertIsNone(result["reduction_pct"])
        self.assertIsNotNone(result["shortest"]["properties"]["exposure"])
