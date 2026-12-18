import hashlib

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd

from src import config as c
from src.features.forecast import Builder, HOUR, asof_runs
from src.models.forecast import categories, predict
from src.models.mapping import estimate, spatial_frame


def load(name):
    return joblib.load(c.ARTIFACTS_DIR / f"{name}.joblib")


def reasons(model, x):
    # LightGBM возвращает TreeSHAP, последний столбец — базовый уровень.
    names = np.asarray(model.feature_name())
    shap = model.predict(x[names], pred_contrib=True, num_threads=3)[:, :-1]
    order = np.argsort(-np.abs(shap), axis=1)[:, :3]
    return [[f"{names[j]}: {row[j]:+.2f} ug/m3" for j in indices] for row, indices in zip(shap, order)]


def infer(bundle, x, explain=False):
    method = np.full(len(x), "missing", dtype=object)
    pred = np.full(len(x), np.nan)
    why = [[] for _ in range(len(x))]
    for name, model in [(bundle["selected"], bundle["model"]), ("E3", bundle["fallback"])]:
        use = ~np.isfinite(pred) & x["last"].notna().to_numpy()
        if "weather_age" in model.feature_name():
            use &= x.weather_age.notna().to_numpy()
        if "pm25_cams" in model.feature_name():
            use &= x.pm25_cams.notna().to_numpy()
        if not use.any():
            continue
        try:
            result = predict(model, x.loc[use])
            if explain:
                for i, text in zip(np.flatnonzero(use), reasons(model, x.loc[use])):
                    why[i] = text
            pred[use], method[use] = result, name
        except lgb.basic.LightGBMError:
            continue
    fallback = ~np.isfinite(pred) & x.age.eq(0).to_numpy()
    pred[fallback], method[fallback] = x.loc[fallback, "last"], "E0"
    return pred, method, why


def provenance(x, method, bundle):
    grid = hashlib.sha256(repr(c.WEATHER_POINTS).encode()).hexdigest()[:12]
    fallback = np.select([method == "missing", method == "E0",
                          (method == "E3") & (bundle["selected"] != "E3")],
                         ["no history", "model unavailable", "forecast inputs or model unavailable"],
                         default="")
    return dict(weather_run_id=x.weather_run_id.values, weather_age=x.weather_age.values,
                point_id=x.point_id.values, weather_grid_id=grid, fallback_reason=fallback)


def make_builder(issue, observations, geography, weather, cams=None):
    # Вход: доступные к срезу факты с индексом начала часа UTC.
    issue = pd.Timestamp(issue).tz_convert("UTC")
    if issue != issue.floor("h"):
        raise ValueError("Issue must be an hour boundary")
    start = issue - 168 * HOUR
    if not observations.empty:
        start = min(start, observations.index.min())
    times = pd.date_range(start, issue, freq="h")
    values = observations[observations.index < issue].reindex(times)
    return issue, Builder(values, geography, weather, cams)


def station_hours(issue, builder, hourly, explain):
    stations = []
    origin = builder.values.index[-1:]
    for h in range(49):
        x, _, _, valid = builder.rows(origin, h, metadata=True)
        pred, method, why = infer(hourly, x, explain=explain)
        stations.append(pd.DataFrame(dict(location_id=builder.values.columns, issue=issue, h=h,
                                          time_utc=valid[0], pm25=pred, method=method, reasons=why,
                                          **provenance(x, method, hourly))))
    return pd.concat(stations, ignore_index=True)


def spatial_grid(issue, stations, geography, weather, mapping):
    series = stations.pivot(index="time_utc", columns="location_id", values="pm25")
    target = geography[geography.index < 0]
    w = pd.DataFrame(index=series.index, columns=["temp", "rh", "wind_speed", "blh"], dtype=float)
    if weather is not None:
        joined = asof_runs(weather, pd.DatetimeIndex([issue] * len(series)), series.index)
        if "center" in joined:
            w.loc[:, :] = joined["center"][w.columns].values
    sources = geography.loc[mapping["sources"]]
    features = spatial_frame(series, sources, target, w)
    grid = features[["location_id", "support", "reliable"]].copy()
    grid["time_utc"] = series.index.repeat(len(target))
    grid["pm25"] = estimate(features, mapping["model"])
    return grid


def hourly_grid(issue, observations, geography, weather=None, cams=None, *, hourly, mapping):
    """Почасовой прогноз для сервиса. Суточные модели и кластеры не нужны карте."""
    issue, builder = make_builder(issue, observations, geography, weather, cams)
    stations = station_hours(issue, builder, hourly, explain=False)
    return stations, spatial_grid(issue, stations, geography, weather, mapping)


def batch(issue, observations, geography, weather, cams=None):
    issue, builder = make_builder(issue, observations, geography, weather, cams)
    station_output = station_hours(issue, builder, load("hourly"), explain=True)
    daily = []
    for day in range(3, 8):
        x, _, _, valid = builder.rows(builder.values.index[-1:], day, True, metadata=True)
        bundle = load(f"day{day}")
        pred, method, _ = infer(bundle, x)
        daily.append(pd.DataFrame(dict(location_id=builder.values.columns, issue=issue, day=day,
                                       time_utc=valid[0], pm25=pred, method=method,
                                       category=np.where(np.isfinite(pred), categories(pred), np.nan),
                                       **provenance(x, method, bundle))))
    grid = spatial_grid(issue, station_output, geography, weather, load("mapping"))
    grid["cluster"] = grid.location_id.map(load("clusters")["labels"])
    return station_output, pd.concat(daily, ignore_index=True), grid
