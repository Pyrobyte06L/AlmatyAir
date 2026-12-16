import argparse
import gc

import joblib
import lightgbm as lgb
import mlflow
import numpy as np
import pandas as pd

from src import config as c
from src.features.forecast import BASE, Builder, GRID, GROUPS, HOUR, load_runs
from src.models.tracking import SEED, experiment, report, save, scores
from src.processing.dataset import cutoff, network, read

WORK = c.ARTIFACTS_DIR / "training" / "hourly"
VAL, TEST = cutoff(c.VALIDATION_START), cutoff(c.TEST_START)
PARAMS = dict(objective="regression_l1", learning_rate=.1, num_leaves=31, max_bin=63,
              num_threads=3, seed=SEED, force_col_wise=True, verbosity=-1)


def categories(x):
    # Суточные пороги PM2.5 EPA, границы включают десятые доли.
    return np.searchsorted([9.1, 35.5, 55.5, 125.5, 225.5], x, side="right")


def columns(level, omit=None):
    return [col for i, group in GROUPS.items() if i <= level and i != omit for col in group]


def origins(values, h, split, daily=False):
    times = values.index
    if daily:
        local = times.tz_convert(c.TZ_LOCAL)
        times = times[local.hour == 0]
        start = times + 24*h*HOUR
        end = start + 24*HOUR
    else:
        start = times + h*HOUR
        end = start + HOUR
    if split == "train":
        mask = end <= VAL
        if not daily and h > 6:
            mask &= times.hour % 3 == 0
    elif split == "validation":
        mask = (start >= VAL) & (end <= TEST)
    elif split == "test":
        mask = (start >= TEST) & (end <= values.index.max() + HOUR)
    else:
        raise ValueError(split)
    return times[mask]


def build_cache(builder, horizons, daily=False):
    WORK.mkdir(parents=True, exist_ok=True)
    for split in ("train", "validation"):
        for h in horizons:
            times = origins(builder.values, h, split, daily)
            X, y, naive, valid = builder.rows(times, h, daily)
            X["target"] = y
            X["yesterday"] = naive
            X["time_utc"] = valid.repeat(len(builder.values.columns))
            if split == "train":
                X = X.dropna(subset=["target", "last"])
            X.to_parquet(WORK / f"{split}_{h}.parquet", index=False)
            print(split, h, len(X), flush=True)


def cached(split, h, features=None):
    return pd.read_parquet(WORK / f"{split}_{h}.parquet", columns=features)


class Blocks(lgb.Sequence):
    # Создаём бины LightGBM по блокам, без копии всей матрицы в оперативной памяти.
    def __init__(self, path, shape):
        self.data = np.memmap(path, mode="r", dtype="float32", shape=shape)

    def __len__(self):
        return len(self.data)

    def __getitem__(self, item):
        return self.data[item].astype("float64")


def fit_tree(horizons, features):
    labels = []
    path = WORK / "training.bin"
    with path.open("wb") as stream:
        for h in horizons:
            frame = cached("train", h, features + ["target"])
            labels.append(frame.pop("target").to_numpy(copy=True))
            frame.to_numpy(np.float32).tofile(stream)
    y = np.concatenate(labels)
    blocks = Blocks(path, (len(y), len(features)))
    train = lgb.Dataset(blocks, label=y, feature_name=features, params=PARAMS).construct()
    del blocks, labels, y, frame
    gc.collect()
    val = pd.concat([cached("validation", h, features + ["target"]) for h in horizons],
                    ignore_index=True).dropna(subset=["target"])
    target = val.pop("target")
    check = lgb.Dataset(val, label=target, reference=train)
    return lgb.train(PARAMS, train, num_boost_round=120, valid_sets=[check],
                     callbacks=[lgb.early_stopping(12, verbose=False)])


def fit_linear(horizons):
    # Точное решение МНК через последовательное QR-разложение блоков.
    medians = {}
    for k in BASE:
        if k.startswith(("missing", "count")) or k == "h":
            medians[k] = 0.
        else:
            col = np.concatenate([cached("train", h, [k])[k].values for h in horizons])
            medians[k] = float(np.nanmedian(col))
    r = np.empty((0, len(BASE)+2))
    for h in horizons:
        x = cached("train", h, BASE + ["target"]).fillna(medians)
        block = np.column_stack([np.ones(len(x)), x])
        r = np.linalg.qr(np.vstack([r, block]), mode="r")
    coefs = np.linalg.lstsq(r[:, :-1], r[:, -1], rcond=None)[0]
    return dict(medians=medians, coef=coefs[1:], intercept=coefs[0])


def predict(model, X):
    if isinstance(model, dict):
        y = X[BASE].fillna(model["medians"]).to_numpy() @ model["coef"] + model["intercept"]
    else:
        y = model.predict(X[model.feature_name()], num_threads=3)
    return np.where(X["last"].notna(), np.maximum(0, y), np.nan)


def climatology(values):
    train = values[values.index < VAL]
    t = train.index.tz_convert(c.TZ_LOCAL)
    return train.groupby([t.month, t.day_of_week, t.hour]).mean(), train.groupby([t.day_of_week, t.hour]).mean()


def climate_prediction(climate, valid, daily):
    times = valid
    if daily:
        times = valid.repeat(24) + pd.to_timedelta(np.tile(np.arange(24), len(valid)), unit="h")
    t = times.tz_convert(c.TZ_LOCAL)
    x = climate[0].reindex(list(zip(t.month, t.day_of_week, t.hour))).values
    fallback = climate[1].reindex(list(zip(t.day_of_week, t.hour))).values
    pred = np.where(np.isfinite(x), x, fallback)
    if daily:
        pred = pred.reshape(len(valid), 24, -1).mean(axis=1)
    return pred.ravel()


