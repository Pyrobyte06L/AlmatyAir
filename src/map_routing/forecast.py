"""Получение почасового выпуска моделей и публикация на карте."""

import argparse
import hashlib
import io
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from src import config
from src.collectors.osm import STATIC
from src.collectors.weather import PARAMS as WEATHER_PARAMS, fetch, unpack
from src.features.forecast import Builder, GRID, WEATHER, load_runs
from src.map_routing.observations import RECENT, atomic_parquet, default_archive, read_network
from src.map_routing.place import place_extras, save_extras
from src.map_routing.release import DIRECTORY, HOUR, demo_cells, save_release, utc_hour
from src.map_routing.team_artifacts import GEOGRAPHY, import_team
from src.models.forecast import VAL, columns, fit_tree, origins
from src.models.inference import hourly_grid
from src.models.tracking import experiment, save

DEMO = config.ARTIFACTS_DIR / "map_e3.joblib"
MAX_OBSERVATION_AGE = 6 * HOUR
ISSUE_DELAY = pd.Timedelta(minutes=10)


def demo_geography():
    locations = pd.read_parquet(config.PROCESSED_DIR / "locations.parquet",
                                columns=["location_id", "lat", "lon"])
    frame = pd.concat([locations, demo_cells()], ignore_index=True).set_index("location_id")
    for column in STATIC:
        frame[column] = np.nan
    return frame


def wide(frame):
    return frame.pivot(index="time_utc", columns="location_id", values="pm25").asfreq("h").astype("float32")


def train_demo(path):
    from src.models import forecast as model

    values = wide(read_network(path))
    geo = demo_geography()
    # Признаки, горизонты и разбиения E3 совпадают с веткой models.
    builder = Builder(values, geo)
    features = columns(3)
    model.WORK = config.ARTIFACTS_DIR / "training" / "map_e3"
    model.WORK.mkdir(parents=True, exist_ok=True)
    with experiment("Map-demo", "E3", features=features, horizons=GRID, train_sample="every second origin"):
        for split in ("train", "validation"):
            for h in GRID:
                times = origins(builder.values, h, split)
                if split == "train":
                    times = times[::2]
                x, target, _, _ = builder.rows(times, h)
                x = x[features].assign(target=target)
                if split == "train":
                    x = x.dropna(subset=["target", "last"])
                x.to_parquet(model.WORK / f"{split}_{h}.parquet", index=False)
            print(f"E3 feature blocks: {split}", flush=True)
        fitted = fit_tree(GRID, features)
        save("map_e3", dict(selected="E3", model=fitted, fallback=fitted,
                           sources=list(values.loc[values.index < VAL].dropna(axis="columns", how="all").columns)))
    print(f"Saved {DEMO}", flush=True)


class InsufficientObservations(ValueError):
    """На момент выпуска ещё не набралось трёх свежих станций."""


def observations(path, issue, published, sources, recent_path=RECENT):
    history = read_network(path)
    recent = pd.read_parquet(recent_path) if recent_path.exists() else None
    return observation_slice(history, recent, issue, published, sources)


def observation_slice(history, recent, issue, published, sources):
    # Один и тот же срез для сервиса и повторов по заранее прочитанному журналу.
    frames = [history[history.time_utc.ge(issue - 168 * HOUR)]]
    if recent is not None:
        known = recent[recent.time_utc.ge(issue - 168 * HOUR) & recent.available_at.le(published)
                       & recent.pm25.notna()]
        frames.append(known.sort_values("available_at", kind="stable")[["time_utc", "location_id", "pm25"]])
    facts = pd.concat(frames, ignore_index=True)
    closed = min(issue, published.floor("h"))
    facts = facts[facts.time_utc.lt(closed) & facts.location_id.isin(sources)]
    facts = facts.drop_duplicates(["time_utc", "location_id"], keep="last")
    latest = facts.dropna(subset=["pm25"]).groupby("location_id").time_utc.max()
    fresh = latest[latest.ge(issue - MAX_OBSERVATION_AGE)].index
    if len(fresh) < 3:
        raise InsufficientObservations("Insufficient fresh AirGradient observations for a forecast. Run observations first.")
    values = wide(facts).reindex(columns=sources)
    values.loc[:, values.columns.difference(fresh)] = np.nan
    return values, latest.max()


def complete_weather(runs, issue, cutoff):
    expected = pd.MultiIndex.from_product(
        [config.WEATHER_POINTS, pd.date_range(issue, periods=49, freq="h")],
        names=["point_id", "time_utc"],
    )
    known = runs[runs.available_at.between(issue - 12 * HOUR, cutoff)]
    usable = known.dropna(subset=WEATHER[:-1])
    return expected.isin(usable.set_index(["point_id", "time_utc"]).index).all()


def capture_weather(run, *, attempts=5, timeout=60):
    init = utc_hour(run)
    if init.hour % 6 or init > pd.Timestamp.now(tz="UTC"):
        raise ValueError("Expected a past ECMWF initialization at 00, 06, 12 or 18 UTC.")
    label = f"{init:%Y%m%d%H}"
    dest = DIRECTORY / f"ifs_{label}.parquet"
    if dest.exists():
        return dest
    raw = config.RAW_DIR / "map_weather" / f"ifs_{label}.json"
    params = dict(WEATHER_PARAMS, models="ecmwf_ifs", run=f"{init:%Y-%m-%dT%H:%M}", forecast_days=4)
    frame = unpack(fetch(config.OPEN_METEO_RUNS, params, raw, attempts=attempts, timeout=timeout))
    frame["init_at"] = init
    frame["available_at"] = pd.Timestamp(raw.stat().st_mtime_ns, unit="ns", tz="UTC")
    frame["weather_run_id"] = label
    frame["availability_source"] = "observed"
    atomic_parquet(frame, dest)
    print(f"Saved {dest}", flush=True)
    return dest


