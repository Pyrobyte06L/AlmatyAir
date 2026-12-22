# Сравнение действующей E6, переобученной контрольной E6, E7 и CAMS на общих строках.
# Вход — локальные замеры, IFS и выпуски src.collectors.cams_single. Результаты в reports/figures/e7.
# Запуск из корня: python -m src.models.forecast_e7 train, затем evaluate и report.

import argparse
import hashlib

import lightgbm as lgb
import numpy as np
import pandas as pd

from src import config as c
from src.collectors.cams_single import FILE, INIT
from src.features.forecast import Builder, GRID, HOUR, WEATHER, load_runs
from src.map_routing.evaluation import issue_hours, target_observations
from src.map_routing.forecast import ISSUE_DELAY, observations
from src.map_routing.observations import default_archive
from src.map_routing.release import DIRECTORY
from src.models.forecast import PARAMS, TEST, VAL, columns, predict
from src.models.inference import load
from src.models.tracking import SEED
from src.processing.dataset import network, read

OUT = c.ARTIFACTS_DIR / "forecast_e7"
REPORT = c.FIGURES_DIR / "e7"
HORIZONS = [0, 1, 3, 6, 12, 24, 48]
FRESH = pd.Timestamp("2026-12-13T00Z")
END = pd.Timestamp("2026-12-22T13Z")
DELAY = 12


def with_availability(frame, hours=DELAY):
    # Время инициализации известно, задержка доставки до Open-Meteo моделируется.
    keys = ["init_at", "time_utc"]
    if not set(keys + ["pm25_cams"]).issubset(frame):
        raise ValueError("CAMS requires identifiable runs, not a stitched series.")
    if frame[keys].isna().any().any() or frame.duplicated(keys).any():
        raise ValueError("Invalid CAMS run keys.")
    if (frame.time_utc < frame.init_at).any() or hours < 0:
        raise ValueError("Invalid CAMS lead or availability.")
    return frame.assign(available_at=frame.init_at + hours*HOUR, availability_source="simulated",
                        point_id="center")


def paired(x, y):
    return np.isfinite(y) & x.age.le(5) & x.weather_age.notna() & x.pm25_cams.notna()


def sample(builder, train):
    # При обучении на каждом старте берём один короткий и один длинный горизонт.
    # Обе модели получают строго одинаковые строки и цели.
    rng = np.random.default_rng(SEED)
    index = builder.values.index
    short = rng.choice([h for h in GRID if h <= 6], len(index))
    long = rng.choice([h for h in GRID if h > 6], len(index))
    parts = []
    for h in GRID:
        target = index + h*HOUR
        if train:
            select = (target + HOUR <= VAL) & ((short == h) | (long == h))
        else:
            select = (target >= VAL) & (target + HOUR <= TEST)
        x, y, _, valid = builder.rows(index[select], h)
        use = paired(x, y)
        parts.append(x.loc[use, columns(7)].assign(y=y[use]))
    frame = pd.concat(parts, ignore_index=True)
    if frame.empty or frame.h.nunique() != len(GRID):
        raise ValueError("Insufficient paired CAMS data for training or validation.")
    return frame


