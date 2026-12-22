from functools import lru_cache

import holidays
import numpy as np
import pandas as pd

from src import config as c
from src.collectors.osm import STATIC
from src.features.spatial import neighbor_history
from src.processing.dataset import stations

HOUR = pd.Timedelta(hours=1)
GRID = [0, 1, 2, 3, 4, 5, 6, 9, 12, 18, 24, 30, 36, 42, 48]
LAGS = [1, 2, 3, 6, 12, 24, 48, 168]
BASE = ["h", "last", "age", "delta1", "delta24"] + [
    f"{key}{lag}" for lag in LAGS for key in ("lag", "missing")
] + [f"{key}{window}" for window in (3, 6, 24) for key in ("mean", "std", "count")]
CALENDAR = ["hour", "weekday", "month", "holiday", "heating"]
WEATHER = ["temp", "rh", "wind_speed", "wind_sin", "wind_cos", "calm", "precip", "blh", "weather_age"]
NEIGHBORS = ["near_mean", "near_median", "near_min", "near_max", "near_count"]
GROUPS = {2: BASE, 3: CALENDAR, 4: WEATHER, 5: NEIGHBORS, 6: STATIC, 7: ["pm25_cams"]}


def history(values, delay=0):
    # Индекс строки — T; даже при нулевой задержке час T ещё не завершён.
    closed = values.shift(1 + delay)
    age = closed.isna().cumsum()
    age = age - age.where(closed.notna()).ffill()
    result = {"last": closed.ffill().values, "age": (age + delay).values}
    for lag in LAGS:
        x = values.shift(lag).values if lag > delay else np.full(values.shape, np.nan)
        result[f"lag{lag}"] = x
        result[f"missing{lag}"] = np.isnan(x)
    result["delta1"] = result["lag1"] - result["lag2"]
    result["delta24"] = result["lag1"] - result["lag24"]
    for n in [3, 6, 24]:
        roll = closed.rolling(n - delay, min_periods=1)
        result[f"mean{n}"] = roll.mean().values
        result[f"std{n}"] = roll.std().values
        result[f"count{n}"] = roll.count().values
    near = neighbor_history(closed.values, stations().loc[values.columns])
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for stat in ("mean", "median", "min", "max"):
            result["near_" + stat] = getattr(np, "nan" + stat)(near, axis=2)
    result["near_count"] = np.isfinite(near).sum(axis=2)
    return {key: arr.astype("float32") for key, arr in result.items()}


@lru_cache
def calendar(year):
    return holidays.country_holidays("KZ", years=year)


def time_features(valid):
    local = valid.tz_convert(c.TZ_LOCAL)
    dates = local.date
    # Даты начала подачи и отключения тепла по сообщениям акимата Алматы.
    heating = ((local >= "2025-10-08") & (local < "2026-04-03")) | (local >= "2026-10-09")
    return dict(hour=local.hour, weekday=local.day_of_week, month=local.month,
                holiday=[day in calendar(day.year) for day in dates], heating=heating)


def load_runs(kind="weather", path=None):
    directory = c.PROCESSED_DIR / f"{kind}_runs"
    paths = [path] if path is not None else sorted(directory.glob("*.parquet"))
    if not paths:
        return None
    if kind == "cams":
        # Старые снимки со временем скачивания без запуска нельзя выдавать за архив прогнозов.
        import pyarrow.parquet as pq
        required = {"init_at", "available_at", "time_utc", "pm25_cams"}
        paths = [p for p in paths if required.issubset(pq.read_schema(p).names)]
        if not paths:
            return None
    df = pd.read_parquet(paths, columns=["point_id", "time_utc", "init_at", "available_at",
                                         "weather_run_id", "temp", "rh", "precip", "wind_speed",
                                         "wind_dir", "blh"] if kind == "weather" else None)
    if kind == "weather":
        angle = np.deg2rad(df.pop("wind_dir"))
        df["wind_sin"], df["wind_cos"] = np.sin(angle), np.cos(angle)
        df["calm"] = df.wind_speed.eq(0)
    else:
        df = df.dropna(subset=["init_at", "available_at", "time_utc", "pm25_cams"])
        if df.empty:
            return None
        df["point_id"] = "center"
    return df


