"""Publish a separate experimental grid for each completed production issue."""

import argparse
import logging
import time

import pandas as pd

from src.features.forecast import load_runs
from src.map_routing.forecast import ISSUE_DELAY, publish_grid, station_inputs
from src.map_routing.observations import default_archive
from src.map_routing.release import DIRECTORY, HOUR, OUTPUT, RELEASE, VARIANT, utc_hour
from src.map_routing.team_artifacts import GEOGRAPHY
from src.models import district_inference, time_of_day_inference
from src.models.inference import hourly_grid, load, spatial_grid

LOG = logging.getLogger(__name__)
LABELS = {
    "global": "Global E6",
    "final": "Refitted E6",
    "district_feature": "District feature E6",
    "district": "District E6",
    "time_of_day": "Time-of-day E6",
}


def variant_grid(variant, issue, values, geo, weather, mapping):
    if variant in ("global", "final"):
        bundle = load("hourly_final" if variant == "final" else "hourly")
        return hourly_grid(issue, values, geo, weather, hourly=bundle, mapping=mapping)
    if variant == "time_of_day":
        stations = time_of_day_inference.batch(issue, values, geo, weather)
    elif variant in ("district", "district_feature"):
        code = "C" if variant == "district" else "B"
        stations = district_inference.batch(issue, values, geo, weather, variant=code)
    else:
        raise ValueError(f"Unknown forecast variant: {variant}")
    return stations, spatial_grid(issue, stations, geo, weather, mapping)


def shared_weather(directory, run_ids, cutoff):
    # Только выпуски, использованные основным сервисом. Запросов к API здесь нет.
    frames = []
    for key in str(run_ids or "").split(","):
        if not key:
            continue
        if not key.isdecimal() or len(key) != 10:
            raise ValueError("Invalid weather run identifier")
        path = directory / f"ifs_{key}.parquet"
        if path.is_file():
            frame = load_runs(path=path)
            frames.append(frame[frame.available_at.le(cutoff) & frame.weather_run_id.eq(key)])
    weather = pd.concat(frames, ignore_index=True) if frames else None
    return None if weather is None or weather.empty else weather


def release_mode(source, now):
    issue = utc_hour(source["issue"])
    if source["kind"] != "forecast" or issue > now.floor("h"):
        raise ValueError("Waiting for a completed production forecast")
    # Просроченный выпуск показываем только как историческое воспроизведение.
    if source["forecast_mode"] != "live" or now >= issue + 49 * HOUR:
        return "replay"
    return "live"


def sync():
    if VARIANT not in LABELS or OUTPUT == DIRECTORY:
        raise RuntimeError("Use the dedicated almatyair-models Compose project")
    # Атомарная публикация основного выпуска служит сигналом готовности данных.
    source_path = DIRECTORY / "release.parquet"
    source = pd.read_parquet(source_path, columns=[
        "kind", "issue", "run_id", "forecast_mode", "published_at", "weather_runs"
    ]).iloc[0]
    issue = utc_hour(source.issue)
    mode = release_mode(source, pd.Timestamp.now(tz="UTC"))
    if RELEASE.exists():
        last = pd.read_parquet(RELEASE, columns=["source_run_id", "forecast_mode", "forecast_variant"]).iloc[0]
        if (last.source_run_id == source.run_id and last.forecast_mode == mode
                and last.forecast_variant == VARIANT):
            return False
    cutoff = min(pd.Timestamp(source.published_at), issue + ISSUE_DELAY)
    weather = shared_weather(DIRECTORY, source.weather_runs, cutoff)
    geo = pd.read_parquet(GEOGRAPHY).set_index("location_id")
    mapping = load("mapping")
    values, latest = station_inputs(default_archive(), issue, cutoff, geo, mapping)
    stations, grid = variant_grid(VARIANT, issue, values, geo, weather, mapping)
    publish_grid(stations, grid, geo, issue, latest, mode == "replay", LABELS[VARIANT],
                 "experimental", OUTPUT / "releases", forecast_variant=VARIANT, source_run_id=source.run_id)
    LOG.info("Published %s %s for %s, production run %s", VARIANT, mode, issue, source.run_id)
    return True


def main():
    import fcntl

    parser = argparse.ArgumentParser()
    parser.add_argument("--loop", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not VARIANT:
        parser.error("ALMATYAIR_MODELS=1 is required")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    LOG.info("Following shared production releases for %s", VARIANT)
    with (OUTPUT / "update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not args.loop:
            sync()
            return
        while True:
            try:
                sync()
            except FileNotFoundError as exc:
                LOG.warning("Waiting for shared input or model: %s", exc)
            except Exception:
                LOG.exception("Could not refresh %s; keeping the previous release", VARIANT)
            time.sleep(30)


if __name__ == "__main__":
    main()
