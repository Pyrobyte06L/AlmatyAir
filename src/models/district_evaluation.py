"""Offline paired A/B/C comparisons on measured city targets only."""
import mlflow
import numpy as np
import pandas as pd

from src import config as c
from src.features.forecast import HOUR, load_runs
from src.features.spatial import distances
from src.models.districts import CITY, EXPERIMENT, OUTPUT, zones
from src.models.district_inference import load_models, route
from src.models.forecast import categories, make_builder, origins
from src.models.inference import make_builder as issue_builder
from src.models.tracking import experiment
from src.processing.dataset import read

VARIANTS = ("A", "B", "C")


def paired(truth, predictions, methods):
    # Сравниваем только строки с наблюдением и тремя прогнозами.
    valid = np.isfinite(truth)
    common = valid & np.isfinite(predictions).all(axis=0)
    terms = dict(targets=valid, count=common)
    for name, pred, method in zip(VARIANTS, predictions, methods, strict=True):
        error = np.where(common, pred - truth, 0.)
        terms[name + "_available"] = valid & np.isfinite(pred)
        terms[name + "_fallback"] = common & np.isin(method, ["E0", "E3"])
        terms[name + "_abs"] = np.abs(error)
        terms[name + "_sq"] = error ** 2
        terms[name + "_err"] = error
        terms[name + "_correct"] = common & (categories(pred) == categories(truth))
    return pd.DataFrame(terms)


def summarize(frame, keys):
    out = frame.groupby(keys, as_index=False).sum(numeric_only=True)
    n = out["count"].replace(0, np.nan)
    for name in VARIANTS:
        out[name + "_mae"] = out.pop(name + "_abs") / n
        out[name + "_rmse"] = np.sqrt(out.pop(name + "_sq") / n)
        out[name + "_bias"] = out.pop(name + "_err") / n
        out[name + "_coverage"] = out.pop(name + "_available") / out.targets.replace(0, np.nan)
        out[name + "_accuracy"] = out.pop(name + "_correct") / n
        if name != "A":
            out[name + "_gain"] = 100 * (1 - out[name + "_mae"] / out.A_mae.replace(0, np.nan))
    return out


def spatial_errors(values, district, left, right):
    # Сравниваем контраст между соседними станциями по разные стороны границы.
    values = np.where(np.isfinite(values).all(axis=0)[None, :, :], values, np.nan)
    contrast = values[:, :, left] - values[:, :, right]
    # Локальное отклонение: медиана района минус медиана восьми районов в тот же час.
    enough = np.logical_and.reduce([np.isfinite(values[0][:, district == d]).sum(axis=1) >= 5 for d in CITY])
    medians = np.stack([np.nanmedian(values[:, enough][:, :, district == d], axis=2) for d in CITY], axis=2)
    centered = medians - np.median(medians, axis=2, keepdims=True)
    result = []
    for name, x in [("border", contrast), ("local", centered)]:
        row = dict(metric=name, count=int(np.isfinite(x[0]).sum()))
        for variant, pred in zip(VARIANTS, x[1:]):
            row[variant] = np.nansum(np.abs(pred - x[0]))
        result.append(row)
    return result


def compare(builder, models, split):
    ids = builder.values.columns.to_numpy()
    names = zones(builder.geo, ids)
    city = np.isin(names, CITY)
    district = names[city]
    loc = builder.geo.loc[ids[city]]
    dist = distances(loc, loc)
    left, right = np.where(np.triu((dist <= 2000) & (district[:, None] != district), k=1))
    rows, weeks, stations, slices, spatial = [], [], [], [], []
    for h in range(49):
        issues = origins(builder.values, h, split)
        x, y, _, valid = builder.rows(issues, h)
        mask = np.tile(city, len(issues))
        # Соседи уже вычислены по всей сети. Фильтруем только цели.
        x = x.loc[mask].reset_index(drop=True)
        truth = y[mask]
        names_long = np.tile(district, len(issues))
        preds, methods = [], []
        for variant in VARIANTS:
            pred, method, _ = route(x, names_long, models, variant)
            preds.append(pred)
            methods.append(method)
        terms = paired(truth, np.stack(preds), methods)
        local = valid.tz_convert(c.TZ_LOCAL)
        weeks.append(terms.groupby((valid.floor("D") - pd.to_timedelta(valid.day_of_week, unit="D")).strftime("%Y-%m-%d")
                                   .repeat(len(district))).sum())
        stations.append(terms.groupby(np.tile(ids[city], len(valid))).sum())
        season = np.where(local.month.isin([12, 1, 2]), "winter", "other").repeat(len(district))
        high = np.where(truth >= 35.5, "high", "lower")
        for group in [season, high]:
            slices.append(terms.groupby(group).sum())
        rows.append(terms.groupby(names_long).sum().rename_axis("district").reset_index().assign(h=h))
        values = np.stack([truth, *preds]).reshape(4, len(issues), len(district))
        for row in spatial_errors(values, district, left, right):
            spatial.append(dict(h=h, candidate_pairs=len(left), **row))
        if h % 12 == 0:
            print(split, "h =", h, flush=True)
    detail = pd.concat(rows, ignore_index=True)
    windows = []
    for label, a, b in [("0-48", 0, 48), ("1-48", 1, 48), ("0-6", 0, 6), ("7-48", 7, 48)]:
        windows.append(detail[detail.h.between(a, b)].assign(window=label))
    combined = pd.concat(windows, ignore_index=True).drop(columns="h")
    spatial = pd.DataFrame(spatial)
    for variant in VARIANTS:
        spatial[variant] /= spatial["count"].replace(0, np.nan)
    outputs = dict(by_district=summarize(combined, ["window", "district"]),
                   by_horizon=summarize(detail, ["h"]),
                   by_district_horizon=summarize(detail, ["district", "h"]),
                   comparison=summarize(combined, ["window"]), spatial=spatial)
    for key, frames in [("week", weeks), ("station", stations), ("slice", slices)]:
        outputs["by_" + key] = summarize(pd.concat(frames).rename_axis(key).reset_index(), [key])
    return outputs


