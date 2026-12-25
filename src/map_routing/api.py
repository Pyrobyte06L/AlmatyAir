"""Карта выпусков PM2.5 и расчёт маршрутов."""

import json
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import lru_cache
from math import isfinite
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Annotated, Literal

import geopandas as gpd
import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, Field

from src import config
from src.map_routing.basemap import BASEMAP, Basemap
from src.map_routing.best_time import find_options, search_day
from src.map_routing.distance import DistanceLimit
from src.map_routing.exposure import CELL_SIZE, Exposure
from src.map_routing import place, tiles
from src.map_routing.loops import plan_loop
from src.map_routing.release import DIRECTORY, HOUR, RELEASE, TO_METRES, TO_WGS84, utc_hour
from src.map_routing.routing import SPEED_KMH, RouteError, Router
from src.map_routing.street_cache import load_graph
from src.map_routing.streets import PROFILES

ROUTER_LOAD = Lock()
RELEASE_LOAD = Lock()
ESTIMATOR_LOAD = {mode: Lock() for mode in PROFILES.values()}
RELEASE_CHECK_SECONDS = 10


def preload_routers():
    # Без графов карта и прогноз работают, поэтому ошибка здесь не должна останавливать сервис.
    for mode in dict.fromkeys(PROFILES.values()):
        try:
            router(mode)
        except Exception:
            logging.getLogger("uvicorn.error").exception("Street network %s was not preloaded", mode)


def prepare_estimators():
    current = snapshot()
    for mode in ESTIMATOR_LOAD:
        try:
            estimator(mode, current)
        except Exception:
            logging.getLogger("uvicorn.error").exception("Route estimates for %s were not prepared", mode)


def warm_up(stop):
    # Новый выпуск готовим для маршрутов сразу, как updater его опубликовал, а не на первом запросе.
    preload_routers()
    prepared = None
    while not stop.is_set():
        try:
            version = release_version()
            if version != prepared:
                prepared = version
                prepare_estimators()
        except FileNotFoundError:
            pass  # Первого выпуска ещё нет, ждём
        except Exception:
            logging.getLogger("uvicorn.error").exception("The map release was not prepared for routing")
        stop.wait(RELEASE_CHECK_SECONDS)


@asynccontextmanager
async def lifespan(_app):
    # Готовим данные в фоне: сайт открывается сразу, а первый маршрут не ждёт полной загрузки.
    stop = Event()
    Thread(target=warm_up, args=(stop,), name="warm-up", daemon=True).start()
    yield
    stop.set()


app = FastAPI(title="AlmatyAir Map", lifespan=lifespan)
# Сетка PM2.5 в JSON сжимается примерно в 8 раз. Картинки и шрифты Starlette не трогает
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)
app.include_router(tiles.router)


class PointInput(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)

    @property
    def coordinates(self):
        return self.lon, self.lat


class Reason(BaseModel):
    # Группа признаков модели и её вклад в прогноз, µg/m³: плюс поднимает, минус опускает
    text: str
    effect: float


class ForecastHour(BaseModel):
    time_utc: AwareDatetime
    pm25: float | None
    coverage: Literal["reliable", "weak", "missing"]
    support: int
    reasons: list[Reason] = []


class DayForecast(BaseModel):
    date: str
    pm25: float | None


class PointForecast(BaseModel):
    run_id: str
    issue: AwareDatetime
    cell_id: int
    hours: list[ForecastHour]
    days: list[DayForecast] = []


class AreaCluster(BaseModel):
    id: int
    name: str


class AddressScore(BaseModel):
    cell_id: int
    year_mean: float | None
    winter_mean: float | None
    cleaner_than_pct: int | None
    cluster: AreaCluster | None
    period_start: AwareDatetime
    period_end: AwareDatetime


class RouteStart(BaseModel):
    start: PointInput
    profile: Literal["walk", "run", "bike"] = "walk"
    speed_kmh: float | None = Field(default=None, ge=1, le=50)


class RouteInput(RouteStart):
    end: PointInput


class DistanceInput(BaseModel):
    mode: Literal["max", "around"]
    km: float = Field(gt=0, le=50)


class ComparisonInput(RouteInput):
    departure_utc: AwareDatetime
    run_id: str | None = None
    distance: DistanceInput | None = None


class LoopRoute(RouteStart):
    distance_km: float = Field(ge=0.3, le=50)
    max_laps: int = Field(default=3, ge=1, le=3)


