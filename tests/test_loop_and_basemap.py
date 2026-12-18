import tempfile
import unittest
from pathlib import Path

import geopandas as gpd
import networkx as nx
import pandas as pd

from src.map_routing.basemap import Basemap, prepare
from src.map_routing.exposure import Exposure
from src.map_routing.loops import plan_loop
from src.map_routing.release import HOUR, TO_WGS84
from src.map_routing.routing import RouteError, Router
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
