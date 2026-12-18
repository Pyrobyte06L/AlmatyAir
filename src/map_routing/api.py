"""Локальное демо карты и базовой маршрутизации."""

import json
from functools import lru_cache
from math import isfinite
from pathlib import Path
from threading import Lock
from typing import Literal

import geopandas as gpd
import osmnx as ox
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, Field

from src import config
from src.map_routing.basemap import BASEMAP, Basemap
from src.map_routing.distance import DistanceLimit
from src.map_routing.exposure import Exposure
from src.map_routing.loops import plan_loop
from src.map_routing.release import DIRECTORY, RELEASE, TO_METRES, TO_WGS84, utc_hour
from src.map_routing.routing import SPEED_KMH, RouteError, Router
from src.map_routing.streets import PROFILES

app = FastAPI(title="AlmatyAir Map")
ROUTER_LOAD = Lock()


class PointInput(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)

    @property
    def coordinates(self):
        return self.lon, self.lat


class RouteInput(BaseModel):
    start: PointInput
    end: PointInput
    profile: Literal["walk", "run", "bike"] = "walk"
    speed_kmh: float | None = Field(default=None, ge=1, le=50)


class DistanceInput(BaseModel):
    mode: Literal["max", "around"]
    km: float = Field(gt=0, le=50)


class ComparisonInput(RouteInput):
    departure_utc: AwareDatetime
    distance: DistanceInput | None = None


class LoopInput(BaseModel):
    start: PointInput
    profile: Literal["walk", "run", "bike"] = "walk"
    speed_kmh: float | None = Field(default=None, ge=1, le=50)
    departure_utc: AwareDatetime
    distance_km: float = Field(ge=0.3, le=50)
    max_laps: int = Field(default=3, ge=1, le=3)


@lru_cache(maxsize=1)
def release():
    try:
        return pd.read_parquet(RELEASE)
    except FileNotFoundError as exc:
        raise HTTPException(503, "Map release unavailable. Prepare a release first.") from exc


def router(mode):
    # Два запроса при первой отрисовке не должны одновременно читать большой граф.
    with ROUTER_LOAD:
        return load_router(mode)


@lru_cache(maxsize=2)
def load_router(mode):
    path = DIRECTORY / f"{mode}.graphml"
    if not path.exists():
        raise HTTPException(503, f"Street network unavailable for {mode}.")
    return Router(ox.load_graphml(path))


@app.get("/health")
def health():
    data = release()
    first = data.iloc[0]
    south, west, north, east = config.ALMATY_BBOX
    return {
        "status": "ok",
        "map_bounds": [[south, west], [north, east]],
        "run_id": first.run_id,
        "grid_id": first.grid_id,
        "kind": first.kind,
        "issue": first.issue.isoformat(),
        "hours": [t.isoformat() for t in data.time_utc.drop_duplicates()],
        "profiles": [p for p, mode in PROFILES.items() if (DIRECTORY / f"{mode}.graphml").exists()],
    }


@app.get("/map")
def map_layer(time_utc: str | None = None):
    data = release()
    try:
        hour = utc_hour(time_utc) if time_utc else data.time_utc.iloc[0]
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return map_at(hour)


@lru_cache(maxsize=4)
def map_at(hour):
    data = release()
    frame = data[data.time_utc.eq(hour)]
    if frame.empty:
        raise HTTPException(404, "This hour is outside the active release.")
    features = []
    for row in frame.itertuples(index=False):
        x, y = TO_METRES.transform(row.lon, row.lat)
        ring = [
            list(TO_WGS84.transform(x + dx, y + dy))
            for dx, dy in [(-250, -250), (250, -250), (250, 250), (-250, 250), (-250, -250)]
        ]
        properties = {
            "cell_id": int(row.location_id),
            "pm25": round(float(row.pm25), 1) if pd.notna(row.pm25) else None,
            "support": int(row.support),
            "coverage": row.coverage,
        }
        features.append({
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [ring]},
            "properties": properties,
        })
    return {
        "type": "FeatureCollection",
        "run_id": frame.run_id.iloc[0],
        "time_utc": hour.isoformat(),
        "features": features,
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


@lru_cache(maxsize=2)
def estimator(mode):
    return Exposure(router(mode), release())


@app.post("/route/loop")
def loop(request: LoopInput):
    departure = pd.Timestamp(request.departure_utc).tz_convert("UTC")
    source = estimator(PROFILES[request.profile])
    if departure.floor("h") not in source.hours:
        raise HTTPException(422, "Choose a departure hour from the active map release.")
    speed = request.speed_kmh if request.speed_kmh is not None else SPEED_KMH[request.profile]
    try:
        result = plan_loop(source, request.start.coordinates, request.distance_km * 1000,
                           request.max_laps, departure, speed)
    except RouteError as exc:
        raise HTTPException(422, str(exc)) from exc
    result["run_id"] = release().run_id.iloc[0]
    return result


@app.post("/route/compare")
def compare(request: ComparisonInput):
    departure = pd.Timestamp(request.departure_utc).tz_convert("UTC")
    source = estimator(PROFILES[request.profile])
    if departure.floor("h") not in source.hours:
        raise HTTPException(422, "Choose a departure hour from the active map release.")
    speed = request.speed_kmh if request.speed_kmh is not None else SPEED_KMH[request.profile]
    try:
        distance = DistanceLimit(request.distance.mode, request.distance.km * 1000) if request.distance else None
        result = source.compare(request.start.coordinates, request.end.coordinates, departure, speed, distance)
    except RouteError as exc:
        raise HTTPException(422, str(exc)) from exc
    result["run_id"] = release().run_id.iloc[0]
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


app.mount("/", StaticFiles(directory=Path(__file__).with_name("web"), html=True), name="web")