def train():
    OUT.mkdir(parents=True, exist_ok=True)
    REPORT.mkdir(parents=True, exist_ok=True)
    runs = with_availability(pd.read_parquet(FILE))
    values = network().loc[INIT.min()-168*HOUR:TEST-HOUR]
    builder = Builder(values, read("geography").set_index("location_id"), load_runs(), runs)
    data, val = sample(builder, True), sample(builder, False)
    print("Paired rows", len(data), len(val), flush=True)
    print(data.groupby("h").size(), flush=True)
    del builder
    rows = []
    for name, level in [("control", 6), ("E7", 7)]:
        features = columns(level)
        fit = lgb.Dataset(data[features], label=data.y)
        check = lgb.Dataset(val[features], label=val.y, reference=fit)
        model = lgb.train(PARAMS, fit, num_boost_round=120, valid_sets=[check],
                          callbacks=[lgb.early_stopping(12, verbose=False)])
        path = OUT / f"{name}.txt"
        model.save_model(str(path))
        restored = lgb.Booster(model_file=str(path))
        np.testing.assert_allclose(predict(model, val.head(500)), predict(restored, val.head(500)))
        gain = model.feature_importance("gain")
        rows.append(dict(model=name, features=len(features), trees=model.num_trees(),
                         train=len(data), validation=len(val), val_mae=model.best_score["valid_0"]["l1"],
                         cams_gain_share=gain[-1]/gain.sum() if level == 7 else 0,
                         sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        print(rows[-1], flush=True)
        del fit, check, model
    pd.DataFrame(rows).to_csv(REPORT / "training.csv", index=False)


def forecasts(builder, times, h, models):
    x, y, _, valid = builder.rows(times, h)
    use = paired(x, y)
    x = x.loc[use]
    result = pd.DataFrame(dict(issue=times.repeat(len(builder.locations))[use], y=y[use],
                               CAMS=x.pm25_cams.to_numpy(), E0=x["last"].to_numpy()))
    for name, model in models.items():
        result[name] = predict(model, x) if len(x) else np.nan
    return result


def record(frame, split, h, planned, scores, days):
    if frame.empty:
        raise ValueError(f"No common rows for {split}, h={h}.")
    for name in ["E0", "CAMS", "E6", "control", "E7"]:
        err = frame[name].to_numpy(dtype=float) - frame.y.to_numpy(dtype=float)
        if not np.isfinite(err).all():
            raise ValueError("Predictions must be finite on every common row.")
        info = dict(split=split, model=name, h=h)
        hourly = pd.DataFrame(dict(issue=frame.issue, error=err, absolute=np.abs(err)))
        peak = frame.y.ge(100)
        scores.append(dict(**info, planned=planned, issues=frame.issue.nunique(), n=len(frame),
                           mae=np.abs(err).mean(), rmse=np.sqrt((err**2).mean()), bias=err.mean(),
                           city_mae=hourly.groupby("issue").error.mean().abs().mean(),
                           peaks=peak.sum(), peak_mae=np.abs(err[peak]).mean() if peak.any() else np.nan))
        daily = hourly.groupby(hourly.issue.dt.floor("D")).absolute.agg(["size", "sum"])
        days.append(daily.reset_index().assign(**info))


def weather_archive():
    # Для декабрьской симуляции погода доступна через 6 ч, как в архиве обучения.
    paths = sorted(DIRECTORY.glob("ifs_*.parquet")) + sorted((DIRECTORY / "replay_weather").glob("ifs_*.parquet"))
    runs = pd.concat([load_runs(path=path) for path in paths], ignore_index=True)
    for column in ["init_at", "time_utc"]:
        runs[column] = runs[column].astype("datetime64[us, UTC]")
    runs = runs.drop_duplicates(["point_id", "init_at", "time_utc"])
    return runs.assign(available_at=runs.init_at + 6*HOUR)


def observed_weather(issue):
    expected = pd.MultiIndex.from_product([c.WEATHER_POINTS, pd.date_range(issue, periods=49, freq="h")])
    for init in pd.date_range(end=issue.floor("6h"), periods=4, freq="6h")[::-1]:
        path = DIRECTORY / f"ifs_{init:%Y%m%d%H}.parquet"
        if path.exists():
            runs = load_runs(path=path)
            known = runs[runs.available_at.between(issue - 12*HOUR, issue + ISSUE_DELAY)]
            usable = known.dropna(subset=WEATHER[:-1])
            if expected.isin(usable.set_index(["point_id", "time_utc"]).index).all():
                return known
    return None


def observed(fresh, geo, cams, models, scores, days):
    # Только время загрузки датчиков и IFS наблюдалось. Доступность CAMS всё ещё модельная.
    archive = default_archive()
    times = issue_hours(archive, FRESH)
    parts = {h: [] for h in HORIZONS}
    for t in times[times <= fresh.index.max()]:
        weather = observed_weather(t)
        if weather is None:
            continue
        past, _ = observations(archive, t, t + ISSUE_DELAY, list(fresh.columns))
        index = pd.date_range(t-168*HOUR, t+48*HOUR, freq="h")
        values = past.reindex(index)
        # Цели начиная с T не попадают в признаки T благодаря shift(1).
        values.loc[t:] = fresh.reindex(index[index >= t]).to_numpy()
        builder = Builder(values, geo, weather, cams)
        for h in HORIZONS:
            if t+h*HOUR <= fresh.index.max():
                parts[h].append(forecasts(builder, pd.DatetimeIndex([t]), h, models))
    for h, frames in parts.items():
        if frames:
            data = pd.concat(frames, ignore_index=True)
            if len(data):
                record(data, "observed_inputs", h, len(fresh.loc[FRESH:])-h, scores, days)


def evaluate():
    geo = read("geography").set_index("location_id")
    raw = pd.read_parquet(FILE)
    cams = with_availability(raw)
    models = {"E6": load("hourly")["model"]}
    for name in ["control", "E7"]:
        models[name] = lgb.Booster(model_file=str(OUT / f"{name}.txt"))
    values = network()
    facts = target_observations(default_archive())
    fresh = facts.pivot(index="time_utc", columns="location_id", values="pm25").reindex(
        index=pd.date_range(FRESH - 168*HOUR, min(END, facts.time_utc.max()), freq="h"),
        columns=values.columns).astype("float32")
    scores, days = [], []
    observed(fresh, geo, cams, models, scores, days)
    weather = weather_archive()
    for label, v, first, meteo, delay in [
        ("fresh", fresh, FRESH, weather, 12),
        ("later_cams", fresh, FRESH, weather, 14),
        ("historical", values.loc[TEST-168*HOUR:], TEST, load_runs(), 12),
    ]:
        b = Builder(v, geo, meteo, with_availability(raw, delay))
        times = pd.date_range(first, v.index.max()-48*HOUR, freq="h")
        for h in HORIZONS:
            data = forecasts(b, times, h, models)
            record(data, label, h, len(times), scores, days)
            print(label, h, len(data), flush=True)
        pd.DataFrame(scores).to_csv(REPORT / "scores.csv", index=False)
        pd.concat(days, ignore_index=True).to_csv(REPORT / "daily.csv", index=False)


def intervals(daily):
    # Даты выпуска сохраняем целиком, чтобы не считать станции независимыми.
    rng = np.random.default_rng(SEED)
    result = []
    for (split, h), frame in daily.groupby(["split", "h"]):
        totals = frame.pivot(index="issue", columns="model", values="sum")
        if len(totals) < 2:
            continue
        sizes = frame[frame.model == "E7"].set_index("issue").loc[totals.index, "size"].to_numpy()
        picks = rng.integers(len(sizes), size=(2000, len(sizes)))
        for name in ["E6", "control", "CAMS"]:
            delta = (totals.E7 - totals[name]).to_numpy()
            boot = delta[picks].sum(axis=1) / sizes[picks].sum(axis=1)
            result.append(dict(split=split, h=h, reference=name, days=len(sizes), wins=(delta < 0).sum(),
                               delta_mae=delta.sum()/sizes.sum(), low=np.quantile(boot, .025),
                               high=np.quantile(boot, .975)))
    return pd.DataFrame(result)


def report():
    import matplotlib.pyplot as plt
    import mlflow
    from src.models.tracking import experiment

    scores = pd.read_csv(REPORT / "scores.csv")
    intervals(pd.read_csv(REPORT / "daily.csv")).to_csv(REPORT / "intervals.csv", index=False)
    runs = pd.read_parquet(FILE)
    coverage = runs.groupby("init_at").pm25_cams.count().reindex(INIT, fill_value=0)
    coverage.rename_axis("init_at").to_csv(REPORT / "coverage.csv")
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), layout="constrained")
    for ax, split, label in zip(axes, ["historical", "fresh"], ["Oct 1 – Dec 12", "Dec 13 – 22"]):
        table = scores[scores.split == split].pivot(index="h", columns="model", values="mae")
        for name in ["E6", "E7", "control", "CAMS", "E0"]:
            ax.plot(table.index, table[name], marker="o", label=name)
        ax.set_xticks([0, 3, 6, 12, 24, 48])
        ax.set_title(label + "  /  matched station forecasts")
        ax.set_xlabel("Forecast horizon (h)")
        ax.set_ylabel("MAE (µg/m³)")
        ax.grid(alpha=.2)
        ax.legend(ncol=2, fontsize=8)
    fig.savefig(REPORT / "comparison.png", dpi=150)
    plt.close(fig)
    for name, group in scores.groupby("model"):
        if name == "E0":
            continue
        with experiment("M2-CAMS", name, model=name, cams_delay=DELAY, horizons=HORIZONS,
                        source="Open-Meteo Single Runs / CAMS Global", runs=len(runs.init_at.unique())):
            if name in ("control", "E7"):
                mlflow.log_artifact(str(OUT / f"{name}.txt"), "models")
                mlflow.log_params(PARAMS)
            mlflow.log_artifact(__file__, "source")
            mlflow.log_artifacts(str(REPORT), "comparison")
            mlflow.log_metrics({f"{r.split}_h{r.h}_mae": r.mae for r in group.itertuples()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["train", "evaluate", "report"])
    args = parser.parse_args()
    {"train": train, "evaluate": evaluate, "report": report}[args.stage]()
