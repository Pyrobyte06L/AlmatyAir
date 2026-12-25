"""Подбор замкнутого маршрута заданной суммарной длины."""

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from heapq import nsmallest
from itertools import count
from math import atan2, dist, hypot, pi, radians

import numpy as np
from scipy.spatial import cKDTree

from shapely import LineString, get_coordinates, line_interpolate_point

from src.map_routing.routing import RouteError, Traversal, distance_tree

TOLERANCE = 0.10
MAX_REUSED_SHARE = 0.25
SECTORS = 12
EXPOSURE_TOLERANCE = 0.02
TURN_ANGLE = radians(40)
SHAPE_TOLERANCE_M = 8
# Проверка «круга вдоль самого себя»: туда по одной проезжей части проспекта, обратно по другой
PARALLEL_DISTANCE_M = 35   # участки ближе этого считаем одной и той же улицей
PARALLEL_GAP_M = 120       # участки ближе этого по ходу маршрута — соседние (повороты), их не сравниваем
SAMPLE_STEP_M = 10         # шаг точек вдоль круга

@dataclass
class LoopChoice:
    laps: int
    path: tuple
    retraced: float
    lap_length: float
    score: dict


def loop_shape(line, laps):
    # Упрощение убирает мелкие изгибы геометрии OSM только для подсчёта поворотов.
    vertices = list(line.simplify(SHAPE_TOLERANCE_M, preserve_topology=False).coords)[:-1]
    size = len(vertices)
    offsets = []
    length = 0.0
    for i, (x, y) in enumerate(vertices):
        ax, ay = vertices[i - 1]
        bx, by = vertices[(i + 1) % size]
        ux, uy = x - ax, y - ay
        vx, vy = bx - x, by - y
        if abs(atan2(ux * vy - uy * vx, ux * vx + uy * vy)) >= TURN_ANGLE:
            offsets.append(length)
        length += dist((x, y), (bx, by))
    if not offsets:
        return 0, line.length
    spans = [end - start for start, end in zip(offsets, offsets[1:])]
    spans.append(length - offsets[-1] + offsets[0])
    # Поворот у старта нужен только при переходе между кругами.
    turns = len(offsets) * laps - int(offsets[0] == 0)
    straight = sum(span ** 2 for span in spans) / length
    return turns, straight


def lap_points(router, path):
    # Собирает точки одного круга из кусков рёбер графа (координаты в метрах, UTM)
    points = []
    for leg in path:
        for point in router.coordinates(leg):
            if not points or point != points[-1]:
                points.append(point)
    return points


def measure_loop(router, path, laps):
    points = lap_points(router, path)
    points[-1] = points[0]
    return loop_shape(LineString(points), laps)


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

def lap_line(router, path):
    return LineString(lap_points(router, path))


def parallel_share(line):
    # Доля круга, которая идёт вдоль другой части того же круга.
    # retraced_share ловит только повтор тех же рёбер, а эта функция ловит и соседние параллельные рёбра.
    total = line.length
    if total < 2 * PARALLEL_GAP_M:
        return 0.0
    offsets = np.arange(0, total, SAMPLE_STEP_M)
    xy = get_coordinates(line_interpolate_point(line, offsets))
    pairs = cKDTree(xy).query_pairs(PARALLEL_DISTANCE_M, output_type="ndarray")
    gaps = np.abs(offsets[pairs[:, 0]] - offsets[pairs[:, 1]])
    gaps = np.minimum(gaps, total - gaps)  # круг замкнут: расстояние по ходу берём кратчайшее
    paired = len(np.unique(pairs[gaps > PARALLEL_GAP_M]))
    # Каждый повтор находится дважды (туда и обратно), делим пополам,
    # чтобы доля была сравнима с MAX_REUSED_SHARE из retraced_share
    return paired / len(offsets) / 2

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


def reused_share(router, path, retraced):
    # Повтор рёбер или соседних параллельных улиц: дорогая проверка, вызываем её как можно реже
    return max(retraced, parallel_share(lap_line(router, path)))


def candidates(router, start, distance, max_laps, check_shape=True):
    """Круги нужной длины. С check_shape=False форму (reused_share) вызывающий код проверяет сам."""
    for laps, path, retraced in all_loops(router, start, distance, max_laps):
        if check_shape:
            retraced = reused_share(router, path, retraced)
        if retraced <= MAX_REUSED_SHARE:
            yield laps, path, retraced


def all_loops(router, start, distance, max_laps):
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
    reliable, partial = [], []

    def deviation(choice):
        return abs(choice.lap_length * choice.laps - distance)

    def well_shaped(choice):
        choice.retraced = reused_share(router, choice.path, choice.retraced)
        return choice.retraced <= MAX_REUSED_SHARE

    for laps, path, retraced in candidates(router, start, distance, max_laps, check_shape=False):
        # Время идёт непрерывно: второй круг берёт слои воздуха своего времени.
        score = exposure.score(path * laps, departure, speed_kmh)
        choice = LoopChoice(laps, path, retraced, sum(leg.length for leg in path), score)
        complete = score["reliable_pct"] >= 99.999 and score["exposure"] is not None
        (reliable if complete else partial).append(choice)

    # Доза считается быстро, проверка формы — долго. Поэтому идём от самой низкой дозы
    # и проверяем форму, только пока круг ещё может попасть в допуск к лучшему.
    lowest = None
    selected = best_rank = None
    for choice in sorted(reliable, key=lambda choice: choice.score["exposure"]):
        value = choice.score["exposure"]
        if lowest is not None and value > lowest * (1 + EXPOSURE_TOLERANCE):
            break
        if not well_shaped(choice):
            continue
        if lowest is None:
            lowest = value
        turns, straight = measure_loop(router, choice.path, choice.laps)
        rank = (turns, -straight, value, deviation(choice), choice.retraced)
        if best_rank is None or rank < best_rank:
            best_rank, selected = rank, choice
    status = "optimized"

    if selected is None:
        # При пробелах сохраняем маршрут с максимальной долей надёжных данных.
        def coverage_rank(choice):
            return -choice.score["reliable_pct"], deviation(choice)

        for choice in sorted(partial, key=coverage_rank):
            if best_rank is not None and coverage_rank(choice) > best_rank[:2]:
                break
            if not well_shaped(choice):
                continue
            rank = (*coverage_rank(choice), choice.retraced, choice.laps)
            if best_rank is None or rank < best_rank:
                best_rank, selected = rank, choice
        status = "insufficient_coverage"
    if selected is None:
        raise RouteError("No loop found within 10% of the requested distance. Try another start or distance.")
    turns, _ = measure_loop(router, selected.path, selected.laps)

    route = router.feature(selected.path * selected.laps, start, start, speed_kmh)
    route["geometry"]["coordinates"][-1] = route["geometry"]["coordinates"][0].copy()
    route["properties"].update(
        selected.score, laps=selected.laps, lap_distance_m=round(selected.lap_length, 1),
        target_m=distance, deviation_pct=100 * (selected.lap_length * selected.laps - distance) / distance,
        retraced_pct=100 * selected.retraced, candidates=len(reliable) + len(partial), turns=turns,
    )
    return {"route": route, "status": status, "departure_utc": departure.isoformat()}
