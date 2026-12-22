# Сравниваем прогнозы по станциям с последними известными фактами после обучения.
# Вход — локальные журналы, выход — метрики и покрытие в CSV отдельно для каждого режима.
# Запуск: python -m src.models.forecast_backtest --mode replay (или published).

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from src import config as c
from src.features.forecast import load_runs
from src.features.time_periods import period_at
from src.map_routing.evaluation import target_observations
from src.map_routing.forecast import ISSUE_DELAY, InsufficientObservations, complete_weather, observation_slice
from src.map_routing.observations import RECENT, default_archive, read_network
from src.map_routing.release import DIRECTORY, HOUR
from src.map_routing.team_artifacts import GEOGRAPHY
from src.models.inference import infer, load, make_builder

FIRST_ISSUE = pd.Timestamp("2026-12-13T00:00Z")
ISSUE_STEP = 6 * HOUR
HORIZONS = [0, 1, 3, 6, 12, 24, 48]
KEYS = ["issue", "location_id", "h"]


def known_weather(issue, directory=DIRECTORY):
    # Только локальные загрузки updater. Восстановленные IFS с условным лагом +6 ч не подходят.
    cutoff = issue + ISSUE_DELAY
    for init in pd.date_range(end=issue.floor("6h"), periods=4, freq="6h")[::-1]:
        path = directory / f"ifs_{init:%Y%m%d%H}.parquet"
        if path.exists():
            runs = load_runs(path=path)
            if complete_weather(runs, issue, cutoff):
                return runs[runs.available_at.le(cutoff)]
    return None


def replay(archive, issues, last_fact):
    geo = pd.read_parquet(GEOGRAPHY).set_index("location_id")
    history = read_network(archive)
    sources = sorted(set(history.location_id).intersection(geo.index).union(load("mapping")["sources"]))
    # После начала проверки принимаем только версии с известным временем загрузки.
    history = history[history.time_utc.between(FIRST_ISSUE - 168 * HOUR, FIRST_ISSUE, inclusive="left")]
    recent = pd.read_parquet(RECENT) if RECENT.exists() else None
    bundles = {name: load(name) for name in ("hourly", "hourly_final")}
    for issue in issues:
        try:
            past, _ = observation_slice(history, recent, issue, issue + ISSUE_DELAY, sources)
        except InsufficientObservations:
            continue
        _, builder = make_builder(issue, past, geo, known_weather(issue))
        origin = builder.values.index[-1:]
        for h in HORIZONS:
            if issue + h * HOUR > last_fact:
                continue
            x, _, _, valid = builder.rows(origin, h, metadata=True)
            frame = pd.DataFrame(dict(issue=issue, location_id=past.columns, h=h, time_utc=valid[0]))
            last = x["last"].to_numpy()
            yield frame.assign(model="E0", pred=last, method=np.where(np.isfinite(last), "E0", "missing"))
            for name, bundle in bundles.items():
                pred, method, _ = infer(bundle, x)
                yield frame.assign(model=name, pred=pred, method=method)


def publication_inventory(archive, last_fact):
    # Карта без станционного файла и выпуск в ожидании фактов требуют разных действий.
    rows = []
    for path in sorted(archive.glob("*.parquet")):
        meta = pd.read_parquet(path, columns=["issue", "run_id", "grid_id", "forecast_mode"]).iloc[0]
        if meta.forecast_mode != "live" or meta.issue < FIRST_ISSUE:
            continue
        snapshot = archive / "stations" / path.name
        state = "map_only"
        if snapshot.exists():
            keys = ["issue", "run_id", "grid_id", "forecast_mode"]
            ids = pd.read_parquet(snapshot, columns=keys).drop_duplicates()
            if len(ids) != 1 or not ids.iloc[0].eq(meta[keys]).all():
                state = "mismatch"
            elif pd.isna(last_fact) or meta.issue > last_fact:
                state = "awaiting_observations"
            else:
                state = "eligible"
        rows.append(dict(file=path.name, issue=meta.issue, run_id=meta.run_id, status=state))
    return pd.DataFrame(rows, columns=["file", "issue", "run_id", "status"])