class LoopInput(LoopRoute):
    departure_utc: AwareDatetime
    run_id: str | None = None


class ScheduledLoop(LoopRoute):
    type: Literal["loop"]


class ScheduledComparison(RouteInput):
    type: Literal["point-to-point"]
    distance: DistanceInput | None = None


class BestTimeInput(BaseModel):
    day: Literal["today", "tomorrow"] = "today"
    include_overnight: bool = False
    run_id: str | None = None
    route: Annotated[ScheduledLoop | ScheduledComparison, Field(discriminator="type")]


class ReleaseChanged(RuntimeError):
    pass


@dataclass(eq=False)
class MapRelease:
    frame: pd.DataFrame


def release_version():
    stamp = RELEASE.stat()
    return stamp.st_ino, stamp.st_mtime_ns, stamp.st_size


@lru_cache(maxsize=2)
def release(version):
    # Parquet публикуется атомарной заменой, поток читает целый выпуск.
    frame = pd.read_parquet(RELEASE)
    if release_version() != version:
        raise ReleaseChanged
    return MapRelease(frame)


def snapshot(requested_run=None):
    try:
        for _ in range(3):
            version = release_version()
            try:
                # Без блокировки фон и запрос могли бы прочитать выпуск дважды и готовить разные копии.
                with RELEASE_LOAD:
                    current = release(version)
            except ReleaseChanged:
                continue
            if requested_run is not None and current.frame.run_id.iloc[0] != requested_run:
                raise HTTPException(409, "A new map release is available. Choose the departure time again.")
            return current
    except FileNotFoundError as exc:
        raise HTTPException(503, "Map release unavailable. Prepare a release first.") from exc
    raise HTTPException(503, "Changing map release. Try again in a moment.")


def earliest_start(metadata, now=None):
    if metadata.get("forecast_mode") != "live":
        return None
    now = pd.Timestamp.now(tz="UTC") if now is None else now
    return max(now, pd.Timestamp(metadata["published_at"])).ceil("min")


def router(mode):
    # Два запроса при первой отрисовке не должны одновременно читать большой граф.
    with ROUTER_LOAD:
        return load_router(mode)


@lru_cache(maxsize=2)
def load_router(mode):
    path = DIRECTORY / f"{mode}.graphml"
    if not path.exists():
        raise HTTPException(503, f"Street network unavailable for {mode}.")
    return Router(load_graph(path))


@app.get("/health")
def health():
    data = snapshot().frame
    first = data.iloc[0]
    south, west, north, east = config.ALMATY_BBOX
    earliest = earliest_start(first)
    visible_hours = data.time_utc.drop_duplicates()
    departure_hours = visible_hours if earliest is None else visible_hours[visible_hours + HOUR > earliest]
    metadata = {key: first.get(key) for key in (
        "forecast_mode", "model", "model_source", "methods", "published_at",
        "latest_observation", "geography_source", "weather_runs",
    )}
    return {
        "status": "ok",
        "map_bounds": [[south, west], [north, east]],
        "run_id": first.run_id,
        "grid_id": first.grid_id,
        "kind": first.kind,
        "issue": first.issue.isoformat(),
        "hours": [t.isoformat() for t in visible_hours],
        "departure_hours": [t.isoformat() for t in departure_hours],
        "earliest_start": earliest.isoformat() if earliest is not None else None,
        "valid_until": (visible_hours.max() + HOUR).isoformat(),
        **metadata,
        "profiles": [p for p, mode in PROFILES.items() if (DIRECTORY / f"{mode}.graphml").exists()],
    }


@app.get("/forecast/summary")
def forecast_summary(run_id: str | None = None):
    """Hourly city medians across grid cells with available PM2.5 estimates."""
    frame = snapshot(run_id).frame
    first = frame.iloc[0]
    if first.kind != "forecast":
        raise HTTPException(503, "Forecast release unavailable.")
    # При отсутствии всех оценок оставляем разрыв на графике, а не ноль.
    south, west, north, east = config.ALMATY_BBOX
    medians = frame.groupby("time_utc")["pm25"].median()
    return {
        "run_id": first.run_id,
        "issue": first.issue.isoformat(),
        "map_bounds": [[south, west], [north, east]],
        "hours": [
            {"time_utc": hour.isoformat(), "pm25": round(float(value), 1) if pd.notna(value) else None}
            for hour, value in medians.items()
        ],
    }


