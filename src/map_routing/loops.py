"""Подбор замкнутого маршрута заданной суммарной длины."""

from collections import defaultdict
from functools import lru_cache
from heapq import nsmallest
from itertools import count
from math import atan2, hypot, pi

from src.map_routing.routing import RouteError, Traversal, distance_tree

TOLERANCE = 0.10
MAX_REUSED_SHARE = 0.25
SECTORS = 12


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
    @lru_cache(maxsize=None)
    def can_return(node):
        attrs = router.graph.nodes[node]
        return 2 * hypot(attrs["x"] - start.point.x, attrs["y"] - start.point.y) <= limit

    out = distance_tree(router, start, limit, outgoing=True, allowed=can_return)
    home = distance_tree(router, start, limit, outgoing=False, allowed=can_return)
    seen = set()
    yield from nearby_loops(router, start, distance, max_laps, out, home, seen)
    # Возврат с небольшим штрафом за улицы дерева отправления даёт кольца
    # с меньшей долей повторов, сохраняя исходные направления улиц.
    used_streets = {frozenset(part.edge[:2]) for _, part in out.parents.values() if part is not None}
    different_home = distance_tree(router, start, limit, outgoing=False, allowed=can_return, avoided=used_streets)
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
