"""Данные для вкладки Place: причины прогноза, дни 3–7, оценка района и слой типов районов.

Причины и дни 3–7 считает updater вместе с выпуском карты (place_extras) и кладёт рядом с release.parquet
с тем же run_id. API берёт три ближайшие станции к ячейке и усредняет их с весом 1/расстояние².
Средние за год и зиму считаются из архива наблюдений, типы районов берутся из clusters.joblib (KMeans).
Запуск отдельно не нужен: модуль вызывают forecast.publish и api.py."""

import re
from functools import lru_cache

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd

from src import config
from src.collectors.osm import STATIC
from src.features.forecast import BASE, CALENDAR, NEIGHBORS, WEATHER
from src.map_routing.observations import atomic_parquet, default_archive
from src.map_routing.release import DIRECTORY, TO_METRES
from src.map_routing.team_artifacts import GEOGRAPHY
from src.models.inference import infer, make_builder

REASONS = DIRECTORY / "place_reasons.parquet"
DAYS = DIRECTORY / "place_days.parquet"
NEAREST = 3
MIN_EFFECT = 0.5  # µg/m³: меньший вклад не показываем как причину

# Признаки модели собираем в понятные человеку группы. SHAP складывается, поэтому вклад группы — сумма
GROUP_OF = {name: "recent" for name in BASE if name != "h"}
GROUP_OF.update({"h": "lead", "hour": "time", "weekday": "time", "month": "season", "holiday": "season", "heating": "season"})
GROUP_OF.update({"temp": "temp", "rh": "humidity", "precip": "rain", "blh": "mixing", "weather_age": "lead"})
GROUP_OF.update({name: "wind" for name in ("wind_speed", "wind_sin", "wind_cos", "calm")})
GROUP_OF.update({name: "neighbours" for name in NEIGHBORS})
GROUP_OF.update({name: "place" for name in STATIC})
GROUP_OF["pm25_cams"] = "cams"

# Как группа звучит для человека: (если поднимает прогноз, если опускает). Тексты на сайте — английские
TEXT = {
    "recent": ("The air here has been dirty for the last few hours", "The air here has been clean for the last few hours"),
    "neighbours": ("Sensors nearby are reading high", "Sensors nearby are reading low"),
    "mixing": ("Smoke is stuck under a low layer of air", "The air is mixing high, so smoke spreads out"),
    "wind": ("There is little wind to clear the smoke", "Wind is carrying the smoke away"),
    "temp": ("Cold weather means more heating", "Milder weather means less heating"),
    "humidity": ("The air is humid", "The air is dry"),
    "rain": ("No rain or snow to clean the air", "Rain or snow is cleaning the air"),
    "time": ("This time of day is usually dirtier", "This time of day is usually cleaner"),
    "season": ("Heating season is on", "It is not heating season"),
    "place": ("This spot is usually more polluted", "This spot is usually cleaner"),
    "cams": ("The regional CAMS forecast is high", "The regional CAMS forecast is low"),
}
SHOWN = list(TEXT)  # «lead» (горизонт, возраст погоды) человеку ничего не объясняет


def group_contributions(model, x):
    # TreeSHAP от LightGBM, последний столбец — базовый уровень, его отбрасываем
    names = model.feature_name()
    shap = model.predict(x[names], pred_contrib=True, num_threads=3)[:, :-1]
    frame = pd.DataFrame(shap, columns=names, index=x.index)
    return frame.T.groupby(lambda name: GROUP_OF.get(name, "lead")).sum().T


def explain(bundle, x):
    """Вклады групп для каждой станции. Та же логика выбора модели, что в inference.infer: E6, потом E3."""
    out = pd.DataFrame(np.nan, index=x.index, columns=SHOWN)
    done = np.zeros(len(x), dtype=bool)
    for model in (bundle["model"], bundle["fallback"]):
        use = ~done & x["last"].notna().to_numpy()
        if "weather_age" in model.feature_name():
            use &= x.weather_age.notna().to_numpy()
        if "pm25_cams" in model.feature_name():
            use &= x.pm25_cams.notna().to_numpy()
        if not use.any():
            continue
        try:
            groups = group_contributions(model, x.loc[use])
        except lgb.basic.LightGBMError:
            continue
        shown = groups.columns.intersection(SHOWN)
        out.loc[groups.index, shown] = groups[shown].to_numpy()
        done |= use
    return out


