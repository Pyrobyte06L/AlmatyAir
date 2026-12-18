"""Локальное демо карты и базовой маршрутизации."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

import osmnx as ox
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.map_routing.release import DIRECTORY, RELEASE, TO_METRES, TO_WGS84, utc_hour
from src.map_routing.routing import SPEED_KMH, RouteError, Router
from src.map_routing.streets import PROFILES

app = FastAPI(title="AlmatyAir Map")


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


@lru_cache(maxsize=1)
def release():
    try:
        return pd.read_parquet(RELEASE)
    except FileNotFoundError as exc:
        raise HTTPException(503, "Map release unavailable. Prepare a release first.") from exc


@lru_cache(maxsize=2)
def router(mode):
    path = DIRECTORY / f"{mode}.graphml"
    if not path.exists():
        raise HTTPException(503, f"Street network unavailable for {mode}.")
    return Router(ox.load_graphml(path))


@app.get("/health")
def health():
    data = release()
    first = data.iloc[0]
    return {
        "status": "ok",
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


@app.get("/streets")
@lru_cache(maxsize=1)
def streets():
    # Геометрия из кэша графа служит локальной подложкой при показе без интернета.
    graph = router("walk")
    paths = [[], []]
    seen = set()
    for (u, v, key), line in graph.lines.items():
        fingerprint = line.normalize().wkb
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        tags = graph.graph[u][v][key].get("highway", [])
        tags = [tags] if isinstance(tags, str) else tags
        main = int(any(tag in {"primary", "secondary", "tertiary"} for tag in tags))
        simplified = line.simplify(1.5)
        paths[main].append([list(TO_WGS84.transform(x, y)) for x, y in simplified.coords])
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"main": bool(main)},
                "geometry": {"type": "MultiLineString", "coordinates": lines},
            }
            for main, lines in enumerate(paths) if lines
        ],
    }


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
