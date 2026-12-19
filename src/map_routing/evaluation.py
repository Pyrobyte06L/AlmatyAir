"""Локальный ретропрогон и парные карты наблюдений и прогноза."""

import base64
from functools import lru_cache
from io import BytesIO
from threading import Lock

import geopandas as gpd
import numpy as np
import pandas as pd
import requests
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.collections import LineCollection, PatchCollection
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle

from src import config
from src.collectors.weather import PARAMS, fetch, unpack
from src.features.forecast import load_runs
from src.map_routing.basemap import BASEMAP
from src.map_routing.forecast import ISSUE_DELAY, observations
from src.map_routing.observations import RECENT, atomic_parquet, default_archive, read_network
from src.map_routing.release import DIRECTORY, HOUR, TO_METRES
from src.map_routing.team_artifacts import GEOGRAPHY
from src.models.inference import infer, load, make_builder, spatial_grid

WEATHER_DIR = DIRECTORY / "replay_weather"
VIEWS = {"city": config.ALMATY_BBOX, "zhandosov": (43.200, 76.841, 43.242, 76.926)}
COLORS = ListedColormap(["#2d896e", "#86a956", "#e5c45e", "#da8655", "#ad537c"])
LEVELS = [0, 10, 25, 50, 100, 10000]
RENDER_LOCK = Lock()


def target_observations(archive, target=None):
    sources = [read_network(archive)]
    if RECENT.exists():
        sources.append(pd.read_parquet(RECENT, columns=["time_utc", "location_id", "pm25"]))
    values = pd.concat(sources, ignore_index=True).dropna(subset=["pm25"])
    if target is not None:
        values = values[values.time_utc.eq(target)]
    return values.drop_duplicates(["time_utc", "location_id"], keep="last")


def report_range():
    hours = target_observations(default_archive()).time_utc
    first_issue = pd.Timestamp(config.TEST_START, tz=config.TZ_LOCAL)
    hours = hours[hours.ge(first_issue + HOUR)]
    if hours.empty:
        raise ValueError("No usable AirGradient observations in the held-out period.")
    first = hours.min().tz_convert(config.TZ_LOCAL)
    last = hours.max().tz_convert(config.TZ_LOCAL)
    example = pd.Timestamp("2026-12-15T10:00", tz=config.TZ_LOCAL)
    selected = example if (hours == example).any() else last
    return {"first": first.date().isoformat(), "last": last.date().isoformat(),
            "date": selected.date().isoformat(), "hour": selected.hour}


def replay_weather(issue):
    # Историческая задержка IFS из плана. Эти файлы не используются живым обновлятором.
    latest = (issue + ISSUE_DELAY - 6 * HOUR).floor("6h")
    for init in (latest, latest - 6 * HOUR):
        label = f"{init:%Y%m%d%H}"
        dest = WEATHER_DIR / f"ifs_{label}.parquet"
        try:
            if not dest.exists():
                raw = config.RAW_DIR / "replay_weather" / f"ifs_{label}.json"
                params = dict(PARAMS, models="ecmwf_ifs", run=f"{init:%Y-%m-%dT%H:%M}", forecast_days=4)
                data = unpack(fetch(config.OPEN_METEO_RUNS, params, raw, attempts=1, timeout=12))
                atomic_parquet(data.assign(init_at=init, available_at=init + 6 * HOUR,
                                           weather_run_id=label), dest)
            return load_runs(path=dest)
        except (requests.RequestException, RuntimeError, ValueError):
            continue
    return None