@app.get("/map")
def map_layer(time_utc: str | None = None, run_id: str | None = None):
    current = snapshot(run_id)
    try:
        hour = utc_hour(time_utc) if time_utc else current.frame.time_utc.iloc[0]
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return map_at(hour, current)


def cell_ring(lon, lat):
    # Квадрат 500 × 500 м вокруг центра ячейки, в координатах WGS84
    x, y = TO_METRES.transform(lon, lat)
    half = CELL_SIZE / 2
    return [
        list(TO_WGS84.transform(x + dx, y + dy))
        for dx, dy in [(-half, -half), (half, -half), (half, half), (-half, half), (-half, -half)]
    ]


@lru_cache(maxsize=4)
def map_at(hour, current):
    data = current.frame
    frame = data[data.time_utc.eq(hour)]
    if frame.empty:
        raise HTTPException(404, "This hour is outside the active release.")
    features = []
    for row in frame.itertuples(index=False):
        properties = {
            "cell_id": int(row.location_id),
            "pm25": round(float(row.pm25), 1) if pd.notna(row.pm25) else None,
            "support": int(row.support),
            "coverage": row.coverage,
        }
        features.append({
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [cell_ring(row.lon, row.lat)]},
            "properties": properties,
        })
    return {
        "type": "FeatureCollection",
        "run_id": frame.run_id.iloc[0],
        "time_utc": hour.isoformat(),
        "features": features,
    }


def cell_at(cells, lat, lon):
    """Ячейка 500 м, в которую попадает точка: её id и центр в метрах. Вне сетки — 404."""
    x, y = TO_METRES.transform(lon, lat)
    cell_x, cell_y = TO_METRES.transform(cells.lon.to_numpy(), cells.lat.to_numpy())
    dx, dy = abs(cell_x - x), abs(cell_y - y)
    half = CELL_SIZE / 2 + 1e-6  # Погрешность обратного преобразования на границе ячейки.
    inside = (dx <= half) & (dy <= half)
    if not inside.any():
        raise HTTPException(404, "This point is outside the forecast grid.")
    nearest = (dx[inside] ** 2 + dy[inside] ** 2).argmin()
    cell_id = int(cells.loc[inside, "location_id"].iloc[nearest])
    return cell_id, cell_x[inside][nearest], cell_y[inside][nearest]


@app.get("/forecast", responses={404: {"description": "Point outside the forecast grid"},
                                409: {"description": "Requested map release is stale"},
                                503: {"description": "Forecast release unavailable"}})
def point_forecast(
    lat: Annotated[float, Query(ge=-90, le=90)],
    lon: Annotated[float, Query(ge=-180, le=180)],
    run_id: str | None = None,
) -> PointForecast:
    """Hourly PM2.5 forecast for the grid cell containing the point, with reasons and days 3–7 when available."""
    data = snapshot(run_id).frame
    first = data.iloc[0]
    if first.kind != "forecast":
        raise HTTPException(503, "Forecast release unavailable.")

    # Ищем именно содержащую точку ячейку, чтобы не переносить прогноз через пробелы сетки.
    cell_id, x, y = cell_at(data.drop_duplicates("location_id"), lat, lon)
    rows = data.loc[data.location_id.eq(cell_id)].sort_values("time_utc")

    # Причины и дни 3–7 updater считает вместе с выпуском. Если они от другого выпуска, не показываем
    reasons = place.extras(place.REASONS, first.run_id)
    by_hour = place.point_reasons(reasons, x, y) if reasons is not None else {}
    days = place.extras(place.DAYS, first.run_id)
    return PointForecast(
        run_id=first.run_id,
        issue=first.issue,
        cell_id=cell_id,
        hours=[
            ForecastHour(
                time_utc=row.time_utc,
                pm25=round(float(row.pm25), 1) if pd.notna(row.pm25) else None,
                coverage=row.coverage,
                support=row.support,
                reasons=by_hour.get(int((row.time_utc - first.issue) / HOUR), []),
            )
            for row in rows.itertuples(index=False)
        ],
        days=place.point_days(days, x, y) if days is not None else [],
    )


def area_table():
    try:
        return place.area_table()
    except FileNotFoundError as exc:
        raise HTTPException(503, "Area statistics are unavailable: the observation archive or clusters.joblib is missing.") from exc


@app.get("/address-score", responses={404: {"description": "Point outside the grid"},
                                      503: {"description": "Area statistics unavailable"}})