def publish(path, issue=None, demo=False, weather_path=None, next_hour=False, *, live_issue=None, archive=None):
    cutoff = pd.Timestamp.now(tz="UTC")
    replay = issue is not None
    if sum((replay, next_hour, live_issue is not None)) > 1:
        raise ValueError("Choose a single forecast issue.")
    if replay or live_issue is not None:
        issue = utc_hour(issue if replay else live_issue)
        if issue > cutoff.floor("h"):
            raise ValueError("Explicit issue cannot be in the future.")
    else:
        issue = cutoff.ceil("h") if next_hour else cutoff.floor("h")
    input_cutoff = issue + ISSUE_DELAY if replay else min(cutoff, issue + ISSUE_DELAY)
    model_path = DEMO if demo else config.ARTIFACTS_DIR / f"{config.SERVICE_FORECAST}.joblib"
    # Хешируем именно те байты, из которых загрузили модель.
    payload = model_path.read_bytes()
    hourly = joblib.load(io.BytesIO(payload))
    if demo:
        geo = demo_geography()
        mapping = dict(sources=hourly["sources"], model=None)
        weather = None
    else:
        # Модель для сервиса выбирается в config.SERVICE_FORECAST (см. проверку forecast_backtest)
        geo = pd.read_parquet(GEOGRAPHY).set_index("location_id")
        mapping = joblib.load(config.ARTIFACTS_DIR / "mapping.joblib")
        # Используем только явно предоставленные выпуски в формате models.
        weather = load_runs(path=weather_path) if weather_path is not None else None
        if weather is not None:
            weather = weather[weather.available_at.le(input_cutoff)]

    available = read_network(path).location_id.unique()
    required = set(mapping["sources"])
    sources = sorted(set(available).intersection(geo.index).union(required))
    missing = required - set(geo.index)
    if missing:
        raise ValueError(f"Geography is missing {len(missing)} AirGradient locations.")
    values, latest = observations(path, issue, input_cutoff, sources)
    stations, grid = hourly_grid(issue, values, geo, weather, hourly=hourly, mapping=mapping)
    estimates = grid[np.isfinite(grid.pm25)].groupby("time_utc").size()
    expected = pd.date_range(issue, periods=49, freq="h")
    if len(estimates) != len(expected) or not estimates.index.isin(expected).all():
        raise ValueError("The forecast must have spatial estimates for all 49 hours.")
    grid = grid.join(geo[["lat", "lon"]], on="location_id", validate="m:1")
    metadata = {
        "input_cutoff": input_cutoff.isoformat(),
        "model_file": model_path.name,
        "model_sha256": hashlib.sha256(payload).hexdigest(),
        "model": hourly["selected"],
        "model_source": "local_e3" if demo else "team",
        "geography_source": geo["source"].iloc[0] if "source" in geo else "local_grid",
        "methods": ",".join(sorted(set(stations.method) - {"missing"})),
        "forecast_mode": "replay" if replay else "live",
        "published_at": pd.Timestamp.now(tz="UTC").isoformat(),
        "latest_observation": latest.isoformat(),
        "weather_runs": ",".join(sorted(stations.weather_run_id.dropna().unique())),
    }
    if not replay and not demo and archive is None:
        archive = DIRECTORY / "releases"
    run_id = save_release(grid, issue, "forecast", metadata=metadata, archive=archive,
                          stations=None if replay or demo else stations)
    if not replay and not demo:
        # Причины и дни 3–7 для вкладки Place. Карта уже опубликована: ошибка здесь её не отменяет
        try:
            reasons, days = place_extras(issue, values, geo, weather, hourly)
            save_extras(run_id, reasons, days)
            print(f"Place: reasons for {reasons.location_id.nunique()} stations, {days.day.nunique()} extra days", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"Place extras skipped: {exc}", flush=True)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    capture = sub.add_parser("weather")
    capture.add_argument("--run", required=True, help="ECMWF initialization time in UTC.")
    team = sub.add_parser("import-team")
    team.add_argument("source", type=Path)
    for name in ("train-e3", "publish"):
        command = sub.add_parser(name)
        command.add_argument("--observations", type=Path, default=default_archive())
        if name == "publish":
            command.add_argument("--demo-e3", action="store_true", help="Use a locally trained E3 model.")
            command.add_argument("--issue", help="Explicit historical UTC issue for a forecast replay.")
            command.add_argument("--weather", type=Path, help="Trusted weather run Parquet in the models format.")
            command.add_argument("--next-hour", action="store_true", help="Start the live forecast at the next UTC hour.")
    args = parser.parse_args()
    if args.action == "weather":
        capture_weather(args.run)
    elif args.action == "import-team":
        import_team(args.source)
    elif args.action == "train-e3":
        train_demo(args.observations)
    else:
        publish(args.observations, args.issue, args.demo_e3, args.weather, args.next_hour)


if __name__ == "__main__":
    main()
