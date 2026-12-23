"""Подготовка одного выпуска карты из наблюдений или результата inference.batch."""

import argparse
import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer
from shapely import box

from src import config
from src.collectors.osm import CRS, grid
from src.features.spatial import distances, interpolate

DIRECTORY = config.PROCESSED_DIR / "map_routing"
RELEASE = DIRECTORY / "release.parquet"
HOUR = pd.Timedelta(hours=1)
TO_WGS84 = Transformer.from_crs(CRS, 4326, always_xy=True)
TO_METRES = Transformer.from_crs(4326, CRS, always_xy=True)


def utc_hour(value):
    time = pd.Timestamp(value)
    if pd.isna(time) or time.tzinfo is None:
        raise ValueError("Use a timezone-aware timestamp on a UTC hour boundary.")
    time = time.tz_convert("UTC")
    if time != time.floor("h"):
        raise ValueError("Use a timezone-aware timestamp on a UTC hour boundary.")
    return time


def demo_cells():
    south, west, north, east = config.ALMATY_BBOX
    extent = gpd.GeoSeries([box(west, south, east, north)], crs=4326).to_crs(CRS).iloc[0]
    return grid(extent)


def observed_grid(observations, locations, hour=None, hours=1):
    if not 1 <= hours <= 49:
        raise ValueError("Expected 1–49 observation hours.")
    fields = pd.read_parquet(observations, filters=[("period", "=", "network")])
    fields = fields[["time_utc", "location_id", "pm25"]].dropna()
    if fields.empty:
        raise ValueError("The input has no hourly network observations.")
    fields["time_utc"] = pd.to_datetime(fields.time_utc, utc=True)
    counts = fields.groupby("time_utc").size()
    if hour is None:
        recent = counts[counts.index > counts.index.max() - 24 * HOUR]
        last = recent[recent.ge(recent.max() * 0.8)].index.max()
        hour = last - (hours - 1) * HOUR
    times = pd.date_range(utc_hour(hour), periods=hours, freq="h")
    window = fields[fields.time_utc.isin(times)]
    sites = pd.read_parquet(locations)[["location_id", "lat", "lon"]]
    sites = sites[sites.location_id.isin(window.location_id)].dropna().sort_values("location_id")
    if sites.empty:
        raise ValueError("No stations reported in the selected hours.")
    values = window.pivot(index="time_utc", columns="location_id", values="pm25")
    values = values.reindex(index=times, columns=sites.location_id)
    cells = demo_cells()
    layers = interpolate(values.to_numpy(), distances(cells, sites))
    frames = [
        cells.assign(time_utc=t, support=layers["support"][i], reliable=layers["reliable"][i],
                     pm25=layers["idw"][i])
        for i, t in enumerate(times)
    ]
    return pd.concat(frames, ignore_index=True), times[-1] + HOUR


def forecast_grid(grid_path, geography_path):
    prediction = pd.read_parquet(grid_path)[["location_id", "time_utc", "pm25", "support", "reliable"]]
    geography = pd.read_parquet(geography_path, columns=["location_id", "lat", "lon"])
    result = prediction.merge(geography, on="location_id", how="left", validate="m:1")
    if result[["lat", "lon"]].isna().any().any():
        raise ValueError("The forecast contains cells missing from geography.parquet.")
    return result


