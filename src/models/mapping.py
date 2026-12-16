import lightgbm as lgb
import mlflow
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import GroupKFold

from src import config as c
from src.collectors.osm import STATIC
from src.features.spatial import distances, interpolate
from src.models.tracking import SEED, experiment, report, save, scores
from src.processing.dataset import cutoff, network, read

FEATURES = ["idw", "distance", "hour", "temp", "rh", "wind_speed", "blh", *STATIC]


def spatial_frame(values, source, target, weather):
    d = distances(target, source)
    d[target.index.to_numpy()[:, None] == source.index.to_numpy()] = np.inf
    arrays = interpolate(values[source.index].to_numpy(), d)
    x = pd.DataFrame({k: a.ravel() for k, a in arrays.items()})
    x["city"] = np.repeat(values[source.index].mean(axis=1).values, len(target))
    x["hour"] = values.index.tz_convert(c.TZ_LOCAL).hour.repeat(len(target))
    for k in STATIC:
        x[k] = np.tile(target[k].values, len(values))
    for k in ("temp", "rh", "wind_speed", "blh"):
        x[k] = np.repeat(weather[k].reindex(values.index).values, len(target))
    x["location_id"] = np.tile(target.index, len(values))
    x["month"] = values.index.tz_convert(c.TZ_LOCAL).month.repeat(len(target))
    return x


def fit(x, y, name):
    good = np.isfinite(y) & x.idw.notna().values
    if name == "forest":
        model = RandomForestRegressor(n_estimators=40, max_depth=12, min_samples_leaf=10,
                                      random_state=SEED, n_jobs=3)
    else:
        model = lgb.LGBMRegressor(n_estimators=100, n_jobs=3, random_state=SEED, verbosity=-1)
    return model.fit(x.loc[good, FEATURES], y[good])


def estimate(x, model):
    if model is None:
        return x.idw.to_numpy()
    return np.where(x.idw.notna(), np.maximum(model.predict(x[FEATURES]), 0), np.nan)


def compare(x, y, models, split):
    pred = {key: x[key].to_numpy() for key in ("city", "nearest", "idw")}
    pred.update({k: estimate(x, m) for k, m in models.items()})
    rows = []
    for group, mask in {"all": np.ones(len(y), bool), "winter": x.month.isin([12, 1, 2]),
                        "summer": x.month.isin([6, 7, 8]), "0-2km": x.distance <= 2000,
                        "2-5km": x.distance > 2000, "unsupported": x.idw.isna()}.items():
        for name, p in pred.items():
            row = scores(y[mask], p[mask])
            common = mask & x.idw.notna()
            row["common_mae"] = scores(y[common], p[common]).get("mae")
            rows.append(dict(split=split, group=group, model=name, **row))
    return rows


def train():
    values = network()
    loc = read("geography").set_index("location_id").loc[values.columns]
    weather = read("weather_hourly").query("point_id == 'center'").set_index("time_utc")
    training = values[values.index < cutoff(c.VALIDATION_START)]
    loc = loc.loc[training.count() > 0]
    density = (distances(loc, loc) <= 2000).sum(axis=1)
    order = np.argsort(density, kind="stable")
    hidden = loc.iloc[np.r_[order[:5], order[-5:]]]
    visible = loc.drop(hidden.index)
    cv = GroupKFold(n_splits=5)
    rows = []
    with experiment("M3", "station-holdout", hidden=list(hidden.index), features=FEATURES,
                    radius=5000, power=2, neighbors=5):
        for fold, (a, b) in enumerate(cv.split(visible, groups=visible.index)):
            source, target = visible.iloc[a], visible.iloc[b]
            x = spatial_frame(training, source, source, weather)
            y = training[source.index].values.ravel()
            models = {k: fit(x, y, k) for k in ("forest", "lightgbm")}
            check = spatial_frame(training, source, target, weather)
            rows.extend(compare(check, training[target.index].values.ravel(), models, f"fold{fold}"))
            print("Completed fold", fold, flush=True)
        tab = pd.DataFrame(rows).query("group == 'all'")
        mae = tab.groupby("model").common_mae.mean()
        print(mae)
        selected = mae[["idw", "forest", "lightgbm"]].idxmin()
        mlflow.log_param("selected", selected)
        mlflow.log_metrics(mae.add_prefix("cv_mae_").to_dict())
        x = spatial_frame(training, visible, visible, weather)
        models = {k: fit(x, training[visible.index].values.ravel(), k) for k in ("forest", "lightgbm")}
        for name, part in [("hidden", training), ("future", values[values.index >= cutoff(c.TEST_START)])]:
            check = spatial_frame(part, visible, hidden, weather)
            rows.extend(compare(check, part[hidden.index].values.ravel(), models, name))
        results = report("m3_spatial", rows)
        print(results.query("group == 'all' and split in ['hidden', 'future']"))
        save("mapping", dict(model=models.get(selected), selected=selected, sources=list(visible.index),
                             hidden=list(hidden.index), features=FEATURES))


if __name__ == "__main__":
    train()