def address_score(
    lat: Annotated[float, Query(ge=-90, le=90)],
    lon: Annotated[float, Query(ge=-180, le=180)],
) -> AddressScore:
    """Average PM2.5 over the last year and winter for the cell, its rank in the city and its district type."""
    table = area_table()
    cell_id, _, _ = cell_at(table.reset_index(), lat, lon)
    row = table.loc[cell_id]
    start, end = table.attrs["period"]

    def value(v):
        return round(float(v), 1) if pd.notna(v) else None

    return AddressScore(
        cell_id=cell_id,
        year_mean=value(row.year),
        winter_mean=value(row.winter),
        cleaner_than_pct=int(row.cleaner_than) if pd.notna(row.cleaner_than) else None,
        cluster=AreaCluster(id=int(row.cluster), name=row.cluster_name) if pd.notna(row.cluster) else None,
        period_start=start,
        period_end=end,
    )


@app.get("/clusters", responses={503: {"description": "Area statistics unavailable"}})
def clusters():
    """District types from KMeans as GeoJSON cells: cluster 0 is the cleanest type."""
    return clusters_layer(id(area_table()))


@lru_cache(maxsize=1)
def clusters_layer(_table_id):
    table = place.area_table()
    labelled = table[table.cluster.notna()]
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [cell_ring(row.lon, row.lat)]},
                "properties": {"cell_id": int(cell_id), "cluster": int(row.cluster), "name": row.cluster_name},
            }
            for cell_id, row in labelled.iterrows()
        ],
    }


@lru_cache(maxsize=1)
def basemap():
    if not BASEMAP.exists():
        raise HTTPException(503, "Street basemap unavailable. Prepare it from an OSM extract.")
    return Basemap(gpd.read_parquet(BASEMAP))


@lru_cache(maxsize=1)
def routing_bounds():
    metadata = DIRECTORY / "routing_bounds.json"
    if metadata.exists():
        west, south, east, north = json.loads(metadata.read_text())
        return [[south, west], [north, east]]
    # Ранее подготовленные графы можно использовать без пересборки.
    for mode in ("walk", "bike"):
        if (DIRECTORY / f"{mode}.graphml").exists():
            nodes = router(mode).graph.nodes.values()
            x = [node["x"] for node in nodes]
            y = [node["y"] for node in nodes]
            lon, lat = TO_WGS84.transform(x, y)
            return [[min(lat), min(lon)], [max(lat), max(lon)]]
    return None


@app.get("/streets")
def streets(detail: Literal["overview", "streets", "paths"] = "overview", bbox: str | None = None):
    try:
        area = tuple(map(float, bbox.split(","))) if bbox else None
        if area is not None:
            west, south, east, north = area
            if not all(map(isfinite, area)) or not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
                raise ValueError
    except ValueError as exc:
        raise HTTPException(422, "Use a bounding box in west,south,east,north order.") from exc
    return streets_at(detail, area)


@lru_cache(maxsize=8)
def streets_at(detail, area):
    result = basemap().collection(detail, area)
    result["bounds"] = routing_bounds()
    return result


def estimator(mode, current):
    # Запрос во время фоновой подготовки ждёт её, а не строит то же самое второй раз.
    with ESTIMATOR_LOAD[mode]:
        return build_estimator(mode, current)


@lru_cache(maxsize=4)
def build_estimator(mode, current):
    return Exposure(router(mode), current.frame)


@app.post("/route/best-time")
def best_time(request: BestTimeInput):
    current = snapshot(request.run_id)
    frame = current.frame
    first = frame.iloc[0]
    now = pd.Timestamp.now(tz="UTC")
    earliest = earliest_start(first, now)
    forecast_end = frame.time_utc.max() + HOUR
    if first.kind != "forecast" or earliest is None or forecast_end <= now:
        raise HTTPException(503, "A current live forecast is required.")
    lower, upper = search_day(now, earliest, request.day, request.include_overnight)
    first_forecast = max(lower, frame.time_utc.min())
    route = request.route
    speed = route.speed_kmh if route.speed_kmh is not None else SPEED_KMH[route.profile]
    if lower >= upper:
        options, status = [], "too_late"
    elif first_forecast >= min(upper, forecast_end):
        options, status = [], "insufficient_forecast"
    else:
        lower = first_forecast
        source = estimator(PROFILES[route.profile], current)
        def clock():
            return pd.Timestamp.now(tz="UTC")

        try:
            if isinstance(route, ScheduledLoop):
                options, status = find_options(source, route.start.coordinates, None, speed,
                                               lower, upper, forecast_end,
                                               distance=route.distance_km * 1000, max_laps=route.max_laps, clock=clock)
            else:
                distance = DistanceLimit(route.distance.mode, route.distance.km * 1000) if route.distance else None
                options, status = find_options(source, route.start.coordinates, route.end.coordinates, speed,
                                               lower, upper, forecast_end, limit=distance, clock=clock)
        except RouteError as exc:
            raise HTTPException(422, str(exc)) from exc
    methods = (first.get("methods") or "").split(",")
    return {"run_id": first.run_id, "day": request.day, "status": status, "options": options,
            "methods": [method.strip() for method in methods if method.strip()],
            "forecast_end_utc": forecast_end.isoformat(),
            "partial_forecast": forecast_end < upper,
            "suggested_day": "tomorrow" if request.day == "today" and status == "too_late" else None}