def save_release(frame, issue, kind, path=RELEASE, metadata=None, archive=None, stations=None):
    issue = utc_hour(issue)
    data = frame.copy()
    if data.empty or data.location_id.ge(0).any():
        raise ValueError("Expected a nonempty grid with negative cell IDs.")
    data["time_utc"] = data.time_utc.map(utc_hour)
    if data.duplicated(["time_utc", "location_id"]).any():
        raise ValueError("Duplicate hour and cell ID in this release.")
    signatures = data[["location_id", "lat", "lon"]].drop_duplicates().sort_values("location_id")
    if signatures.location_id.duplicated().any() or not np.isfinite(signatures[["lat", "lon"]]).all().all():
        raise ValueError("Expected one finite position per cell ID.")
    if any(data.groupby("time_utc").size().ne(len(signatures))):
        raise ValueError("Each hour must contain the same cells, including missing values.")
    if kind == "forecast" and not data.time_utc.between(issue, issue + 48 * HOUR).all():
        raise ValueError("Forecast times must fall within 0–48 hours of the issue.")
    data["pm25"] = data.pm25.where(np.isfinite(data.pm25) & data.pm25.ge(0))
    data["support"] = data.support.fillna(0).astype(int)
    data["coverage"] = np.select(
        [data.pm25.isna(), data.reliable.fillna(0).eq(1)], ["missing", "reliable"], default="weak"
    )
    data = data.drop(columns="reliable").sort_values(["time_utc", "location_id"]).reset_index(drop=True)
    data["issue"] = issue
    data["kind"] = kind
    for key, value in (metadata or {}).items():
        data[key] = value
    data["grid_id"] = hashlib.sha256(pd.util.hash_pandas_object(signatures, index=False).values.tobytes()).hexdigest()[:16]
    data["run_id"] = hashlib.sha256(pd.util.hash_pandas_object(data, index=False).values.tobytes()).hexdigest()[:16]
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".parquet", delete=False) as output:
        temporary = Path(output.name)
    pending = None
    try:
        data.to_parquet(temporary, index=False)
        if archive is not None:
            archive.mkdir(parents=True, exist_ok=True)
            archived = archive / f"{issue:%Y%m%dT%H}-{data.run_id.iloc[0]}.parquet"
            if stations is not None:
                # Записываем исходные строки M2 до переключения карты. Бэктест видит
                # только завершённые файлы, у которых уже опубликована карта.
                folder = archive / "stations"
                folder.mkdir(exist_ok=True)
                destination = folder / archived.name
                with NamedTemporaryFile(dir=folder, suffix=".pending", delete=False) as output:
                    pending = Path(output.name)
                snapshot = stations.drop(columns="reasons", errors="ignore").assign(
                    run_id=data.run_id.iloc[0], grid_id=data.grid_id.iloc[0], **metadata)
                snapshot.to_parquet(pending, index=False)
            try:
                archived.hardlink_to(temporary)
            except FileExistsError:
                pass
        temporary.replace(path)
        if pending is not None:
            pending.replace(destination)
    finally:
        if pending is not None and temporary.exists():
            pending.unlink(missing_ok=True)
        temporary.unlink(missing_ok=True)
    print(f"{kind}: {len(signatures)} cells, {data.time_utc.nunique()} hours, release {data.run_id.iloc[0]}")
    return data.run_id.iloc[0]


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="mode", required=True)
    observed = commands.add_parser("observed")
    observed.add_argument("--hour", help="First UTC hour, for example 2026-12-15T01:00Z")
    observed.add_argument("--hours", type=int, default=1, help="Number of consecutive observation hours.")
    observed.add_argument("--observations", type=Path, default=config.PROCESSED_DIR / "sensor_hourly.parquet")
    observed.add_argument("--locations", type=Path, default=config.PROCESSED_DIR / "locations.parquet")
    forecast = commands.add_parser("forecast")
    forecast.add_argument("--grid", type=Path, required=True, help="Grid exported by inference.batch")
    forecast.add_argument("--geography", type=Path, default=config.PROCESSED_DIR / "geography.parquet")
    forecast.add_argument("--issue", required=True, help="Model issue time in UTC")
    args = parser.parse_args()
    if args.mode == "observed":
        frame, issue = observed_grid(args.observations, args.locations, args.hour, args.hours)
    else:
        frame, issue = forecast_grid(args.grid, args.geography), args.issue
    save_release(frame, issue, args.mode)


if __name__ == "__main__":
    main()
