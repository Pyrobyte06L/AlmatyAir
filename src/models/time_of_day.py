"""Train four independent E6 specialists from the existing hourly cache."""
import gc
import hashlib

import joblib
import lightgbm as lgb
import mlflow
import numpy as np
import pandas as pd

from src import config as c
from src.features.forecast import GRID
from src.features.time_periods import PERIODS, period_at
from src.models.forecast import PARAMS, TEST, VAL, WORK, cached, columns, predict
from src.models.inference import load
from src.models.tracking import experiment, scores

MODELS = c.ARTIFACTS_DIR / "time_of_day"
OUTPUT = c.FIGURES_DIR / "time_of_day"
EXPERIMENT = "M2_TimeOfDay"
FEATURES = columns(6)


def audit():
    rows = []
    digest = hashlib.sha256()
    for split in ("train", "validation"):
        for h in GRID:
            path = WORK / f"{split}_{h}.parquet"
            with path.open("rb") as f:
                digest.update(hashlib.file_digest(f, "sha256").digest())
            frame = cached(split, h, ["hour", "time_utc", "target", "h", "last"])
            t = frame.time_utc
            ok = t.lt(VAL) if split == "train" else t.between(VAL, TEST, inclusive="left")
            if not (ok.all() and frame.h.eq(h).all() and
                    frame.hour.eq(t.dt.tz_convert(c.TZ_LOCAL).dt.hour).all()):
                raise ValueError(f"Inconsistent timestamps in {path.name}")
            periods = period_at(t)
            usable = frame.target.notna() & frame["last"].notna()
            for period in PERIODS:
                mask = periods == period
                n = int((mask & usable).sum())
                if not n:
                    raise ValueError(f"No usable {split} targets for {period} at h={h}")
                rows.append(dict(split=split, h=h, period=period, rows=mask.sum(), usable=n,
                                 distinct_hours=frame.hour[mask].nunique()))
    return pd.DataFrame(rows), digest.hexdigest()


def subset(split, period):
    # Лаги и окна уже посчитаны на непрерывной истории до разделения по периодам.
    parts = []
    for h in GRID:
        frame = cached(split, h, FEATURES + ["target", "time_utc"])
        selected = frame.loc[period_at(frame.pop("time_utc")) == period]
        parts.append(selected.dropna(subset=["target", "last"]))
    return pd.concat(parts, ignore_index=True)


def fit(period, fingerprint):
    val = subset("validation", period)
    y = val.pop("target")
    train = subset("train", period)
    n = len(train)
    print(period, "training:", n, "validation:", len(val), flush=True)
    with experiment(EXPERIMENT, period.title() + "_LightGBM", period=period,
                    local_time=PERIODS[period], cache_sha256=fingerprint, horizons=GRID,
                    features=FEATURES, max_rounds=120, early_stopping=12, **PARAMS) as run_id:
        labels = train.pop("target")
        dataset = lgb.Dataset(train, label=labels, params=PARAMS).construct()
        del train, labels
        check = lgb.Dataset(val, label=y, reference=dataset)
        model = lgb.train(PARAMS, dataset, num_boost_round=120, valid_sets=[check],
                          callbacks=[lgb.early_stopping(12, verbose=False)])
        pred = predict(model, val)
        metrics = scores(y, pred)
        mlflow.log_metrics(dict(train_rows=n, trees=model.current_iteration(), **metrics))
        for h in GRID:
            mask = val.h == h
            mlflow.log_metrics({f"h{h}_{key}": v for key, v in scores(y[mask], pred[mask]).items()})
        # Равномерная выборка в каждом горизонте для вклада признаков TreeSHAP.
        sample = val.groupby("h", group_keys=False).sample(n=200, random_state=PARAMS["seed"])
        contrib = model.predict(sample, pred_contrib=True, num_threads=3)
        np.testing.assert_allclose(contrib.sum(axis=1), model.predict(sample, num_threads=3), atol=1e-6)
        importance = pd.DataFrame(dict(period=period, feature=FEATURES,
                                       mean_abs_shap=np.abs(contrib[:, :-1]).mean(axis=0),
                                       gain=model.feature_importance(importance_type="gain")))
        shap_file = OUTPUT / f"shap_{period}.csv"
        importance.sort_values("mean_abs_shap", ascending=False).to_csv(shap_file, index=False)
        mlflow.log_artifact(str(shap_file))
        path = MODELS / f"{period}.joblib"
        tmp = path.with_suffix(".tmp")
        joblib.dump(dict(period=period, model=model, run_id=run_id, fingerprint=fingerprint), tmp, compress=3)
        restored = joblib.load(tmp)
        np.testing.assert_allclose(predict(restored["model"], val), pred)
        tmp.replace(path)
        mlflow.log_artifact(str(path), "models")
        mlflow.log_artifact(str(OUTPUT / "sampling.csv"))
        return dict(period=period, train=n, trees=model.current_iteration(), run_id=run_id, **metrics)


def main():
    if load("hourly")["model"].feature_name() != FEATURES:
        raise ValueError("Frozen E6 schema does not match the cache configuration")
    MODELS.mkdir(exist_ok=True)
    OUTPUT.mkdir(exist_ok=True)
    counts, fingerprint = audit()
    print(counts.groupby(["period", "split"]).usable.sum(), flush=True)
    counts.to_csv(OUTPUT / "sampling.csv", index=False)
    summary = []
    for period in PERIODS:
        summary.append(fit(period, fingerprint))
        gc.collect()
    table = pd.DataFrame(summary)
    table.to_csv(OUTPUT / "training.csv", index=False)
    print(table.to_string(index=False))


if __name__ == "__main__":
    main()