def route_context(request):
    departure = pd.Timestamp(request.departure_utc).tz_convert("UTC")
    current = snapshot(request.run_id)
    first = current.frame.iloc[0]
    earliest = earliest_start(first)
    if earliest is not None and departure < earliest:
        raise HTTPException(422, "The departure time has passed. Select a later time.")
    source = estimator(PROFILES[request.profile], current)
    if departure.floor("h") not in source.hours:
        raise HTTPException(422, "Choose a departure hour from the active map release.")
    return departure, source, first.run_id


@app.post("/route/loop")
def loop(request: LoopInput):
    departure, source, run_id = route_context(request)
    speed = request.speed_kmh if request.speed_kmh is not None else SPEED_KMH[request.profile]
    try:
        result = plan_loop(source, request.start.coordinates, request.distance_km * 1000,
                           request.max_laps, departure, speed)
    except RouteError as exc:
        raise HTTPException(422, str(exc)) from exc
    result["run_id"] = run_id
    return result


@app.post("/route/compare")
def compare(request: ComparisonInput):
    departure, source, run_id = route_context(request)
    speed = request.speed_kmh if request.speed_kmh is not None else SPEED_KMH[request.profile]
    try:
        distance = DistanceLimit(request.distance.mode, request.distance.km * 1000) if request.distance else None
        result = source.compare(request.start.coordinates, request.end.coordinates, departure, speed, distance)
    except RouteError as exc:
        raise HTTPException(422, str(exc)) from exc
    result["run_id"] = run_id
    return result


@app.post("/route")
def route(request: RouteInput):
    speed = request.speed_kmh if request.speed_kmh is not None else SPEED_KMH[request.profile]
    try:
        feature = router(PROFILES[request.profile]).shortest(
            request.start.coordinates, request.end.coordinates, speed
        )
    except RouteError as exc:
        raise HTTPException(422, str(exc)) from exc
    feature["properties"]["profile"] = request.profile
    return feature


@app.get("/evaluation/range")
def evaluation_range():
    from src.map_routing.evaluation import report_range

    try:
        return report_range()
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc




@app.get("/evaluation/cells")
def evaluation_cells(target: AwareDatetime, horizon: int = Query(ge=1, le=48)):
    from src.map_routing.evaluation import cell_metrics, compare_hour

    try:
        hour = utc_hour(target)
        if hour + HOUR > pd.Timestamp.now(tz="UTC"):
            raise ValueError("Choose a completed historical hour.")
        data, issue, latest, methods, weather = compare_hour(hour, horizon)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc

    def value(v):
        return round(float(v), 1) if pd.notna(v) else None

    # Ячейки без наблюдения и без прогноза не отдаём
    data = data.dropna(subset=["observed", "forecast"], how="all")
    features = []
    for cell_id, row in data.iterrows():
        observed, forecast = value(row.observed), value(row.forecast)
        error = round(forecast - observed, 1) if observed is not None and forecast is not None else None
        features.append({
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [cell_ring(row.lon, row.lat)]},
            "properties": {"cell_id": int(cell_id), "observed": observed, "forecast": forecast, "error": error},
        })
    return {
        "type": "FeatureCollection",
        "issue": issue.isoformat(),
        "target": hour.isoformat(),
        "latest": latest.isoformat(),
        "methods": methods,
        "weather": weather,
        "metrics": cell_metrics(data),
        "features": features,
    }
    
# Собранный сайт на React. В Docker он собирается вместе с образом, локально — командой npm run build
# в папке frontend. Без сборки работает только API, а сайт для разработки запускается через npm run dev.
SITE = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if SITE.exists():
    app.mount("/", StaticFiles(directory=SITE, html=True), name="site")