def compare_hour(target, horizon):
    archive = default_archive()
    issue = target - horizon * HOUR
    if issue.tz_convert(config.TZ_LOCAL).date() < pd.Timestamp(config.TEST_START).date():
        raise ValueError("Choose an issue on or after 1 Oct 2026, the start of the held-out period.")
    actual = target_observations(archive, target)
    if actual.empty:
        raise ValueError("No usable AirGradient observations for this hour.")
    geo = pd.read_parquet(GEOGRAPHY).set_index("location_id")
    hourly, mapping = load("hourly"), load("mapping")
    sources = sorted(set(read_network(archive).location_id).intersection(geo.index).union(mapping["sources"]))
    # Фактический целевой срез остаётся отдельно от входа прогнозной модели.
    values, latest = observations(archive, issue, issue + ISSUE_DELAY, sources)
    weather = replay_weather(issue)
    _, builder = make_builder(issue, values, geo, weather)
    features, _, _, _ = builder.rows(pd.DatetimeIndex([issue]), horizon, metadata=True)
    pm25, methods, _ = infer(hourly, features)
    stations = pd.DataFrame({"location_id": values.columns, "time_utc": target, "pm25": pm25})
    reference = (actual.set_index("location_id").pm25.reindex(mapping["sources"])
                 .reset_index().assign(time_utc=target))
    if reference.pm25.count() == 0:
        raise ValueError("The mapping stations have no observations for this hour.")
    observed = spatial_grid(issue, reference, geo, None, mapping).set_index("location_id")
    predicted = spatial_grid(issue, stations, geo, weather, mapping).set_index("location_id")
    comparison = observed[["pm25"]].rename(columns={"pm25": "observed"})
    comparison = comparison.join(predicted.pm25.rename("forecast")).join(geo[["lat", "lon"]])
    if comparison.forecast.count() == 0:
        raise ValueError("The model returned no spatial estimates for this hour.")
    return comparison, issue, latest, ", ".join(sorted(set(methods) - {"missing"})), (
        ", ".join(sorted(features.loc[methods == "E6", "weather_run_id"].dropna().unique()))
    )


@lru_cache(maxsize=2)
def map_roads(view):
    south, west, north, east = VIEWS[view]
    x0, y0 = TO_METRES.transform(west, south)
    x1, y1 = TO_METRES.transform(east, north)
    frame = gpd.read_parquet(BASEMAP, filters=[("rank", "<=", 1 if view == "city" else 2)])
    frame = frame.cx[x0:x1, y0:y1]
    return (x0, x1, y0, y1), [list(geo.coords) for geo in frame.geometry]


def render_maps(data, view):
    bounds, roads = map_roads(view)
    x, y = TO_METRES.transform(data.lon.to_numpy(), data.lat.to_numpy())
    x0, x1, y0, y1 = bounds
    within = (x >= x0 - 250) & (x <= x1 + 250) & (y >= y0 - 250) & (y <= y1 + 250)
    # Общая маска исключает сравнение ячеек с разным покрытием.
    common = data.observed.notna() & data.forecast.notna() & within
    coords = list(zip(x[common], y[common]))
    images = {}
    with RENDER_LOCK:
        for label in ("observed", "forecast"):
            figure = Figure(figsize=(7.9, 5.5), layout="constrained", facecolor="#f5f7f3")
            axis = figure.subplots()
            axis.set_facecolor("#e5e9e6")
            cells = PatchCollection([Rectangle((a - 250, b - 250), 500, 500) for a, b in coords],
                                    cmap=COLORS, norm=BoundaryNorm(LEVELS, COLORS.N),
                                    edgecolor="#f5f7e8", linewidth=0.25)
            cells.set_array(data.loc[common, label].to_numpy())
            axis.add_collection(cells)
            axis.add_collection(LineCollection(roads, colors="#425458", linewidths=0.45, alpha=0.63))
            axis.set(xlim=(x0, x1), ylim=(y0, y1), aspect="equal", xticks=[], yticks=[])
            for spine in axis.spines.values():
                spine.set_visible(False)
            axis.text(.02, .025, "© OpenStreetMap contributors", transform=axis.transAxes, fontsize=7,
                      bbox=dict(facecolor="#f5f7f3", edgecolor="none", alpha=.85))
            image = BytesIO()
            FigureCanvasAgg(figure).print_png(image)
            images[label] = base64.b64encode(image.getvalue()).decode("ascii")
    error = data.loc[common, "forecast"] - data.loc[common, "observed"]
    return images, {"cells": int(common.sum()), "mae": round(float(error.abs().mean()), 1) if len(error) else None,
                    "observed_peak": round(float(data.loc[common, "observed"].max()), 1) if len(error) else None,
                    "forecast_peak": round(float(data.loc[common, "forecast"].max()), 1) if len(error) else None}
