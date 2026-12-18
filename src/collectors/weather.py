import hashlib
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import local
from pathlib import Path

import pandas as pd
import requests

from src import config as c

FIELDS = dict(temperature_2m="temp", relative_humidity_2m="rh", wind_speed_10m="wind_speed",
              wind_direction_10m="wind_dir", surface_pressure="pressure", precipitation="precip",
              boundary_layer_height="blh")
POINTS = c.WEATHER_POINTS
PARAMS = dict(latitude=",".join(str(p[0]) for p in POINTS.values()),
              longitude=",".join(str(p[1]) for p in POINTS.values()), timezone="UTC",
              hourly=",".join(FIELDS), wind_speed_unit="ms")
LOCAL = local()


def fetch(url, params, cache: Path, *, attempts=5, timeout=60):
    if not cache.exists():
        cache.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(attempts):
            try:
                if not hasattr(LOCAL, "session"):
                    LOCAL.session = requests.Session()
                r = LOCAL.session.get(url, params=params, timeout=timeout)
                if r.status_code == 429:
                    print(r.text[:240], flush=True)
                    if attempt + 1 < attempts:
                        time.sleep(65)
                    continue
                if r.status_code >= 500:
                    if attempt + 1 < attempts:
                        time.sleep(5 * (attempt + 1))
                    continue
                if not r.ok:
                    raise ValueError(r.text[:300])
                r.json()
                tmp = cache.with_suffix(f".{os.getpid()}.tmp")
                tmp.write_bytes(r.content)
                tmp.replace(cache)
                break
            except (requests.ConnectionError, requests.Timeout):
                if attempt + 1 == attempts:
                    raise
                time.sleep(5 * (attempt + 1))
        else:
            raise RuntimeError(f"Provider unavailable, retry later: {cache.name}")
    return json.loads(cache.read_bytes())


def unpack(payload):
    tables = []
    for point, data in zip(POINTS, payload, strict=True):
        if data["utc_offset_seconds"] != 0 or data["hourly_units"]["wind_speed_10m"] != "m/s":
            raise ValueError("Unexpected weather units")
        frame = pd.DataFrame(data["hourly"]).rename(columns=FIELDS)
        frame["time_utc"] = pd.to_datetime(frame.pop("time"), utc=True)
        if frame.time_utc.duplicated().any() or not frame.time_utc.diff().dropna().eq(pd.Timedelta("1h")).all():
            raise ValueError("Invalid weather time axis")
        tables.append(frame.assign(point_id=point, lat=data["latitude"], lon=data["longitude"],
                                   elevation=data["elevation"]))
    return pd.concat(tables, ignore_index=True)


def archive():
    end = (pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=5)).date()
    params = dict(PARAMS, models="era5", start_date=c.CALIBRATION_START, end_date=str(end))
    data = fetch(c.OPEN_METEO_ARCHIVE, params, c.RAW_DIR / f"era5_{end}.json")
    frame = unpack(data)
    print(frame.groupby("point_id")[list(FIELDS.values())].count())
    frame.to_parquet(c.PROCESSED_DIR / "weather_hourly.parquet", index=False)


def runs(start_at=None, workers=1):
    # Архив не даёт время публикации. Для IFS берём верхнюю оценку задержки из документации.
    end = pd.read_parquet(c.PROCESSED_DIR / "sensor_hourly.parquet", columns=["time_utc"]).time_utc.max()
    start = pd.Timestamp(c.NETWORK_START, tz="UTC") - pd.Timedelta(days=1)
    directory = c.PROCESSED_DIR / "weather_runs"
    directory.mkdir(exist_ok=True)
    if start_at:
        start = pd.Timestamp(start_at, tz="UTC")

    def download(init):
        key = init.strftime("%Y%m%d%H")
        path = directory / f"{key}.parquet"
        if path.exists():
            return
        cache = c.RAW_DIR / "weather_runs" / f"{key}.json"
        params = dict(PARAMS, models="ecmwf_ifs", run=init.strftime("%Y-%m-%dT%H:%M"), forecast_days=9)
        try:
            data = fetch(c.OPEN_METEO_RUNS, params, cache)
        except ValueError as exc:
            if "run is not available" not in str(exc):
                raise
            print("Unavailable run:", key, flush=True)
            return
        frame = unpack(data)
        frame["init_at"] = init
        frame["available_at"] = init + pd.Timedelta(hours=6)
        frame["availability_source"] = "simulated"
        frame["model"] = "ecmwf_ifs"
        frame["weather_run_id"] = key
        frame["payload_hash"] = hashlib.sha256(cache.read_bytes()).hexdigest()
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        frame.to_parquet(tmp, index=False)
        tmp.replace(path)
        if init.hour == 0:
            print(key, len(frame), flush=True)
        time.sleep(workers * 0.5)

    times = pd.date_range(start, end - pd.Timedelta(hours=6), freq="6h")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for _ in pool.map(download, times):
            pass


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["archive", "runs"], default="archive", nargs="?")
    parser.add_argument("--start")
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    args = parser.parse_args()
    if args.step == "archive":
        archive()
    else:
        runs(args.start, args.workers)
