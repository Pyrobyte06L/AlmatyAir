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


class LoopOrderTests(unittest.TestCase):
    """Форма круга проверяется по возрастанию дозы и только пока круг может победить."""

    def plan(self, loops):
        # loops: имя → (доза, доля надёжных данных, доля повторов). Графа нет, путь — просто метка.
        path = {name: (SimpleNamespace(name=name, length=1000),) for name in loops}
        checked = []

        def score(legs, *_):
            dose, share, _ = loops[legs[0].name]
            return {"exposure": dose, "coverage_pct": share, "reliable_pct": share}

        def reused(_router, legs, _retraced):
            checked.append(legs[0].name)
            return loops[legs[0].name][2]

        def feature(legs, *_):
            return {"geometry": {"coordinates": [[0, 0], [0, 0]]}, "properties": {"name": legs[0].name}}

        router = SimpleNamespace(snap=lambda *_: None, feature=feature)
        module = "src.map_routing.loops."
        with patch(module + "candidates", return_value=[(1, path[name], 0) for name in loops]), \
                patch(module + "reused_share", reused), patch(module + "measure_loop", return_value=(0, 1000)):
            result = plan_loop(SimpleNamespace(router=router, score=score), None, 1000, 1,
                               pd.Timestamp("2026-12-15T06:00Z"), 10)
        return result["route"]["properties"]["name"], result["status"], checked

    def test_dirty_loops_are_not_checked(self):
        self.assertEqual(self.plan({"dirty": (150, 100, 0), "clean": (100, 100, 0)}),
                         ("clean", "optimized", ["clean"]))

    def test_badly_shaped_cleanest_loop_does_not_set_the_minimum(self):
        self.assertEqual(self.plan({"twin": (100, 100, 0.9), "next": (110, 100, 0), "far": (120, 100, 0)}),
                         ("next", "optimized", ["twin", "next"]))

    def test_partial_data_picks_the_best_covered_valid_loop(self):
        loops = {"low": (None, 40, 0), "twin": (None, 90, 0.9), "best": (None, 80, 0.2), "tie": (None, 80, 0.1)}
        self.assertEqual(self.plan(loops), ("tie", "insufficient_coverage", ["twin", "best", "tie"]))

    def test_partial_loop_is_used_when_reliable_ones_are_badly_shaped(self):
        self.assertEqual(self.plan({"twin": (100, 100, 0.9), "partial": (None, 50, 0)})[:2],
                         ("partial", "insufficient_coverage"))


class ParallelShareTests(unittest.TestCase):
    # Туда по одной проезжей части, обратно по другой в 30 м: это не круг
    def test_out_and_back_on_two_carriageways_is_rejected(self):
        line = LineString([(0, 0), (0, 2400), (30, 2400), (30, 0), (0, 0)])
        self.assertGreater(parallel_share(line), MAX_REUSED_SHARE)

    # Обычный квадратный круг не идёт вдоль самого себя
    def test_square_loop_has_no_parallel_parts(self):
        line = LineString([(0, 0), (1250, 0), (1250, 1250), (0, 1250), (0, 0)])
        self.assertEqual(parallel_share(line), 0)