def place_extras(issue, values, geography, weather, hourly):
    """Причины по станциям на 1–48 ч и прогноз на дни 3–7 для того же выпуска. Час 0 — замер, его не объясняем."""
    issue, builder = make_builder(issue, values, geography, weather)
    origin = builder.values.index[-1:]
    stations = builder.values.columns
    rows = []
    for h in range(1, 49):
        x, _, _, valid = builder.rows(origin, h, metadata=True)
        x = x.reset_index(drop=True)
        rows.append(explain(hourly, x).assign(location_id=stations, h=h, time_utc=valid[0]))
    reasons = pd.concat(rows, ignore_index=True)
    days = []
    for day in range(3, 8):
        path = config.ARTIFACTS_DIR / f"day{day}.joblib"
        if not path.exists():
            continue
        x, _, _, valid = builder.rows(origin, day, True, metadata=True)
        pred, _, _ = infer(joblib.load(path), x)
        date = valid[0].tz_convert(config.TZ_LOCAL).date().isoformat()
        days.append(pd.DataFrame(dict(location_id=stations, day=day, date=date, pm25=pred)))
    days = pd.concat(days, ignore_index=True) if days else pd.DataFrame(columns=["location_id", "day", "date", "pm25"])
    return reasons, days


def save_extras(run_id, reasons, days):
    atomic_parquet(reasons.assign(run_id=run_id), REASONS)
    atomic_parquet(days.assign(run_id=run_id), DAYS)


@lru_cache(maxsize=4)
def read_cached(path, stamp):
    return pd.read_parquet(path)


def extras(path, run_id):
    """Файл с причинами или днями, если он от того же выпуска, что и карта. Иначе None."""
    try:
        # Файл заменяется атомарно, поэтому новый inode надёжнее времени изменения: у него грубая точность
        info = path.stat()
        frame = read_cached(path, (info.st_ino, info.st_mtime_ns, info.st_size))
    except FileNotFoundError:
        return None
    if frame.empty or frame.run_id.iloc[0] != run_id:
        return None
    return frame


@lru_cache(maxsize=1)
def station_xy():
    geo = pd.read_parquet(GEOGRAPHY, columns=["location_id", "lat", "lon"])
    geo = geo[geo.location_id > 0]
    x, y = TO_METRES.transform(geo.lon.to_numpy(), geo.lat.to_numpy())
    return pd.DataFrame({"x": x, "y": y}, index=geo.location_id.to_numpy())


def nearest_weights(x, y, candidates, k=NEAREST):
    """Веса 1/расстояние² для k ближайших станций из списка (ближе 100 м считаем как 100 м)."""
    xy = station_xy().reindex(pd.Index(candidates).unique()).dropna()
    if xy.empty:
        return pd.Series(dtype=float)
    distance = np.hypot(xy.x - x, xy.y - y).nsmallest(k)
    weights = 1 / np.maximum(distance, 100.0) ** 2
    return weights / weights.sum()


def point_reasons(reasons, x, y):
    """Топ-3 причины для каждого часа: {h: [{text, effect}, …]}."""
    explained = reasons.dropna(subset=SHOWN, how="all")
    weights = nearest_weights(x, y, explained.location_id)
    if weights.empty:
        return {}
    near = explained[explained.location_id.isin(weights.index)]
    out = {}
    for h, rows in near.groupby("h"):
        rows = rows.set_index("location_id")[SHOWN]
        w = weights.reindex(rows.index)
        effect = rows.mul(w / w.sum(), axis=0).sum()
        top = effect[effect.abs() >= MIN_EFFECT].abs().sort_values(ascending=False).index[:3]
        out[int(h)] = [{"text": TEXT[g][0 if effect[g] > 0 else 1], "effect": round(float(effect[g]), 1)} for g in top]
    return out


