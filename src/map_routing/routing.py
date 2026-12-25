"""Пути по направленному графу с привязкой к точке на ребре."""

from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import count
from math import dist, hypot, isfinite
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


@dataclass(frozen=True)
class Traversal:
    edge: tuple
    start: float
    end: float

    @property
    def length(self):
        return self.end - self.start


@dataclass
class Tree:
    distances: dict
    parents: dict
    outgoing: bool

    def path(self, node):
        result = []
        while node is not None:
            node, part = self.parents[node]
            if part and part.length > 1e-7:
                result.append(part)
        if self.outgoing:
            result.reverse()
        return tuple(result)


def distance_tree(router, start, limit, outgoing, *, allowed, avoided=None):
    # Отдельные деревья учитывают доступные направления движения у старта.
    graph = router.graph
    adjacent = graph.succ if outgoing else graph.pred
    distances, costs, parents, queue = {}, {}, {}, []
    serial = count()

    def relax(node, distance, price, previous, part):
        if distance <= limit and price < costs.get(node, float("inf")) and allowed(node):
            distances[node] = distance
            costs[node] = price
            parents[node] = previous, part
            heappush(queue, (price, next(serial), node))

    for node, part in router.terminals(start, start=outgoing):
        length = part.length if part else 0
        relax(node, length, length, None, part)
    while queue:
        price, _, node = heappop(queue)
        if price != costs[node]:
            continue
        for other, parallels in adjacent[node].items():
            u, v = (node, other) if outgoing else (other, node)
            key = min(parallels, key=lambda key: parallels[key]["route_length"])
            length = parallels[key]["route_length"]
            penalty = 1.65 if avoided and frozenset((u, v)) in avoided else 1
            relax(other, distances[node] + length, price + penalty * length,
                  node, Traversal((u, v, key), 0, length))
    return Tree(distances, parents, outgoing)


class Router:
    def __init__(self, graph):
        self.graph = graph
        self.lines = {}
        self.full_coordinates = {}
        for u, v, key, edge in graph.edges(keys=True, data=True):
            origin = (graph.nodes[u]["x"], graph.nodes[u]["y"])
            line = edge.get("geometry")
            if line is None:
                line = LineString([origin, (graph.nodes[v]["x"], graph.nodes[v]["y"])])
            elif dist(line.coords[-1], origin) < dist(line.coords[0], origin):
                line = line.reverse()
            self.lines[u, v, key] = line
            edge["route_length"] = line.length
        if not self.lines:
            raise ValueError("The street graph is empty.")
        self.keys = tuple(self.lines)
        self.index = STRtree(list(self.lines.values()))

    def coordinates(self, leg):
        """Точки участка в метрах. Целые рёбра повторяются в сотнях вариантов, поэтому их точки кэшируем."""
        line = self.lines[leg.edge]
        if leg.start != 0 or leg.end != line.length:
            return list(substring(line, leg.start, leg.end).coords)
        points = self.full_coordinates.get(leg.edge)
        if points is None:
            points = self.full_coordinates[leg.edge] = tuple(line.coords)
        return points

    def snap(self, coordinates, label):
        point = Point(*TO_METRES.transform(*coordinates))
        if point.is_empty or not all(map(isfinite, point.coords[0])):
            raise RouteError(f"Point {label} is outside the routing area.")
        key = self.keys[int(self.index.nearest(point))]
        line = self.lines[key]
        distance = line.distance(point)
        if distance > SNAP_LIMIT_M:
            raise RouteError(f"Point {label} is more than {SNAP_LIMIT_M} m from a routable street.")
        snapped = line.interpolate(line.project(point))
        u, v, _ = key
        equivalent = [(u, v, k) for k in self.graph[u][v] if self.lines[u, v, k].equals(line)]
        if u != v:
            equivalent.extend(
                (v, u, k) for k in self.graph.get_edge_data(v, u, default={})
                if self.lines[v, u, k].equals(line)
            )
        return Snap(snapped, distance, equivalent)

    def endpoints(self, a, b):
        start, finish = self.snap(a, "A"), self.snap(b, "B")
        if start.point.distance(finish.point) < 0.01:
            raise RouteError("Choose two different points on the map.")
        return start, finish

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
            part = Traversal(key, position, line.length) if start else Traversal(key, 0, position)
            yield (v if start else u), part if part.length > 1e-6 else None

    def find(self, start, finish, cost=None, graph=None):
        graph = self.graph if graph is None else graph
        if cost is None:
            def cost(edge):
                return self.lines[edge].length

        def part_cost(part):
            return cost(part.edge) * part.length / self.lines[part.edge].length if part else 0

        def lower_bound(node):
            point = graph.nodes[node]
            return hypot(point["x"] - finish.point.x, point["y"] - finish.point.y)

        best, direct = float("inf"), None
        for key in set(start.edges).intersection(finish.edges):
            line = self.lines[key]
            p, q = line.project(start.point), line.project(finish.point)
            if p < q:
                leg = Traversal(key, p, q)
                value = part_cost(leg)
                if value < best:
                    best, direct = value, (leg,)

        goals = {}
        for node, tail in self.terminals(finish, start=False):
            price = part_cost(tail)
            if node not in goals or price < goals[node][0]:
                goals[node] = price, tail
        serial = count()
        queue, distances, parents = [], {}, {}
        for node, head in self.terminals(start, start=True):
            if node not in graph:
                continue
            price = part_cost(head)
            if price < distances.get(node, float("inf")):
                distances[node] = price
                parents[node] = None, head
                heappush(queue, (price + lower_bound(node), next(serial), price, node))

        # Один A* по всем допустимым направлениям в точках A и B.
        # Вес каждого ребра не меньше его длины, поэтому прямая задаёт нижнюю границу.
        selected = None
        while queue:
            bound, _, price, node = heappop(queue)
            if bound >= best:
                break
            if price != distances[node]:
                continue
            if node in goals:
                tail_cost, tail = goals[node]
                if price + tail_cost < best:
                    best, selected = price + tail_cost, (node, tail)
            for neighbor, parallels in graph[node].items():
                edge = min(((node, neighbor, key) for key in parallels), key=cost)
                next_price = price + cost(edge)
                if next_price >= distances.get(neighbor, float("inf")):
                    continue
                bound = next_price + lower_bound(neighbor)
                if bound >= best:
                    continue
                distances[neighbor] = next_price
                parents[neighbor] = node, Traversal(edge, 0, self.lines[edge].length)
                heappush(queue, (bound, next(serial), next_price, neighbor))

        if selected is None:
            if direct is None:
                raise RouteError("No connected route between A and B for this profile.")
            return direct
        node, tail = selected
        legs = [tail]
        while node is not None:
            node, leg = parents[node]
            legs.append(leg)
        return tuple(leg for leg in reversed(legs) if leg and leg.length > 0)

    def feature(self, legs, start, finish, speed_kmh):
        coordinates = []
        for leg in legs:
            part = substring(self.lines[leg.edge], leg.start, leg.end)
            if isinstance(part, LineString):
                for x, y in part.coords:
                    pair = list(TO_WGS84.transform(x, y))
                    if not coordinates or pair != coordinates[-1]:
                        coordinates.append(pair)
        distance = sum(leg.length for leg in legs)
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

    def shortest(self, a, b, speed_kmh):
        start, finish = self.endpoints(a, b)
        return self.feature(self.find(start, finish), start, finish, speed_kmh)