def recent_check(models, builder):
    # Дополнительная проверка: только локальные файлы с реальным временем поступления.
    directory = c.PROCESSED_DIR / "map_routing"
    paths = sorted(directory.glob("ifs_*.parquet"))
    if not paths or not (directory / "airgradient_recent.parquet").exists():
        return None
    weather = pd.concat([load_runs(path=path) for path in paths], ignore_index=True)
    recent = read("map_routing/airgradient_recent").dropna(subset=["pm25", "available_at"])
    recent = recent.sort_values("available_at")
    ids = builder.values.columns
    geo = builder.geo
    names = zones(geo, ids)
    city = np.isin(names, CITY)
    actual = recent.drop_duplicates(["time_utc", "location_id"], keep="last")
    actual = actual.pivot(index="time_utc", columns="location_id", values="pm25").reindex(columns=ids)
    parts = []
    for issue in sorted(recent.available_at.dt.ceil("h").unique()):
        if issue <= builder.values.index.max():
            continue
        cutoff = issue + pd.Timedelta(minutes=10)
        available = recent[(recent.available_at <= cutoff) & (recent.time_utc < issue)]
        available = available.drop_duplicates(["time_utc", "location_id"], keep="last")
        past = available.pivot(index="time_utc", columns="location_id", values="pm25").reindex(columns=ids)
        _, current = issue_builder(issue, past, geo, weather)
        for target in actual.index[(actual.index >= issue) & (actual.index <= issue + 48*HOUR)]:
            h = int((target-issue)/HOUR)
            x = current.rows(pd.DatetimeIndex([issue]), h)[0]
            preds, methods = [], []
            for variant in VARIANTS:
                pred, method, _ = route(x, names, models, variant)
                preds.append(pred[city])
                methods.append(method[city])
            truth = actual.loc[target].to_numpy()[city]
            counts = paired(truth, np.stack(preds), methods).sum()
            if counts["count"]:
                parts.append(dict(issue=str(issue), h=h, **counts.to_dict()))
    if parts:
        return summarize(pd.DataFrame(parts), ["issue", "h"])


def example(models, builder):
    # Один выпуск в начале ноября: одинаковая выборка станций для факта и прогнозов.
    issue = pd.Timestamp("2026-11-01", tz=c.TZ_LOCAL).tz_convert("UTC")
    names = zones(builder.geo, builder.values.columns)
    rows = []
    for h in range(49):
        x, truth, _, valid = builder.rows(pd.DatetimeIndex([issue]), h)
        frame = pd.DataFrame(dict(observed=truth, district=names))
        for variant in VARIANTS:
            frame[variant] = route(x, names, models, variant)[0]
        frame = frame[frame.district.isin(CITY)].dropna()
        groups = frame.groupby("district")
        medians = groups.median().assign(n=groups.size(), h=h, time_utc=valid[0])
        rows.append(medians.reset_index())
    return pd.concat(rows, ignore_index=True)


def main():
    models = load_models()
    builder = make_builder()
    with experiment(EXPERIMENT, "Paired_A_B_C", baseline="hourly", **{
            k: v["run_id"] for k, v in models.items() if k != "A"}):
        val = compare(builder, models, "validation")
        test = compare(builder, models, "test")
        for key in val:
            df = pd.concat([val[key].assign(split="validation"), test[key].assign(split="retrospective")])
            df.to_csv(OUTPUT / f"{key}.csv", index=False)
            if key == "comparison":
                print(df.to_string(index=False))
                for row in df.itertuples():
                    mlflow.log_metrics({f"{row.split}_{row.window}_{v}_mae": getattr(row, v + "_mae")
                                        for v in VARIANTS})
        extra = recent_check(models, builder)
        if extra is not None:
            extra.to_csv(OUTPUT / "recent.csv", index=False)
        example(models, builder).to_csv(OUTPUT / "example.csv", index=False)
        mlflow.log_artifacts(str(OUTPUT), "comparison")


if __name__ == "__main__":
    main()