def asof_runs(runs, issues, valid, daily=False, extra_delay=0, cams=False):
    # Поиск отдельно для каждого часа действия. Старый полный выпуск пригоден,
    # если более новый не содержит нужного горизонта.
    cols = ["pm25_cams"] if cams else WEATHER[:-1]
    keys = ["point_id", "init_at", "available_at", "time_utc"]
    if "weather_run_id" in runs:
        keys.append("weather_run_id")
    clean = runs[runs.available_at.between(issues.min() - (12+extra_delay)*HOUR,
                                           issues.max() + pd.Timedelta(minutes=10))]
    clean = clean.dropna(subset=cols)
    if daily:
        clean = clean.copy()
        clean["time_utc"] = clean.time_utc.dt.tz_convert(c.TZ_LOCAL).dt.normalize().dt.tz_convert("UTC")
        grouped = clean.groupby(keys)[cols]
        clean = grouped.mean().loc[grouped.size() == 24].reset_index()
    cutoff = issues + pd.Timedelta(minutes=10) - extra_delay * HOUR
    left = pd.DataFrame({"cut": cutoff, "time_utc": valid})
    out = {}
    for p, table in clean.groupby("point_id"):
        right = table.sort_values(["available_at", "init_at"]).copy()
        right["available_at"] = right.available_at.astype(left.cut.dtype)
        right["time_utc"] = right.time_utc.astype(left.time_utc.dtype)
        joined = pd.merge_asof(left, right, left_on="cut", right_on="available_at",
                               by="time_utc", direction="backward", tolerance=12 * HOUR)
        joined["weather_age"] = (issues - joined.init_at) / HOUR
        out[p] = joined
    return out


class Builder:
    def __init__(self, values, geography, weather=None, cams=None, delay=0, extra_delay=0):
        self.values = values
        self.history = history(values, delay)
        self.locations = stations().loc[values.columns]
        self.geo = geography.loc[values.columns]
        self.weather, self.cams = weather, cams
        self.delay, self.extra_delay = delay, extra_delay
        days = values.tz_convert(c.TZ_LOCAL).resample("D")
        self.daily = days.mean().where(days.count() == 24).tz_convert("UTC")

    def prepare(self, issues, h, daily=False):
        if daily:
            valid = (issues.tz_convert(c.TZ_LOCAL).normalize() + pd.Timedelta(days=h)).tz_convert("UTC")
        else:
            valid = issues + h * HOUR
        features = time_features(valid)
        weather = asof_runs(self.weather, issues, valid, daily, self.extra_delay) if self.weather is not None else {}
        cams = asof_runs(self.cams, issues, valid, daily, cams=True) if self.cams is not None else {}
        return valid, features, weather, cams

    def rows(self, issues, h, daily=False, metadata=False):
        valid, calendar_features, weather, cams = self.prepare(issues, h, daily)
        n = len(self.locations)
        idx = self.values.index.get_indexer(issues)
        if (idx < 0).any():
            raise ValueError("Missing forecast origin")
        columns = {k: x[idx].ravel() for k, x in self.history.items()}
        columns["h"] = np.full(len(idx)*n, h)
        for k, x in calendar_features.items():
            columns[k] = np.repeat(x, n)
        for k in STATIC:
            columns[k] = np.tile(self.geo[k].values, len(idx))
        for k in WEATHER:
            x = np.full((len(idx), n), np.nan, dtype="float32")
            for point, joined in weather.items():
                x[:, self.locations.point_id.eq(point)] = joined[k].to_numpy()[:, None]
            columns[k] = x.ravel()
        if cams:
            columns["pm25_cams"] = np.repeat(cams["center"].pm25_cams.to_numpy(), n)
        elif self.cams is not None:
            columns["pm25_cams"] = np.nan
        X = pd.DataFrame(columns, dtype="float32")
        if metadata:
            run_id = np.full((len(idx), n), None, dtype=object)
            for point, joined in weather.items():
                run_id[:, self.locations.point_id.eq(point)] = joined.weather_run_id.to_numpy()[:, None]
            X["weather_run_id"] = run_id.ravel()
            X["point_id"] = np.tile(self.locations.point_id, len(idx))
        y = (self.daily if daily else self.values).reindex(valid).values.ravel()
        if daily:
            yesterday = self.daily.reindex(valid - pd.Timedelta(days=h+1)).values.ravel()
        else:
            yesterday = self.values.reindex(valid - 24*HOUR).values.ravel()
            if h + self.delay >= 24:
                yesterday = np.full(len(y), np.nan)
        return X, y, np.where(np.isfinite(yesterday), yesterday, X["last"]), valid