def metrics(y, pred, n):
    out = scores(y, pred)
    mask = np.isfinite(y) & np.isfinite(pred)
    if mask.any():
        out["category_accuracy"] = (categories(y[mask]) == categories(pred[mask])).mean()
        actual, forecast = [pd.DataFrame(np.where(mask, a, np.nan).reshape(-1, n)).mean(axis=1)
                            for a in (y, pred)]
        out["city_mae"] = (actual - forecast).abs().mean()
    return out


def evaluate(frame, h, models, climate, n, daily=False, winter=False):
    y = frame.target.to_numpy()
    valid = pd.DatetimeIndex(frame.time_utc.iloc[::n])
    predictions = {"E0": frame["last"].values, "E1": frame.yesterday.values,
                   "climate": climate_prediction(climate, valid, daily)}
    if "pm25_cams" in frame and frame.pm25_cams.notna().any():
        predictions["CAMS"] = frame.pm25_cams.values
    for name, model in models.items():
        pred = predict(model, frame)
        if not isinstance(model, dict) and "weather_age" in model.feature_name():
            covered = frame.weather_age.notna().to_numpy()
            if "pm25_cams" in model.feature_name():
                covered &= frame.pm25_cams.notna().to_numpy()
            predictions[name + "_available"] = np.where(covered, pred, np.nan)
            pred = np.where(covered, pred, predictions["E3"])
        predictions[name] = pred
    rows = []
    for name, pred in predictions.items():
        row = dict(model=name, h=h, **metrics(y, pred, n))
        for base in ("E0", "E1", "climate", "CAMS"):
            if base not in predictions:
                continue
            mask = np.isfinite(y) & np.isfinite(pred) & np.isfinite(predictions[base])
            if mask.any():
                ref = np.abs(y[mask] - predictions[base][mask]).mean()
                if ref > 0:
                    row[base + "_gain_pct"] = 100 * (1 - np.abs(y[mask] - pred[mask]).mean()/ref)
        if winter:
            sel = valid.tz_convert(c.TZ_LOCAL).month.isin([12, 1, 2]).repeat(n)
            row["winter_mae"] = scores(y[sel], pred[sel]).get("mae")
        rows.append(row)
    return rows


def train(builder, horizons, daily=False, baseline=False, resume=False):
    global WORK
    label = f"day{horizons[0]}" if daily else "hourly"
    WORK = c.ARTIFACTS_DIR / "training" / label
    climate = climatology(builder.values)
    n = len(builder.locations)
    build_cache(builder, horizons, daily)
    models = {}
    levels = [3, 6] if daily else [2, 3] if baseline else [2, 3, 4, 5, 6]
    if builder.cams is not None and not daily and not baseline:
        levels.append(7)
    quality = {}
    results = []
    if resume:
        initial = joblib.load(WORK / "hourly_baselines.joblib")
        if not initial["columns"].equals(builder.values.columns) or not initial["index"].equals(builder.values.index):
            raise ValueError("Station archive changed; train baselines again")
        models, quality, results = initial["models"], initial["quality"], initial["results"]

    def candidate(level, omit=None):
        name = f"E{level}" + (f"_without_{omit}" if omit else "")
        features = columns(level, omit)
        print(label, name, flush=True)
        with experiment("M2", label + "-" + name, features=features, horizons=horizons,
                        **(PARAMS if level > 2 else {})):
            model = fit_linear(horizons) if level == 2 else fit_tree(horizons, features)
            if level > 2:
                mlflow.log_metric("trees", model.current_iteration())
            subset = {"E3": models["E3"]} if level > 3 else {}
            subset[name] = model
            errors = []
            for h in horizons:
                frame = cached("validation", h)
                rows = evaluate(frame, h, subset, climate, n, daily)
                for row in rows:
                    if row["model"] == name:
                        if daily or h <= 6:
                            errors.append(row["mae"])
                        mlflow.log_metrics({f"h{h}_{k}": v for k, v in row.items() if k not in ("model", "h")})
                    if row["model"].startswith(name) or (level == levels[0] and row["model"] not in subset):
                        results.append(row)
            if omit is None:
                quality[name] = np.mean(errors)
                models[name] = model
                save(label + "_" + name, model)
            print(name, np.mean(errors), flush=True)

    for level in levels:
        if f"E{level}" not in models:
            candidate(level)
    if baseline:
        joblib.dump(dict(models=models, quality=quality, results=results,
                         columns=builder.values.columns, index=builder.values.index), WORK / "hourly_baselines.joblib")
        return
    best = min((k for k in quality if k != "E2"), key=quality.get)
    if not daily:
        for omit in range(3, int(best[1])+1):
            candidate(int(best[1]), omit)
    with experiment("M2", label + "-selection", selected=best, horizons=horizons):
        report(label + "_validation", results)
        bundle = dict(selected=best, model=models[best], fallback=models["E3"], climate=climate)
        loaded = save(label, bundle)
        sample = cached("validation", horizons[0]).head(10)
        np.testing.assert_allclose(predict(loaded["model"], sample), predict(models[best], sample))


def make_builder(delay=0, extra_delay=0):
    geo = read("geography").set_index("location_id")
    return Builder(network(), geo, load_runs(), load_runs("cams"), delay, extra_delay)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["baselines", "hourly", "daily"])
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.stage == "baselines":
        train(Builder(network(), read("geography").set_index("location_id")), GRID, baseline=True)
        raise SystemExit(0)
    builder = make_builder()
    if builder.weather is None or builder.weather.available_at.max() < TEST - 6*HOUR:
        raise ValueError("Complete the historical weather archive through validation before model selection")
    if args.stage == "hourly":
        train(builder, GRID, resume=args.resume)
    else:
        for day in range(3, 8):
            train(builder, [day], True)
