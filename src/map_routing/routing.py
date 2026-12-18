"""Кратчайший путь по направленному графу с привязкой к точке на ребре."""

from dataclasses import dataclass

import networkx as nx
from shapely import LineString, Point, STRtree
from shapely.ops import substring

from src.map_routing.release import TO_METRES, TO_WGS84

SPEED_KMH = {"walk": 4.5, "run": 10.0, "bike": 15.0}
SNAP_LIMIT_M = 100


class RouteError(ValueError):
    pass


@dataclass
class Snap:
    point: Point
    distance: float
    edges: list


class Router:
    def __init__(self, graph):
        self.graph = graph
        self.lines = {}
        for u, v, key, edge in graph.edges(keys=True, data=True):
            origin = Point(graph.nodes[u]["x"], graph.nodes[u]["y"])
            destination = Point(graph.nodes[v]["x"], graph.nodes[v]["y"])
            line = edge.get("geometry", LineString([origin, destination]))
            if Point(line.coords[-1]).distance(origin) < Point(line.coords[0]).distance(origin):
                line = line.reverse()
            self.lines[u, v, key] = line
            edge["route_length"] = line.length
        if not self.lines:
            raise ValueError("The street graph is empty.")
        self.keys = tuple(self.lines)
        self.index = STRtree(list(self.lines.values()))

    def snap(self, coordinates, label):
        point = Point(*TO_METRES.transform(*coordinates))
        key = self.keys[int(self.index.nearest(point))]
        line = self.lines[key]
        distance = line.distance(point)
        if distance > SNAP_LIMIT_M:
            raise RouteError(f"Point {label} is more than {SNAP_LIMIT_M} m from a routable street.")
        snapped = line.interpolate(line.project(point))
        u, v, _ = key
        candidates = [
            (u, v, k) for k in self.graph[u][v] if self.lines[u, v, k].equals(line)
        ]
        if u != v:
            candidates.extend(
                (v, u, k) for k in self.graph.get_edge_data(v, u, default={})
                if self.lines[v, u, k].equals(line)
            )
        return Snap(snapped, distance, candidates)

    def terminals(self, snap, start):
        # Учитываем оба направления только там, где они существуют в графе.
        for key in snap.edges:
            u, v, _ = key
            line = self.lines[key]
            position = line.project(snap.point)
            if position <= 1e-6:
                yield u, None
            if line.length - position <= 1e-6:
                yield v, None
            part = substring(line, position, line.length) if start else substring(line, 0, position)
            yield (v if start else u), part

    def shortest(self, a, b, speed_kmh):
        start, finish = self.snap(a, "A"), self.snap(b, "B")
        if start.point.distance(finish.point) < 0.01:
            raise RouteError("Choose two different points on the map.")
        candidates = []
        for key in set(start.edges).intersection(finish.edges):
            line = self.lines[key]
            p, q = line.project(start.point), line.project(finish.point)
            if p < q:
                candidates.append([substring(line, p, q)])
        for u, head in self.terminals(start, start=True):
            for v, tail in self.terminals(finish, start=False):
                try:
                    _, nodes = nx.bidirectional_dijkstra(self.graph, u, v, weight="route_length")
                except nx.NetworkXNoPath:
                    continue
                middle = []
                for x, y in zip(nodes, nodes[1:]):
                    key = min(self.graph[x][y], key=lambda k: self.graph[x][y][k]["route_length"])
                    middle.append(self.lines[x, y, key])
                candidates.append([piece for piece in [head, *middle, tail] if piece is not None])
        if not candidates:
            raise RouteError("No connected route between A and B for this profile.")
        parts = min(candidates, key=lambda pieces: sum(part.length for part in pieces))
        coordinates = []
        for part in parts:
            if isinstance(part, LineString):
                for x, y in part.coords:
                    pair = list(TO_WGS84.transform(x, y))
                    if not coordinates or pair != coordinates[-1]:
                        coordinates.append(pair)
        distance = sum(part.length for part in parts)
        return {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coordinates},
            "properties": {
                "distance_m": round(distance, 1),
                "duration_s": round(distance * 3.6 / speed_kmh),
                "start_snap_m": round(start.distance, 1),
                "end_snap_m": round(finish.distance, 1),
                "speed_kmh": speed_kmh,
            },
        }
