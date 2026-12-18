"""Локальное демо карты и базовой маршрутизации."""

from functools import lru_cache
from math import isfinite
from pathlib import Path
from threading import Lock
from typing import Literal

import osmnx as ox
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, Field
from shapely import box

from src import config
from src.map_routing.exposure import Exposure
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


class ComparisonInput(RouteInput):
    departure_utc: AwareDatetime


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


def street_class(tags):
    tags = {tags} if isinstance(tags, str) else set(tags)
    if tags & {"motorway", "trunk", "primary", "secondary", "primary_link", "secondary_link"}:
        return 0
    if tags & {"tertiary", "tertiary_link", "residential", "unclassified", "living_street"}:
        return 1
    return 2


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
    streets = router("walk")
    level = {"overview": 0, "streets": 1, "paths": 2}[detail]
    paths = [[], [], []]
    names = {}
    seen = set()
    if area:
        west, south, east, north = area
        corners = [TO_METRES.transform(x, y) for x in (west, east) for y in (south, north)]
        x, y = zip(*corners)
        indices = streets.index.query(box(min(x), min(y), max(x), max(y)), predicate="intersects")
        edges = (streets.keys[index] for index in indices)
    else:
        edges = iter(streets.lines)
    for edge in edges:
        u, v, key = edge
        line = streets.lines[edge]
        attributes = streets.graph[u][v][key]
        group = street_class(attributes.get("highway", []))
        if group > level:
            continue
        fingerprint = line.normalize().wkb
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        simplified = line.simplify([7, 3, 1.5][level])
        lon, lat = TO_WGS84.transform(*zip(*simplified.coords))
        paths[group].append(list(zip(lon, lat)))
        name = attributes.get("name")
        if level > 0 and group < 2 and isinstance(name, str) and line.length >= 100:
            old = names.get(name)
            if old is None or line.length > old[0]:
                point = line.interpolate(0.5, normalized=True)
                names[name] = (line.length, TO_WGS84.transform(point.x, point.y))
    if not hasattr(streets, "bounds"):
        nodes = streets.graph.nodes.values()
        x = [node["x"] for node in nodes]
        y = [node["y"] for node in nodes]
        west, south = TO_WGS84.transform(min(x), min(y))
        east, north = TO_WGS84.transform(max(x), max(y))
        streets.bounds = [[south, west], [north, east]]
    return {
        "type": "FeatureCollection",
        "bounds": streets.bounds,
        "labels": [
            {"name": name, "coordinates": coordinates}
            for name, (_, coordinates) in sorted(names.items(), key=lambda item: -item[1][0])[:70]
        ],
        "features": [
            {
                "type": "Feature",
                "properties": {"class": group},
                "geometry": {"type": "MultiLineString", "coordinates": lines},
            }
            for group, lines in enumerate(paths) if lines
        ],
    }


@lru_cache(maxsize=2)
def estimator(mode):
    return Exposure(router(mode), release())


@app.post("/route/compare")
def compare(request: ComparisonInput):
    departure = pd.Timestamp(request.departure_utc).tz_convert("UTC")
    source = estimator(PROFILES[request.profile])
    if departure.floor("h") not in source.hours:
        raise HTTPException(422, "Choose a departure hour from the active map release.")
    speed = request.speed_kmh if request.speed_kmh is not None else SPEED_KMH[request.profile]
    try:
        result = source.compare(request.start.coordinates, request.end.coordinates, departure, speed)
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
