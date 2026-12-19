"""Совместный выбор маршрута и времени старта на заданный день."""

from dataclasses import dataclass
from functools import lru_cache
from itertools import chain, groupby

import pandas as pd

from src import config
from src.map_routing.distance import EPSILON_M, corridor, join_trees, simple_path
from src.map_routing.exposure import MAX_DETOUR
from src.map_routing.loops import EXPOSURE_TOLERANCE, candidates, measure_loop
from src.map_routing.release import HOUR
from src.map_routing.routing import RouteError


@dataclass(frozen=True)
class Candidate:
    path: tuple
    length: float
    intervals: tuple
    laps: int = 0


def search_day(now, earliest, day, include_overnight):
    date = now.tz_convert(config.TZ_LOCAL).normalize()
    if day == "tomorrow":
        date += pd.DateOffset(days=1)
    start = date if include_overnight else date + 7 * HOUR
    end = date + pd.DateOffset(days=1) if include_overnight else date + 22 * HOUR
    return max(earliest, start.tz_convert("UTC")), end.tz_convert("UTC")


def prepare(source, path, laps=0):
    legs = path * max(1, laps)
    intervals = tuple(
        (cell, sum(distance for _, distance in span))
        for cell, span in groupby(source.intervals(legs), key=lambda interval: interval[0])
    )
    return Candidate(path, sum(leg.length for leg in legs), intervals, laps)


def ab_candidates(source, start, finish, times, upper_time, speed, limit):
    router = source.router
    shortest = router.find(start, finish)
    metres = sum(leg.length for leg in shortest)
    upper = limit.upper_m if limit else metres * (1 + MAX_DETOUR)
    if metres > upper + EPSILON_M:
        raise RouteError("The shortest route exceeds the requested distance limit.")
    if metres * 3.6 / speed > (upper_time - times[0]).total_seconds():
        return []
    region = corridor(router, start, finish, upper)
    samples = [times[i] for i in sorted({0, len(times) // 2, len(times) - 1})]
    paths = chain([shortest], *(source.weighted_candidates(start, finish, shortest, region, departure, speed,
                                                          limit.target_m if limit else metres)
                                 for departure in samples))
    if limit:
        paths = chain(paths, join_trees(router, start, finish, limit, region))
    result = []
    for path in dict.fromkeys(paths):
        length = sum(leg.length for leg in path)
        allowed = limit.includes(length) if limit else length <= upper + EPSILON_M
        if allowed and (path == shortest or simple_path(path)):
            result.append(prepare(source, path))
    if not result:
        raise RouteError("No route found within the requested distance range.")
    return result


def find_options(source, coordinates, finish_coordinates, speed, lower, upper, forecast_end, *,
                 limit=None, distance=None, max_laps=3, clock=None):
    if lower >= upper:
        return [], "too_late"
    deadline = min(upper, forecast_end)
    if deadline <= lower:
        return [], "insufficient_forecast"
    times = sorted({lower, *pd.date_range(lower.ceil("15min"), deadline, freq="15min", inclusive="left")})
    router = source.router
    if finish_coordinates is None:
        if distance * 0.90 * 3.6 / speed > (upper - lower).total_seconds():
            return [], "too_late"
        start = finish = router.snap(coordinates, "A")
        paths = [prepare(source, path, laps) for laps, path, _ in candidates(router, start, distance, max_laps)]
        if not paths:
            raise RouteError("No loop found within 10% of the requested distance. Try another start or distance.")
    else:
        start, finish = router.endpoints(coordinates, finish_coordinates)
        paths = ab_candidates(source, start, finish, times, upper, speed, limit)
        if not paths:
            return [], "too_late"

    durations = [(path, pd.Timedelta(seconds=path.length * 3.6 / speed)) for path in paths]
    soonest_end = lower + min(duration for _, duration in durations)
    if soonest_end > upper:
        return [], "too_late"
    if soonest_end > forecast_end:
        return [], "insufficient_forecast"

    shape = lru_cache(maxsize=None)(lambda path, laps: measure_loop(router, path, laps))
    winners = []
    for departure in times:
        scored = []
        for path, duration in durations:
            arrival = departure + duration
            if arrival > deadline:
                continue
            score = source.score_intervals(path.intervals, path.length, departure, speed)
            if score["exposure"] is not None and score["reliable_pct"] >= 99.999:
                scored.append((score["exposure"], arrival, path, score))
        if not scored:
            continue
        minimum = min(item[0] for item in scored)
        if distance is not None:
            close = (item for item in scored if item[0] <= minimum * (1 + EXPOSURE_TOLERANCE))

            def loop_rank(item):
                turns, straight = shape(item[2].path, item[2].laps)
                return turns, -straight, item[0], abs(item[2].length - distance)

            dose, arrival, chosen, score = min(close, key=loop_rank)
        else:
            dose, arrival, chosen, score = min(scored, key=lambda item: (item[0], item[1]))
        winners.append((dose, departure, arrival, chosen, score))

    options = []
    selected_times = []
    available = clock() if clock is not None else lower
    if available + min(duration for _, duration in durations) > upper:
        return [], "too_late"
    for _, departure, arrival, candidate, score in sorted(winners, key=lambda item: item[:3]):
        if departure < available:
            continue
        if any(departure < end + HOUR and arrival + HOUR > begin for begin, end in selected_times):
            continue
        route = router.feature(candidate.path * max(1, candidate.laps), start, finish, speed)
        route["properties"].update(score)
        if candidate.laps:
            coordinates = route["geometry"]["coordinates"]
            coordinates[-1] = coordinates[0].copy()
            route["properties"].update(laps=candidate.laps, lap_distance_m=candidate.length / candidate.laps,
                                       deviation_pct=100 * (candidate.length - distance) / distance,
                                       turns=shape(candidate.path, candidate.laps)[0])
        options.append({"departure_utc": departure.isoformat(), "arrival_utc": arrival.ceil("s").isoformat(),
                        "route": route})
        selected_times.append((departure, arrival))
        if len(options) == 3:
            break
    return options, "optimized" if options else "insufficient_coverage"