def published(archive, last_fact, inventory=None):
    # На один старт берём первый опубликованный выпуск, даже если его позже пересчитали.
    selected = {}
    if inventory is None:
        inventory = publication_inventory(archive, last_fact)
    for name in inventory.loc[inventory.status.eq("eligible"), "file"]:
        path = archive / "stations" / name
        meta = pd.read_parquet(path, columns=["issue", "published_at"]).iloc[0]
        candidate = (pd.Timestamp(meta.published_at), path)
        if meta.issue not in selected or candidate < selected[meta.issue]:
            selected[meta.issue] = candidate
    for issue in sorted(selected):
        _, path = selected[issue]
        frame = pd.read_parquet(path, columns=KEYS + ["time_utc", "pm25", "method", "run_id",
                                                     "model_file", "model_sha256", "grid_id"])
        frame = frame[frame.time_utc.le(last_fact)].copy()
        frame["model"] = frame.model_file + "@" + frame.model_sha256.str[:12]
        yield frame.rename(columns={"pm25": "pred"})


def score(data, dimension):
    # Знаменатель покрытия включает все станции выпуска, даже без целевого измерения.
    error = data.pred - data.fact
    rows = data.assign(error=error, absolute=error.abs(), squared=error ** 2)
    groups = rows.groupby(["model", dimension])
    result = groups.agg(issues=("issue", "nunique"), slots=("issue", "size"),
                        facts=("fact", "count"), forecasts=("pred", "count"), n=("error", "count"),
                        mae=("absolute", "mean"), rmse=("squared", "mean"), bias=("error", "mean"))
    result["rmse"] = np.sqrt(result.rmse)
    result["coverage"] = result.forecasts / result.slots
    shares = groups.method.value_counts(normalize=True).unstack(fill_value=0) if len(data) else {}
    for method in ["E6", "E3", "E0", "missing"]:
        result[f"share_{method}"] = shares.get(method, 0.)
    return result.reset_index()


def report(frames, facts, issues, directory, mode):
    directory.mkdir(parents=True, exist_ok=True)
    frames = list(frames)
    starts = pd.DataFrame({"issue": issues})
    data = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=KEYS + ["model"])
    starts["available"] = starts.issue.isin(data.issue)
    if mode == "published" and frames:
        starts = starts.merge(data[["issue", "run_id", "grid_id", "model"]].drop_duplicates(),
                              how="left", validate="1:1")
    starts.to_csv(directory / "issues.csv", index=False)
    print(f"{mode}: {starts.available.sum()}/{len(starts)} available issues")
    if data.empty:
        print("No eligible station forecasts.")
        for name in ("by_h", "by_period", "paired_by_h"):
            (directory / f"{name}.csv").unlink(missing_ok=True)
        return

    data = data.merge(facts.rename(columns={"pm25": "fact"}), on=["time_utc", "location_id"],
                      how="left", validate="m:1")
    data["period"] = period_at(data.time_utc)
    by_h = score(data, "h")
    by_h.to_csv(directory / "by_h.csv", index=False)
    score(data, "period").to_csv(directory / "by_period.csv", index=False)
    if mode == "replay":
        common = data.groupby(KEYS).pred.transform("count").eq(data.model.nunique()) & data.fact.notna()
        score(data[common], "h").to_csv(directory / "paired_by_h.csv", index=False)
    print(by_h.round(4).to_string(index=False))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["replay", "published"], default="replay")
    parser.add_argument("--output", type=Path, default=c.FIGURES_DIR / "backtest")
    args = parser.parse_args()
    archive = default_archive()
    facts = target_observations(archive)
    last = facts.time_utc.max()
    step = ISSUE_STEP if args.mode == "replay" else HOUR
    issues = pd.date_range(FIRST_ISSUE, last, freq=step) if pd.notna(last) else pd.DatetimeIndex([], tz="UTC")
    output = args.output / args.mode
    if args.mode == "published":
        releases = DIRECTORY / "releases"
        inventory = publication_inventory(releases, last)
        output.mkdir(parents=True, exist_ok=True)
        inventory.to_csv(output / "publications.csv", index=False)
        print("Live releases:", inventory.status.value_counts().to_dict())
        frames = published(releases, last, inventory)
    else:
        frames = replay(archive, issues, last)
    report(frames, facts, issues, output, args.mode)


if __name__ == "__main__":
    main()
