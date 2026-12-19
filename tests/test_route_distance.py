import unittest

import networkx as nx
import pandas as pd

from src.map_routing.distance import DistanceLimit
from src.map_routing.exposure import Exposure
from src.map_routing.release import TO_WGS84
from src.map_routing.routing import Router


class DistanceTests(unittest.TestCase):
    def setUp(self):
        x, y = 655000, 4790000
        graph = nx.MultiDiGraph()
        for node, (dx, dy) in enumerate([(50, 350), (650, 350), (50, 650), (650, 650)]):
            graph.add_node(node, x=x + dx, y=y + dy)
        graph.add_edges_from([(0, 1), (0, 2), (2, 3), (3, 1)])
        self.start = TO_WGS84.transform(x + 50, y + 350)
        self.finish = TO_WGS84.transform(x + 650, y + 350)
        self.hour = pd.Timestamp("2026-12-15T08:00Z")
        rows = []
        for i in range(2):
            for j in range(2):
                lon, lat = TO_WGS84.transform(x + 250 + i * 500, y + 250 + j * 500)
                rows.append(dict(location_id=-(1 + i * 2 + j), lat=lat, lon=lon,
                                 time_utc=self.hour, pm25=100 if j == 0 else 10, coverage="reliable"))
        self.data = pd.DataFrame(rows)
        self.router = Router(graph)

    def compare(self, mode, target):
        return Exposure(self.router, self.data).compare(
            self.start, self.finish, self.hour, 4.5, DistanceLimit(mode, target)
        )

    def test_hard_limit_chooses_lowest_exposure_inside_cap(self):
        tight = self.compare("max", 1150)
        self.assertTrue(tight["selected_is_shortest"])
        self.assertEqual(tight["selected"]["properties"]["distance_m"], 600)
        roomy = self.compare("max", 1200)
        self.assertFalse(roomy["selected_is_shortest"])
        self.assertEqual(roomy["selected"]["properties"]["distance_m"], 1200)
        self.assertGreater(roomy["reduction_pct"], 0)

    def test_around_uses_both_bounds_and_excludes_shortest(self):
        result = self.compare("around", 1200)
        self.assertEqual(result["status"], "optimized")
        self.assertFalse(result["shortest_in_range"])
        self.assertIsNone(result["reduction_pct"])
        self.assertEqual(result["selected"]["properties"]["distance_m"], 1200)
        limit = DistanceLimit("around", 1000)
        self.assertTrue(limit.includes(900))
        self.assertTrue(limit.includes(1100))
        self.assertFalse(limit.includes(899))
        self.assertFalse(limit.includes(1101))

    def test_impossible_cap_and_unsuccessful_detour_are_distinguished(self):
        cap = self.compare("max", 500)
        self.assertEqual(cap["status"], "distance_unreachable")
        self.assertAlmostEqual(cap["minimum_distance_m"], 600)
        self.assertIsNone(cap["selected"])
        around = self.compare("around", 800)
        self.assertEqual(around["status"], "distance_not_found")
        self.assertIsNone(around["selected"])

    def test_no_exposure_claim_when_reliable_coverage_is_missing(self):
        self.data["coverage"] = "weak"
        result = self.compare("around", 1200)
        self.assertEqual(result["status"], "insufficient_coverage")
        self.assertEqual(result["selected"]["properties"]["distance_m"], 1200)
        self.assertIsNone(result["reduction_pct"])
