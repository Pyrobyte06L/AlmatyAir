import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import networkx as nx
import numpy as np
import pandas as pd
from fastapi import HTTPException
from shapely import LineString

from src.map_routing import api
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


class PointForecastTests(unittest.TestCase):
    def setUp(self):
        self.issue = pd.Timestamp("2026-12-15T06:00Z")
        self.x, self.y = TO_METRES.transform(76.93, 43.25)
        self.hours = pd.date_range(self.issue, periods=49, freq="h")
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "release.parquet"
        self.enterContext(patch.object(api, "RELEASE", self.path))

        frames = []
        for cell_id, offset, pm25 in [(-1, 0, 12.34), (-2, 1000, 28.0)]:
            lon, lat = TO_WGS84.transform(self.x + offset, self.y)
            frames.append(pd.DataFrame({
                "location_id": cell_id, "time_utc": self.hours, "lat": lat, "lon": lon,
                "pm25": pm25, "reliable": 1, "support": 4,
            }))
        frames[0].loc[1, ["pm25", "reliable", "support"]] = [8.0, 0, 1]
        frames[0].loc[2, ["pm25", "reliable", "support"]] = [np.nan, 0, 0]
        self.grid = pd.concat(frames)
        save_release(self.grid, self.issue, "forecast", self.path)

    def forecast_at(self, x=0, y=0, run_id=None):
        lon, lat = TO_WGS84.transform(self.x + x, self.y + y)
        return api.point_forecast(lat, lon, run_id=run_id)

    def test_returns_one_cells_full_series_with_coverage(self):
        result = self.forecast_at(x=240, y=240)
        self.assertEqual(result.cell_id, -1)
        self.assertEqual(result.issue, self.issue)
        self.assertEqual(result.run_id, api.health()["run_id"])
        self.assertEqual([row.time_utc for row in result.hours], list(self.hours))
        self.assertEqual(
            [(row.pm25, row.coverage, row.support) for row in result.hours[:3]],
            [(12.3, "reliable", 4), (8.0, "weak", 1), (None, "missing", 0)],
        )
        self.assertEqual(self.forecast_at(x=1000).hours[0].pm25, 28.0)

    def test_city_summary_matches_release_and_skips_missing_cells(self):
        summary = api.forecast_summary()
        self.assertEqual(summary["map_bounds"], api.health()["map_bounds"])
        self.assertEqual(summary["run_id"], api.health()["run_id"])
        self.assertEqual([row["time_utc"] for row in summary["hours"]], [h.isoformat() for h in self.hours])
        self.assertEqual([row["pm25"] for row in summary["hours"][:3]], [20.2, 18.0, 28.0])
        with self.assertRaises(HTTPException) as error:
            api.forecast_summary("stale")
        self.assertEqual(error.exception.status_code, 409)

    def test_rejects_point_in_grid_gap(self):
        with self.assertRaises(HTTPException) as error:
            self.forecast_at(x=500)
        self.assertEqual(error.exception.status_code, 404)

    def test_rejects_stale_run_id(self):
        with self.assertRaises(HTTPException) as error:
            self.forecast_at(run_id="stale")
        self.assertEqual(error.exception.status_code, 409)

    def test_rejects_observation_release(self):
        save_release(self.grid, self.issue, "observed", self.path)
        with self.assertRaises(HTTPException) as error:
            self.forecast_at()
        self.assertEqual(error.exception.status_code, 503)
