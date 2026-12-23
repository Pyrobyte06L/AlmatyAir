"""Последние завершённые часы AirGradient для пакетного прогноза."""

import argparse
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd

from src import config
from src.collectors.openaq import fetch_hours
from src.map_routing.release import DIRECTORY, HOUR, utc_hour

RECENT = DIRECTORY / "airgradient_recent.parquet"
BACKFILL_ATTEMPTS = 3
BACKFILL_HOURS = 168


def read_network(path):
    values = pd.read_parquet(
        path, columns=["time_utc", "location_id", "pm25"], filters=[("period", "=", "network")]
    )
    values["time_utc"] = pd.to_datetime(values.time_utc, utc=True)
    return values


def atomic_parquet(frame, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=dest.parent, suffix=".parquet", delete=False) as output:
        path = Path(output.name)
    try:
        frame.to_parquet(path, index=False)
        path.replace(dest)
    finally:
        path.unlink(missing_ok=True)


def collect_recent(archive, locations, end, hours, *, allow_empty=False, reuse_history=False):
    source = read_network(archive)
    catalog = pd.read_parquet(locations).set_index("location_id")
    ids = source.location_id.unique()
    if not config.OPENAQ_API_KEY:
        raise ValueError("Set OPENAQ_API_KEY before refreshing observations.")
    start = end - hours * HOUR
    expected = pd.date_range(start, end, freq="h", inclusive="left")
    slices = DIRECTORY / "recent" / f"{start:%Y%m%dT%H}-{end:%Y%m%dT%H}"
    stored = pd.read_parquet(RECENT) if RECENT.exists() else None
    known = {}
    if reuse_history and stored is not None:
        # В старом окне учитываем часы, уже полученные живым сбором.
        window = stored[stored.time_utc.isin(expected)]
        known = {ident: rows for ident, rows in window.groupby("location_id")}
    chunks = []
    missing = 0
    for i, ident in enumerate(sorted(ids), 1):
        sensor_id = int(catalog.loc[ident, "pm25_sensor_id"])
        shard = slices / f"{sensor_id}.parquet"
        cached = known.get(ident)
        if shard.exists():
            local = pd.read_parquet(shard)
            cached = local if cached is None else pd.concat([cached, local], ignore_index=True)
        # Пустой или частичный кэш не мешает запросу. Полностью собранную станцию пропускаем.
        covered = expected.intersection(cached.dropna(subset=["pm25"]).time_utc) if cached is not None else expected[:0]
        result = cached
        if len(covered) < len(expected):
            hourly = fetch_hours(sensor_id, start - HOUR, end)
            window = hourly[hourly.time_utc.ge(start) & hourly.time_utc.lt(end)]
            good = window.value.between(0, 1000) & window.coverage_pct.ge(50)
            result = window[["time_utc"]].assign(
                location_id=ident, pm25=window.value.where(good),
                available_at=pd.Timestamp.now(tz="UTC"),
            ).dropna(subset=["pm25"])
            if not result.empty:
                if cached is not None:
                    result = pd.concat([cached, result], ignore_index=True).drop_duplicates()
                atomic_parquet(result, shard)
                covered = covered.union(expected.intersection(result.time_utc[result.pm25.notna()]))
            else:
                result = cached if cached is not None else result
        missing += len(expected) - len(covered)
        chunks.append(result)
        if i % 25 == 0 or i == len(ids):
            print(f"AirGradient observations: {i}/{len(ids)} stations", flush=True)

    current = pd.concat(chunks, ignore_index=True)
    if current.pm25.notna().sum() == 0:
        if allow_empty:
            print(f"No usable AirGradient observations between {start} and {end}.", flush=True)
            return missing
        raise RuntimeError("OpenAQ returned no usable observations in this window.")
    if stored is not None:
        current = pd.concat([stored, current], ignore_index=True)
    # Берём время первой загрузки каждого значения, сохраняя отличающиеся поправки.
    # Меньшее покрытие в более позднем ответе не отменяет уже принятый час.
    current = current.dropna(subset=["pm25"]).sort_values("available_at", kind="stable")
    previous = current.groupby(["time_utc", "location_id"]).pm25.shift()
    current = current[current.pm25.ne(previous)]
    atomic_parquet(current, RECENT)
    print(f"Latest usable observation: {current.loc[current.pm25.notna(), 'time_utc'].max()}", flush=True)
    return missing


def backfill(archive, locations, issue, live_hours):
    checkpoint = DIRECTORY / "observations_checkpoint.parquet"
    live_start = issue - live_hours * HOUR
    attempts = 0
    end = None
    if checkpoint.exists():
        state = pd.read_parquet(checkpoint).iloc[0]
        start = state.next_hour
        if pd.notna(state.get("retry_end")):
            if issue <= state.last_attempt:
                return
            end = state.retry_end
            attempts = int(state.attempts)
    else:
        # Начинаем с обучающего архива: свежий кэш может уже содержать разрывы.
        last = read_network(archive).dropna(subset=["pm25"]).time_utc.max()
        start = last + HOUR if pd.notna(last) else live_start

    if start >= live_start:
        if not checkpoint.exists():
            atomic_parquet(pd.DataFrame({"next_hour": [start]}), checkpoint)
        return
    if end is None:
        end = min(live_start, start + BACKFILL_HOURS * HOUR)
    missing = collect_recent(archive, locations, end, hours=int((end - start) / HOUR),
                             allow_empty=True, reuse_history=True)
    attempts += 1
    if missing and attempts < BACKFILL_ATTEMPTS:
        # Границы окна сохраняем, чтобы после старта нового часа использовать тот же кэш.
        pending = dict(next_hour=[start], retry_end=[end], attempts=[attempts], last_attempt=[issue])
        atomic_parquet(pd.DataFrame(pending), checkpoint)
        print(f"Backfill {start} to {end}: {missing} station-hours missing, "
              f"attempt {attempts}/{BACKFILL_ATTEMPTS}; will retry.", flush=True)
        return
    if missing:
        print(f"Backfill {start} to {end}: {missing} station-hours still missing after "
              f"{attempts} attempts; advancing checkpoint.", flush=True)
    atomic_parquet(pd.DataFrame({"next_hour": [end]}), checkpoint)


def default_archive():
    observed = config.PROCESSED_DIR / "observed" / "sensor_hourly.parquet"
    return observed if observed.exists() else config.PROCESSED_DIR / "sensor_hourly.parquet"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--observations", type=Path, default=default_archive())
    parser.add_argument("--locations", type=Path, default=config.PROCESSED_DIR / "locations.parquet")
    parser.add_argument("--end", help="Exclusive completed UTC hour. Defaults to the current UTC hour.")
    parser.add_argument("--hours", type=int, default=24)
    args = parser.parse_args()
    end = utc_hour(args.end) if args.end else pd.Timestamp.now(tz="UTC").floor("h")
    if end > pd.Timestamp.now(tz="UTC").floor("h") or not 1 <= args.hours <= 168:
        parser.error("Use a completed hour boundary and a window from 1 to 168 hours.")
    collect_recent(args.observations, args.locations, end, args.hours)