def point_days(days, x, y):
    known = days.dropna(subset=["pm25"])
    weights = nearest_weights(x, y, known.location_id)
    if weights.empty:
        return []
    out = []
    for (day, date), rows in known[known.location_id.isin(weights.index)].groupby(["day", "date"]):
        w = weights.reindex(rows.location_id).to_numpy()
        out.append({"date": date, "pm25": round(float((rows.pm25.to_numpy() * w).sum() / w.sum()), 1)})
    return out


def idw(cells, stations, values, k=NEAREST):
    """Значения станций на ячейки: k ближайших станций с весом 1/расстояние²."""
    values = values.dropna()
    xy = stations.reindex(values.index)
    d = np.hypot(cells.x.to_numpy()[:, None] - xy.x.to_numpy()[None, :],
                 cells.y.to_numpy()[:, None] - xy.y.to_numpy()[None, :])
    idx = np.argsort(d, axis=1)[:, :k]
    w = 1 / np.maximum(np.take_along_axis(d, idx, axis=1), 100.0) ** 2
    return pd.Series((w * values.to_numpy()[idx]).sum(axis=1) / w.sum(axis=1), index=cells.index)


def cluster_names(names):
    """Названия типов районов по-человечески: от самого чистого к самому грязному по зимнему среднему."""
    winter, peak = {}, {}
    for key, text in names.items():
        found = re.search(r"Winter mean (\d+).*peak (\d\d):00", text)
        if not found:
            return {key: (key, text.replace("ug/m3", "µg/m³")) for key, text in names.items()}
        winter[key], peak[key] = float(found.group(1)), found.group(2)
    order = sorted(names, key=winter.get)
    labels = ["Cleaner areas", "Typical areas", "Most polluted areas"] if len(order) == 3 else [f"Type {i + 1}" for i in range(len(order))]
    return {key: (rank, f"{labels[rank]}: winter average {winter[key]:.0f} µg/m³, worst at {peak[key]}:00")
            for rank, key in enumerate(order)}


@lru_cache(maxsize=1)
def area_table():
    """Для каждой ячейки 500 м: среднее за последние 365 дней, за зиму, место по чистоте и тип района."""
    from src.map_routing.evaluation import target_observations

    values = target_observations(default_archive())
    end = values.time_utc.max()
    values = values[values.time_utc > end - pd.Timedelta(days=365)]
    local = values.time_utc.dt.tz_convert(config.TZ_LOCAL)
    winter = values[local.dt.month.isin([12, 1, 2])]
    hours = values.groupby("location_id").size()
    good = hours[hours >= 24 * 90].index  # станция мерила хотя бы три месяца из года
    stations = station_xy()
    geo = pd.read_parquet(GEOGRAPHY, columns=["location_id", "lat", "lon"])
    cells = geo[geo.location_id < 0].set_index("location_id")
    cx, cy = TO_METRES.transform(cells.lon.to_numpy(), cells.lat.to_numpy())
    cells = pd.DataFrame({"x": cx, "y": cy, "lat": cells.lat, "lon": cells.lon}, index=cells.index)
    year = values[values.location_id.isin(good)].groupby("location_id").pm25.mean()
    win = winter[winter.location_id.isin(good)].groupby("location_id").pm25.mean()
    table = cells.assign(year=idw(cells, stations, year.reindex(stations.index)),
                         winter=idw(cells, stations, win.reindex(stations.index)))
    # «Чище, чем X% города»: доля ячеек, где среднее за год выше, чем здесь
    ordered = np.sort(table.year.dropna().to_numpy())
    above = len(ordered) - np.searchsorted(ordered, table.year.to_numpy(), side="right")
    table["cleaner_than"] = np.where(table.year.notna(), np.round(100 * above / max(len(ordered), 1)), np.nan)
    bundle = joblib.load(config.ARTIFACTS_DIR / "clusters.joblib")
    names = cluster_names(bundle["names"])
    labels = pd.Series(bundle["labels"]).reindex(table.index)
    table["cluster"] = labels.map(lambda k: names[k][0] if pd.notna(k) and k in names else None)
    table["cluster_name"] = labels.map(lambda k: names[k][1] if pd.notna(k) and k in names else None)
    table.attrs["period"] = (values.time_utc.min(), end)
    return table
