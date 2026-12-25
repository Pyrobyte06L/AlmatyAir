"""Проверка копии графа улиц и коридора A → B на маленьких графах, без данных проекта.

Запуск: python -m unittest tests.test_street_cache
"""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import networkx as nx
import osmnx as ox
from shapely import LineString, Point

from src.map_routing import street_cache
from src.map_routing.distance import corridor


def street_graph(length=100.0):
    graph = nx.MultiDiGraph(crs="EPSG:32643")
    graph.add_node(1, x=0.0, y=0.0)
    graph.add_node(2, x=length, y=0.0)
    graph.add_node(3, x=length, y=5000.0)
    graph.add_edge(1, 2, osmid=10, length=length, geometry=LineString([(0, 0), (length, 0)]))
    graph.add_edge(2, 3, osmid=11, length=5000.0)
    return graph


class StreetCacheTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "walk.graphml"
        self.cache = self.path.with_suffix(".graph.pickle")
        ox.save_graphml(street_graph(), self.path)

    def test_second_load_uses_equal_copy(self):
        first = street_cache.load_graph(self.path)
        with patch.object(street_cache.ox, "load_graphml", side_effect=AssertionError("GraphML was read again")):
            second = street_cache.load_graph(self.path)
        self.assertEqual(dict(first.nodes(data=True)), dict(second.nodes(data=True)))
        self.assertEqual(list(first.edges(keys=True, data=True)), list(second.edges(keys=True, data=True)))
        self.assertEqual([p.name for p in self.path.parent.glob("*.tmp")], [])

    def test_changed_graphml_replaces_copy(self):
        street_cache.load_graph(self.path)
        ox.save_graphml(street_graph(250.0), self.path)
        os.utime(self.path, ns=(1, 1))
        self.assertEqual(street_cache.load_graph(self.path).nodes[2]["x"], 250.0)

    def test_broken_copy_is_rebuilt(self):
        self.cache.write_bytes(b"broken")
        with self.assertLogs("uvicorn.error", "WARNING"):
            self.assertEqual(len(street_cache.load_graph(self.path)), 3)
        self.assertEqual(len(street_cache.load_graph(self.path)), 3)

    def test_unwritable_folder_does_not_break_loading(self):
        with patch.object(street_cache, "NamedTemporaryFile", side_effect=PermissionError("read-only")):
            with self.assertLogs("uvicorn.error", "WARNING"):
                self.assertEqual(len(street_cache.load_graph(self.path)), 3)


class CorridorTest(unittest.TestCase):
    def test_corridor_hides_far_nodes(self):
        router = SimpleNamespace(graph=street_graph())
        start, finish = SimpleNamespace(point=Point(0, 0)), SimpleNamespace(point=Point(100, 0))
        region = corridor(router, start, finish, 125)
        self.assertTrue(region.has_node(1) and 2 in region)
        self.assertFalse(region.has_node(3))
        self.assertFalse(region.has_node(99))
        self.assertEqual(list(region[1]), [2])
        self.assertEqual(list(region[2]), [])


if __name__ == "__main__":
    unittest.main()
