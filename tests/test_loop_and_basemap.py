import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import geopandas as gpd
import networkx as nx
import pandas as pd
from shapely import LineString

from src.map_routing.basemap import Basemap, prepare
from src.map_routing.exposure import Exposure
from src.map_routing.loops import MAX_REUSED_SHARE, loop_shape, parallel_share, plan_loop
from src.map_routing.release import HOUR, TO_WGS84
from src.map_routing.routing import RouteError, Router, Traversal
from src.map_routing.streets import permitted


class BasemapTests(unittest.TestCase):
    def test_foot_prohibition_does_not_remove_street_from_basemap(self):
        ways = """<osm version="0.6">
        <node id="1" lat="43.239" lon="76.915"/>
        <node id="2" lat="43.240" lon="76.916"/>
        <node id="3" lat="43.241" lon="76.917"/>
        <way id="1"><nd ref="1"/><nd ref="2"/><tag k="highway" v="secondary"/>
        <tag k="foot" v="no"/><tag k="tunnel" v="yes"/><tag k="name" v="Test Street"/></way>
        <way id="2"><nd ref="2"/><nd ref="3"/><tag k="highway" v="tertiary"/>
        <tag k="name" v="test street"/></way></osm>"""
        self.assertFalse(permitted({"highway": "secondary", "foot": "no"}, "walk"))
        with tempfile.TemporaryDirectory() as folder:
            xml = Path(folder) / "test.osm"
            xml.write_text(ways)
            path = Path(folder) / "map.parquet"
            prepare([xml], (76.9, 43.2, 76.95, 43.27), path)
            data = gpd.read_parquet(path).sort_values("osm_id")
            self.assertEqual(data.structure.tolist(), ["tunnel", "surface"])
            self.assertEqual(data["rank"].tolist(), [1, 1])
            view = Basemap(data).collection("overview", None)
            first, last = [f["geometry"]["coordinates"][0] for f in view["features"]]
            self.assertEqual(first[-1], last[0])


class LoopTests(unittest.TestCase):
    def test_two_laps_keep_elapsed_time_and_close_geometry(self):
        x, y = 655000, 4790000
        graph = nx.MultiDiGraph()
        for i, (dx, dy) in enumerate([(10, 10), (1260, 10), (1260, 1260), (10, 1260)]):
            graph.add_node(i, x=x + dx, y=y + dy)
        graph.add_edges_from([(0, 1), (1, 2), (2, 3), (3, 0)])
        hour = pd.Timestamp("2026-12-15T13:00Z")
        rows = []
        for time, value in [(hour, 60), (hour + HOUR, 12)]:
            for i in range(3):
                for j in range(3):
                    lon, lat = TO_WGS84.transform(x + 250 + 500 * i, y + 250 + 500 * j)
                    rows.append(dict(location_id=-(1 + i * 3 + j), lat=lat, lon=lon,
                                     time_utc=time, pm25=value, coverage="reliable"))
        exposure = Exposure(Router(graph), pd.DataFrame(rows))
        coords = TO_WGS84.transform(x + 50, y + 10)
        departure = hour + pd.Timedelta(minutes=40)
        result = plan_loop(exposure, coords, 10000, 3, departure, 10)
        self.assertEqual(result["status"], "optimized")
        route = result["route"]
        self.assertEqual(route["properties"]["laps"], 2)
        self.assertEqual(route["properties"]["lap_distance_m"], 5000)
        self.assertEqual(route["properties"]["distance_m"], 10000)
        self.assertEqual(route["geometry"]["coordinates"][0], route["geometry"]["coordinates"][-1])
        self.assertAlmostEqual(route["properties"]["retraced_pct"], 0)
        self.assertEqual([h["seconds"] for h in route["properties"]["hours"]], [1200, 2400])
        self.assertAlmostEqual(route["properties"]["exposure"], 1680)
        with self.assertRaisesRegex(RouteError, "No loop found"):
            plan_loop(exposure, coords, 10000, 1, departure, 10)


    def test_turns_ignore_minor_bends_and_count_lap_transition(self):
        line = LineString([(0, 0), (100, 3), (300, 0), (300, 300), (0, 300), (0, 0)])
        self.assertEqual(loop_shape(line, 1)[0], 3)
        self.assertEqual(loop_shape(line, 2)[0], 7)

    def test_turns_only_override_exposure_within_two_percent(self):
        x, y = 655000, 4790000
        graph = nx.MultiDiGraph()
        points = [(0, 0), (400, 0), (400, 400), (0, 400),
                  (-170, 0), (-170, 170), (-340, 170), (-340, 340), (0, 340)]
        for i, (dx, dy) in enumerate(points):
            graph.add_node(i, x=x + dx, y=y + dy)
        cycles = [[0, 4, 5, 6, 7, 8, 0], [0, 1, 2, 3, 0]]
        for nodes in cycles:
            graph.add_edges_from(zip(nodes, nodes[1:]))
        router = Router(graph)
        paths = []
        for nodes in cycles:
            edges = [(u, v, 0) for u, v in zip(nodes, nodes[1:])]
            paths.append(tuple(Traversal(edge, 0, router.lines[edge].length) for edge in edges))
        scores = {
            paths[0]: {"exposure": 100, "coverage_pct": 100, "reliable_pct": 100},
            paths[1]: {"exposure": 101.5, "coverage_pct": 100, "reliable_pct": 100},
        }
        exposure = SimpleNamespace(router=router, score=lambda legs, *_: scores[legs])
        start = TO_WGS84.transform(x, y)
        departure = pd.Timestamp("2026-12-15T06:00Z")

        def run():
            with patch("src.map_routing.loops.candidates",
                       return_value=[(1, path, 0) for path in paths]):
                return plan_loop(exposure, start, 1500, 1, departure, 10)["route"]["properties"]

        selected = run()
        self.assertEqual(selected["exposure"], 101.5)
        self.assertEqual(selected["turns"], 3)
        scores[paths[1]]["exposure"] = 103
        selected = run()
        self.assertEqual(selected["exposure"], 100)
        self.assertEqual(selected["turns"], 5)

class ParallelShareTests(unittest.TestCase):
    # Туда по одной проезжей части, обратно по другой в 30 м: это не круг
    def test_out_and_back_on_two_carriageways_is_rejected(self):
        line = LineString([(0, 0), (0, 2400), (30, 2400), (30, 0), (0, 0)])
        self.assertGreater(parallel_share(line), MAX_REUSED_SHARE)

    # Обычный квадратный круг не идёт вдоль самого себя
    def test_square_loop_has_no_parallel_parts(self):
        line = LineString([(0, 0), (1250, 0), (1250, 1250), (0, 1250), (0, 0)])
        self.assertEqual(parallel_share(line), 0)