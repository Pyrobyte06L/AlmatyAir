import tempfile
import unittest
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
from shapely import LineString

from src.map_routing.release import TO_METRES, TO_WGS84, save_release
from src.map_routing.routing import RouteError, Router


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.x, self.y = TO_METRES.transform(76.93, 43.25)
        self.graph = nx.MultiDiGraph()
        self.graph.add_node(1, x=self.x, y=self.y)
        self.graph.add_node(2, x=self.x + 100, y=self.y)
        self.graph.add_node(3, x=self.x + 100, y=self.y + 100)
        self.graph.add_edge(1, 2, geometry=LineString([
            (self.x, self.y), (self.x + 50, self.y + 20), (self.x + 100, self.y)
        ]))
        self.graph.add_edge(2, 3)

    def coords(self, x, y):
        return TO_WGS84.transform(self.x + x, self.y + y)

    def test_route_uses_partial_edges_and_preserves_direction(self):
        router = Router(self.graph)
        a, b = self.coords(50, 20), self.coords(100, 50)
        result = router.shortest(a, b, speed_kmh=3.6)
        self.assertEqual(result["properties"]["distance_m"], 103.9)
        self.assertEqual(result["properties"]["duration_s"], 104)
        self.assertEqual(len(result["geometry"]["coordinates"]), 3)
        with self.assertRaisesRegex(RouteError, "No connected route"):
            router.shortest(b, a, speed_kmh=3.6)
        with self.assertRaisesRegex(RouteError, "Point A"):
            router.shortest(self.coords(-200, 0), b, speed_kmh=3.6)

    def test_two_points_on_one_directed_edge(self):
        router = Router(self.graph)
        first, second = self.coords(100, 20), self.coords(100, 80)
        result = router.shortest(first, second, speed_kmh=7.2)
        self.assertEqual(result["properties"]["distance_m"], 60)
        self.assertEqual(result["properties"]["duration_s"], 30)


class ReleaseTests(unittest.TestCase):
    def test_coverage_and_unique_hour_cell(self):
        first = pd.Timestamp("2026-12-15T06:00Z")
        frame = pd.DataFrame({
            "location_id": [-1, -2, -3],
            "time_utc": [first] * 3,
            "lat": [43.25] * 3,
            "lon": [76.9, 76.91, 76.92],
            "pm25": [0.0, 8.0, np.nan],
            "support": [3, 1, 0],
            "reliable": [1, 0, np.nan],
        })
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "release.parquet"
            save_release(frame, first, "forecast", path)
            result = pd.read_parquet(path).set_index("location_id")
            self.assertEqual(result.loc[-1, "coverage"], "reliable")
            self.assertEqual(result.loc[-1, "pm25"], 0)
            self.assertEqual(result.loc[-2, "coverage"], "weak")
            self.assertEqual(result.loc[-3, "coverage"], "missing")
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                save_release(pd.concat([frame, frame]), first, "forecast", path)
