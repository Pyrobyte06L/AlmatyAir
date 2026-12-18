"""Подбор замкнутого маршрута заданной суммарной длины."""

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from heapq import heappop, heappush, nsmallest
from itertools import count
from math import atan2, hypot, pi

from src.map_routing.routing import RouteError, Traversal

TOLERANCE = 0.10
MAX_REUSED_SHARE = 0.25
SECTORS = 12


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


def distance_tree(router, start, limit, outgoing, avoided=None):
    # Отдельные деревья учитывают доступные направления движения у старта.
    graph = router.graph
    adjacent = graph.succ if outgoing else graph.pred
    distances, costs, parents, queue = {}, {}, {}, []
    serial = count()

    @lru_cache(maxsize=None)
    def can_return(node):
        attrs = graph.nodes[node]
        return 2 * hypot(attrs["x"] - start.point.x, attrs["y"] - start.point.y) <= limit

    def relax(node, distance, price, previous, part):
        if distance <= limit and price < costs.get(node, float("inf")) and can_return(node):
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


@lru_cache(maxsize=30_000)
def street_key(router, edge):
    line = router.lines[edge]
    return line.normalize().wkb, line.coords[0] > line.coords[-1], line.length


def retraced_share(router, legs):
    ranges = defaultdict(list)
    total = sum(leg.length for leg in legs)
    for leg in legs:
        key, reversed_line, length = street_key(router, leg.edge)
        bounds = (length - leg.end, length - leg.start) if reversed_line else (leg.start, leg.end)
        ranges[key].append(bounds)
    unique = 0.0
    for sections in ranges.values():
        last = 0.0
        for start, finish in sorted(sections):
            unique += max(0, finish - max(start, last))
            last = max(last, finish)
    return max(0, 1 - unique / total)


def nearby_loops(router, start, distance, max_laps, out, home, seen):
    buckets = defaultdict(list)
    graph = router.graph
    order = count()
    for u, prefix in out.distances.items():
        for v, parallels in graph[u].items():
            suffix = home.distances.get(v)
            if suffix is None:
                continue
            for key, attrs in parallels.items():
                length = attrs["route_length"]
                if length <= 1e-7:
                    continue
                lap_length = prefix + length + suffix
                x, y = graph.nodes[v]["x"], graph.nodes[v]["y"]
                sector = int((atan2(y - start.point.y, x - start.point.x) + pi)
                             * SECTORS / (2 * pi)) % SECTORS
                for laps in range(1, max_laps + 1):
                    relative = (lap_length * laps - distance) / distance
                    if abs(relative) <= TOLERANCE + 1e-10:
                        leg = Traversal((u, v, key), 0, length)
                        band = -1 if relative < -0.035 else (1 if relative > 0.035 else 0)
                        buckets[laps, sector, band].append((abs(relative), next(order), leg))
    for (laps, _, _), options in buckets.items():
        # Переход между деревьями даёт компактный набор вариантов в разных направлениях.
        for _, _, leg in nsmallest(12, options):
            u, v, _ = leg.edge
            path = out.path(u) + (leg,) + home.path(v)
            if (laps, path) in seen:
                continue
            seen.add((laps, path))
            lap_length = sum(leg.length for leg in path)
            if abs(lap_length * laps - distance) > distance * TOLERANCE + 1e-6:
                continue
            retraced = retraced_share(router, path)
            if retraced <= MAX_REUSED_SHARE:
                yield laps, path, retraced


def candidates(router, start, distance, max_laps):
    limit = distance * (1 + TOLERANCE)
    out = distance_tree(router, start, limit, outgoing=True)
    home = distance_tree(router, start, limit, outgoing=False)
    seen = set()
    yield from nearby_loops(router, start, distance, max_laps, out, home, seen)
    # Возврат с небольшим штрафом за улицы дерева отправления даёт кольца
    # с меньшей долей повторов, сохраняя исходные направления улиц.
    used_streets = {frozenset(part.edge[:2]) for _, part in out.parents.values() if part is not None}
    different_home = distance_tree(router, start, limit, outgoing=False, avoided=used_streets)
    yield from nearby_loops(router, start, distance, max_laps, out, different_home, seen)


def plan_loop(exposure, coordinates, distance, max_laps, departure, speed_kmh):
    router = exposure.router
    start = router.snap(coordinates, "A")
    best = None
    evaluated = 0
    for laps, path, retraced in candidates(router, start, distance, max_laps):
        # Время идёт непрерывно: второй круг берёт слои воздуха своего времени.
        repeated = path * laps
        lengths = sum(leg.length for leg in path)
        score = exposure.score(repeated, departure, speed_kmh)
        evaluated += 1
        reliable = score["reliable_pct"] >= 99.999
        deviation = abs(lengths * laps - distance)
        # При пробелах сохраняем маршрут с максимальной долей надёжных данных.
        rank = (0, score["exposure"], deviation, retraced, laps) if reliable else (
            1, -score["reliable_pct"], deviation, retraced, laps
        )
        if best is None or rank < best[0]:
            best = rank, laps, repeated, retraced, lengths, score
    if best is None:
        raise RouteError("No loop found within 10% of the requested distance. Try another start or distance.")
    rank, laps, path, retraced, lengths, score = best
    route = router.feature(path, start, start, speed_kmh)
    route["geometry"]["coordinates"][-1] = route["geometry"]["coordinates"][0].copy()
    route["properties"].update(
        score, laps=laps, lap_distance_m=round(lengths, 1), target_m=distance,
        deviation_pct=100 * (lengths * laps - distance) / distance,
        retraced_pct=100 * retraced, candidates=evaluated,
    )
    return {
        "route": route,
        "status": "optimized" if rank[0] == 0 else "insufficient_coverage",
        "departure_utc": departure.isoformat(),
    }
