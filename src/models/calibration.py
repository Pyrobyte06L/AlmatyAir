import mlflow
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import r2_score
from sklearn.model_selection import TimeSeriesSplit
from sklearn.neighbors import KNeighborsRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVR
from xgboost import XGBRegressor

from src import config as c
from src.models.tracking import SEED, experiment, report, save, scores
from src.processing.dataset import cutoff, pairs

FEATURES = ["pm25", "temp", "rh", "hour"]


def evaluate(model, d):
    y = d.pm25_ref
    pred = d.pm25.values if model is None else model.predict(d[FEATURES])
    metrics = scores(y, pred)
    wet = d.rh > 80
    metrics.update(r2=r2_score(y, pred), wet_hours=int(wet.sum()))
    metrics.update({"wet_" + k: v for k, v in scores(y[wet], pred[wet]).items()})
    return metrics


def train():
    data = pairs().sort_values("time_utc")
    kbtu, main, transfer = c.CALIBRATION_LOCATION_IDS
    primary = data[data.location_id == main]
    before = primary.time_utc < cutoff(c.CALIBRATION_TEST)
    train_set = primary[before]
    candidates = {
        "raw": None, "linear": LinearRegression(),
        "forest": RandomForestRegressor(n_estimators=100, min_samples_leaf=5, random_state=SEED, n_jobs=3),
        "xgb": XGBRegressor(max_depth=4, n_estimators=100, random_state=SEED, n_jobs=3),
        "svr": make_pipeline(StandardScaler(), SVR()),
        "knn": make_pipeline(StandardScaler(), KNeighborsRegressor(n_neighbors=15)),
    }
    rows = []
    for name, model in candidates.items():
        with experiment("M1", name, features=FEATURES):
            if model is not None:
                mlflow.log_params(model.get_params(deep=False))
            folds = []
            for i, j in TimeSeriesSplit(3).split(train_set):
                if model is not None:
                    model.fit(train_set.iloc[i][FEATURES], train_set.iloc[i].pm25_ref)
                folds.append(evaluate(model, train_set.iloc[j]))
            metrics = pd.DataFrame(folds).mean().to_dict()
            mlflow.log_metrics(metrics)
            rows.append(dict(model=name, **metrics))
    winner = min(rows[1:], key=lambda row: row["rmse"])["model"]
    model = candidates[winner].fit(train_set[FEATURES], train_set.pm25_ref)
    with experiment("M1", "frozen-" + winner, features=FEATURES):
        print(report("m1_validation", rows))
        results = []
        for label, subset in [("Respublika", primary[~before]), ("KBTU", data[data.location_id == kbtu]),
                              ("Qapparov", data[data.location_id == transfer])]:
            for name, estimator in [("raw", None), (winner, model)]:
                metrics = evaluate(estimator, subset)
                mlflow.log_metrics({f"{label}_{name}_{k}": v for k, v in metrics.items()})
                results.append(dict(station=label, model=name, **metrics))
        table = report("m1_test", results)
        print(table[["station", "model", "count", "rmse", "mae", "r2"]])
        errors = table.pivot(index="station", columns="model", values="rmse")
        apply = bool((errors[winner] < errors.raw).all() and rows[0]["rmse"] > min(r["rmse"] for r in rows[1:]))
        mlflow.log_param("apply_to_network", apply)
        loaded = save("calibration", dict(model=model, features=FEATURES, transfer=apply))
        sample = train_set[FEATURES].head()
        np.testing.assert_allclose(loaded["model"].predict(sample), model.predict(sample))
        print("Apply to AirGradient:", apply)


if __name__ == "__main__":
    train()
