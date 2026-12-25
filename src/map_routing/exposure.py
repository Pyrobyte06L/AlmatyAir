"""Связь уличных рёбер с сеткой и оценка воздействия во времени."""

from collections import Counter
from itertools import chain
from math import ceil, floor, hypot

import numpy as np
import pandas as pd

from src.map_routing.distance import EPSILON_M, corridor, join_trees, simple_path
from src.map_routing.release import HOUR, TO_METRES
from src.map_routing.routing import RouteError

CELL_SIZE = 500
MAX_DETOUR = 0.25
MIN_IMPROVEMENT = 0.01


class Exposure:
    def __init__(self, router, data):
        self.router = router
        self.pieces = {}
        cells = data.drop_duplicates("location_id")
        x, y = TO_METRES.transform(cells.lon.to_numpy(), cells.lat.to_numpy())
        self.x0, self.y0 = float(min(x) - CELL_SIZE / 2), float(min(y) - CELL_SIZE / 2)
        col = (x - self.x0 - CELL_SIZE / 2) / CELL_SIZE
        row = (y - self.y0 - CELL_SIZE / 2) / CELL_SIZE
        if not (np.allclose(col, np.rint(col), atol=1e-6, rtol=0)
                and np.allclose(row, np.rint(row), atol=1e-6, rtol=0)):
            raise ValueError("Expected cells on a regular 500 m grid.")
        self.cells = dict(zip(zip(np.rint(col).astype(int), np.rint(row).astype(int)), cells.location_id))
        self.hours = {
            hour: {
                int(cell.location_id): (float(cell.pm25), cell.coverage == "reliable")
                for cell in frame.dropna(subset=["pm25"]).itertuples(index=False)
            }
            for hour, frame in data.groupby("time_utc")
        }

    @staticmethod
    def crossings(a, b):
        if a == b:
            return []
        return [(line - a) / (b - a) for line in range(floor(min(a, b)) + 1, ceil(max(a, b)))]

    def bind(self, edge):
        # Помним все рёбра: в кэше меньше графа длинный поиск вытесняет свои же записи.
        # Кэш живёт вместе с объектом, поэтому после смены выпуска память освобождается.
        pieces = self.pieces.get(edge)
        if pieces is None:
            pieces = self.pieces[edge] = self.cut(edge)
        return pieces

    def cut(self, edge):
        # Каждую прямую в полилинии режем в точках пересечения линий сетки.
        coords = list(self.router.lines[edge].coords)
        result = []
        offset = 0.0
        for (x1, y1), (x2, y2) in zip(coords, coords[1:]):
            length = hypot(x2 - x1, y2 - y1)
            if length == 0:
                continue
            a, b = (x1 - self.x0) / CELL_SIZE, (x2 - self.x0) / CELL_SIZE
            c, d = (y1 - self.y0) / CELL_SIZE, (y2 - self.y0) / CELL_SIZE
            cuts = sorted({0, 1, *self.crossings(a, b), *self.crossings(c, d)})
            for lo, hi in zip(cuts, cuts[1:]):
                if (hi - lo) * length < 1e-8:
                    continue
                mid = (lo + hi) / 2
                key = (floor(a + (b - a) * mid), floor(c + (d - c) * mid))
                cell = self.cells.get(key)
                stop = offset + hi * length
                if result and result[-1][0] == cell:
                    result[-1] = (cell, stop)
                else:
                    result.append((cell, stop))
            offset += length
        return result

    def intervals(self, legs):
        for leg in legs:
            previous = 0.0
            for cell, stop in self.bind(leg.edge):
                distance = min(leg.end, stop) - max(leg.start, previous)
                if distance > 0:
                    yield cell, distance
                if stop >= leg.end:
                    break
                previous = stop

    def score(self, legs, departure, speed_kmh):
        return self.score_intervals(self.intervals(legs), sum(leg.length for leg in legs), departure, speed_kmh)

    def score_intervals(self, intervals, length, departure, speed_kmh):
        start = departure.floor("h")
        seconds = (departure - start).total_seconds()
        duration = length * 3.6 / speed_kmh
        total = covered = reliable = 0.0
        by_hour = {}
        for cell, metres in intervals:
            remaining = metres * 3.6 / speed_kmh
            while remaining > 1e-8:
                hour_index = floor(seconds / 3600)
                hour = start + hour_index * HOUR
                portion = min(remaining, (hour_index + 1) * 3600 - seconds)
                by_hour[hour] = by_hour.get(hour, 0.0) + portion
                observation = self.hours.get(hour, {}).get(cell)
                if observation is not None:
                    concentration, strong = observation
                    covered += portion
                    reliable += portion if strong else 0
                    total += concentration * portion / 60
                remaining -= portion
                seconds += portion
        return {
            "exposure": total if duration - covered < 0.01 else None,
            "mean_pm25": total * 60 / duration if duration - covered < 0.01 else None,
            "coverage_pct": min(100.0, covered / duration * 100),
            "reliable_pct": min(100.0, reliable / duration * 100),
            "hours": [{"time_utc": hour.isoformat(), "seconds": round(amount, 2)}
                      for hour, amount in by_hour.items()],
        }

    def edge_mean(self, edge, forecast):
        length = weighted = 0.0
        previous = 0.0
        for cell, stop in self.bind(edge):
            piece = stop - previous
            previous = stop
            observation = forecast.get(cell)
            if observation is None or not observation[1]:
                return None
            weighted += observation[0] * piece
            length += piece
        return weighted / length if length else None

    def weighted_candidates(self, start, finish, shortest, region, departure, speed_kmh, distance_hint):
        # Приближённые веса служат для поиска вариантов. Итоговая оценка учитывает часы.
        departure_hour = departure.floor("h")
        middle_hour = (departure + pd.Timedelta(seconds=distance_hint * 1.8 / speed_kmh)).floor("h")
        hours = [h for h in dict.fromkeys([departure_hour, middle_hour]) if self.hours.get(h)]
        used = Counter(part.edge for part in shortest)
        seen = {shortest}
        for hour in hours:
            forecast = self.hours[hour]
            scale = max(1.0, sum(item[0] for item in forecast.values()) / len(forecast))
            means = {}
            for air_weight, overlap_weight in [(1, 0), (4, 0), (2, 0.65), (1, 1.0)]:
                def cost(edge):
                    if edge not in means:
                        means[edge] = self.edge_mean(edge, forecast)
                    value = means[edge]
                    penalty = 8.0 if value is None else air_weight * value / scale
                    return self.router.lines[edge].length * (1 + penalty + overlap_weight * used[edge])

                try:
                    candidate = self.router.find(start, finish, cost, region)
                except RouteError:
                    continue
                if candidate not in seen:
                    seen.add(candidate)
                    used.update(part.edge for part in candidate)
                    yield candidate

    def compare(self, a, b, departure, speed_kmh, distance_limit=None):
        start, finish = self.router.endpoints(a, b)
        shortest = self.router.find(start, finish)
        reference = self.score(shortest, departure, speed_kmh)
        length = sum(part.length for part in shortest)
        reference_feature = self.router.feature(shortest, start, finish, speed_kmh)
        reference_feature["properties"].update(reference)
        result = {
            "shortest": reference_feature,
            "cleaner": None,
            "reduction_pct": None,
            "max_detour_pct": int(MAX_DETOUR * 100),
            "status": "insufficient_coverage",
            "departure_utc": departure.isoformat(),
        }
        if distance_limit is not None:
            return self.with_distance_limit(start, finish, shortest, length, reference, result,
                                            departure, speed_kmh, distance_limit)
        if reference["reliable_pct"] < 99.999:
            return result

        max_length = length * (1 + MAX_DETOUR)
        region = corridor(self.router, start, finish, max_length)
        best = reference["exposure"]
        result["status"] = "no_improvement"
        for candidate in self.weighted_candidates(start, finish, shortest, region,
                                                  departure, speed_kmh, length):
            if sum(part.length for part in candidate) > max_length:
                continue
            score = self.score(candidate, departure, speed_kmh)
            if score["reliable_pct"] < 99.999 or score["exposure"] >= best:
                continue
            if score["exposure"] > reference["exposure"] * (1 - MIN_IMPROVEMENT):
                continue
            best = score["exposure"]
            feature = self.router.feature(candidate, start, finish, speed_kmh)
            feature["properties"].update(score)
            result.update(cleaner=feature, status="improved",
                          reduction_pct=100 * (reference["exposure"] - best) / reference["exposure"])
        return result

    def with_distance_limit(self, start, finish, shortest, minimum, reference, result,
                            departure, speed_kmh, limit):
        shortest_in_range = limit.includes(minimum)
        result.update(
            distance={
                "mode": limit.mode, "target_m": limit.target_m,
                "lower_m": limit.lower_m, "upper_m": limit.upper_m,
            },
            minimum_distance_m=minimum,
            shortest_in_range=shortest_in_range,
            selected=None,
            selected_is_shortest=False,
            max_detour_pct=None,
        )
        if minimum > limit.upper_m + EPSILON_M:
            result["status"] = "distance_unreachable"
            return result

        region = corridor(self.router, start, finish, limit.upper_m)
        weighted = self.weighted_candidates(start, finish, shortest, region, departure, speed_kmh,
                                             limit.target_m)
        candidates = chain([shortest], weighted, join_trees(self.router, start, finish, limit, region))
        seen = set()
        best = None
        for candidate in candidates:
            if candidate in seen:
                continue
            seen.add(candidate)
            length = sum(part.length for part in candidate)
            if not limit.includes(length) or (candidate != shortest and not simple_path(candidate)):
                continue
            score = reference if candidate == shortest else self.score(candidate, departure, speed_kmh)
            reliable = score["reliable_pct"] >= 99.999 and score["exposure"] is not None
            # При неполных данных выбираем вариант с лучшим покрытием без заявления о выигрыше.
            rank = (0, score["exposure"], length) if reliable else (
                1, -score["reliable_pct"], -score["coverage_pct"], length
            )
            if best is None or rank < best[0]:
                best = rank, candidate, score
        if best is None:
            result["status"] = "distance_not_found"
            return result
        rank, candidate, score = best
        selected = self.router.feature(candidate, start, finish, speed_kmh)
        selected["properties"].update(score)
        result.update(selected=selected, selected_is_shortest=candidate == shortest,
                      status="optimized" if rank[0] == 0 else "insufficient_coverage")
        if (shortest_in_range and rank[0] == 0 and reference["reliable_pct"] >= 99.999
                and reference["exposure"] and score["exposure"] <= reference["exposure"] * (1 - MIN_IMPROVEMENT)):
            result["reduction_pct"] = 100 * (reference["exposure"] - score["exposure"]) / reference["exposure"]
        return result
