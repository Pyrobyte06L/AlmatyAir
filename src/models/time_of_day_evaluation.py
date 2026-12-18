"""Paired comparison against frozen E6, with no model selection on retrospective data."""
import matplotlib.pyplot as plt
import mlflow
import numpy as np
import pandas as pd

from src import config as c
from src.features.time_periods import PERIODS, period_at
from src.models.forecast import categories, make_builder, origins
from src.models.inference import infer, load
from src.models.tracking import experiment
from src.models.time_of_day import EXPERIMENT, OUTPUT
from src.models.time_of_day_inference import route, specialists


def totals(y, baseline, specialist, methods, groups):
    # Достаточные статистики: суммируем ошибки, а не средние по группам.
    observed = np.isfinite(y)
    first = np.isfinite(baseline) & observed
    second = np.isfinite(specialist) & observed
    paired = first & second
    data = dict(targets=observed, global_n=first, specialist_n=second, count=paired,
                fallback=paired & np.isin(methods, ["E3", "E0"]))
    for name, pred in [("global", baseline), ("specialist", specialist)]:
        error = np.where(paired, pred.astype(float) - y, 0)
        data[name + "_abs"] = np.abs(error)
        data[name + "_sq"] = error ** 2
        data[name + "_err"] = error
        data[name + "_correct"] = paired & (categories(pred) == categories(y))
    df = pd.DataFrame(data)
    return {k: df.groupby(v, sort=False).sum() for k, v in groups.items()}


def summarize(parts, key):
    total = pd.concat(parts).groupby(level=0).sum()
    n = total["count"].replace(0, np.nan)
    out = total[["targets", "count", "fallback"]].copy()
    for name in ["global", "specialist"]:
        out[name + "_mae"] = total[name + "_abs"] / n
        out[name + "_rmse"] = np.sqrt(total[name + "_sq"] / n)
        out[name + "_bias"] = total[name + "_err"] / n
        out[name + "_accuracy"] = total[name + "_correct"] / n
        out[name + "_coverage"] = total[name + "_n"] / total.targets.replace(0, np.nan)
    out["gain_pct"] = 100 * (1 - out.specialist_mae / out.global_mae.replace(0, np.nan))
    return out.rename_axis(key).reset_index()


def transitions(previous, current):
    # Сравнение h-1 и h только внутри одного выпуска и одной станции.
    old_issues, _, old = previous
    issues, hours, new = current
    indices = old_issues.get_indexer(issues)
    mask = (indices >= 0) & np.isin(hours, [7, 10, 17, 21])
    delta = new[:, mask] - old[:, indices[mask]]
    valid = np.isfinite(delta).all(axis=0)
    dy, dg, ds = delta[:, valid]
    return pd.DataFrame(dict(hour=np.broadcast_to(hours[mask, None], valid.shape)[valid],
                             count=1, observed=np.abs(dy), global_jump=np.abs(dg),
                             specialist_jump=np.abs(ds), global_error=np.abs(dg-dy),
                             specialist_error=np.abs(ds-dy))).groupby("hour").sum()


def compare(builder, baseline, models, split):
    n = len(builder.locations)
    collected, jumps = {}, []
    previous = None
    for h in range(49):
        issues = origins(builder.values, h, split)
        x, y, _, valid = builder.rows(issues, h)
        base, _, _ = infer(baseline, x)
        targets = valid.repeat(n)
        special, method, _ = route(x, targets, models)
        local = valid.tz_convert(c.TZ_LOCAL)
        hours = local.hour.to_numpy()
        period = period_at(valid).repeat(n)
        groups = dict(h=np.full(len(y), h), period=period, hour=hours.repeat(n),
                      station=np.tile(builder.values.columns, len(valid)),
                      season=np.where(local.month.isin([12, 1, 2]).repeat(n), "winter", "other"),
                      pollution=np.where(y >= 35.5, "high", "lower"))
        chunks = totals(y, base, special, method, groups)
        for key, part in chunks.items():
            collected.setdefault(key, []).append(part)
        current = (issues, hours, np.stack([y, base, special]).reshape(3, -1, n))
        if previous is not None:
            jumps.append(transitions(previous, current))
        previous = current
        if h % 12 == 0:
            print(split, "h =", h, flush=True)
    tables = {key: summarize(parts, key) for key, parts in collected.items()}
    windows = []
    for label, start, end in [("0–48", 0, 49), ("1–48", 1, 49), ("0–6", 0, 7), ("7–48", 7, 49)]:
        for part in collected["h"][start:end]:
            windows.append(part.set_axis([label]))
    tables["window"] = summarize(windows, "window")
    jump = pd.concat(jumps).groupby(level=0).sum()
    jump.iloc[:, 1:] = jump.iloc[:, 1:].div(jump["count"], axis=0)
    tables["boundary"] = jump.reset_index()
    for table in tables.values():
        table.insert(0, "split", split)
    return tables


def plots(tables):
    fig, ax = plt.subplots(figsize=(10, 4), layout="constrained")
    d = tables["h"].query("split == 'retrospective'")
    for name, label, color in [("global", "Global E6", "#384c71"), ("specialist", "Time of day", "#008372")]:
        ax.plot(d.h, d[name + "_mae"], label=label, color=color, linewidth=2)
    ax.set(xlabel="Hours ahead", ylabel="MAE (µg/m³)", xlim=(0, 48), title="Historical comparison")
    ax.grid(axis="y", alpha=.2)
    ax.legend()
    fig.savefig(OUTPUT / "forecast_errors.png", dpi=150)
    plt.close(fig)
    imp = pd.concat([pd.read_csv(OUTPUT / f"shap_{p}.csv") for p in PERIODS])
    matrix = imp.pivot(index="feature", columns="period", values="mean_abs_shap")[list(PERIODS)]
    top = matrix.loc[matrix.mean(axis=1).nlargest(12).index]
    fig, ax = plt.subplots(figsize=(7, 5), layout="constrained")
    ax.imshow(top, cmap="Blues", aspect="auto")
    ax.set_xticks(range(4), top.columns)
    ax.set_yticks(range(len(top)), top.index)
    for (i, j), value in np.ndenumerate(top.values):
        ax.text(j, i, f"{value:.2f}", ha="center", va="center",
                color="white" if value > top.values.max()*.55 else "#102240")
    ax.set_title("Mean absolute TreeSHAP contribution (µg/m³)")
    fig.savefig(OUTPUT / "shap_importance.png", dpi=150)
    plt.close(fig)


def main():
    baseline = load("hourly")
    models = specialists(baseline)
    builder = make_builder()
    runs = {p: v["run_id"] for p, v in models.items()}
    with experiment(EXPERIMENT, "Combined_Evaluation", baseline=baseline["selected"], **runs):
        valid = compare(builder, baseline, models, "validation")
        retro = compare(builder, baseline, models, "test")
        for table in retro.values():
            table["split"] = "retrospective"
        tables = {key: pd.concat([valid[key], retro[key]], ignore_index=True) for key in valid}
        names = dict(h="by_horizon", window="comparison", boundary="boundary_analysis")
        for key, table in tables.items():
            table.to_csv(OUTPUT / (names.get(key, "by_" + key) + ".csv"), index=False)
        valid["period"].to_csv(OUTPUT / "validation.csv", index=False)
        for row in tables["window"].itertuples():
            key = row.split + "_" + row.window.replace("–", "_")
            mlflow.log_metrics({key + "_mae": row.specialist_mae, key + "_gain_pct": row.gain_pct})
        plots(tables)
        mlflow.log_artifacts(str(OUTPUT), "comparison")
        print(tables["window"].to_string(index=False))
        print(tables["period"].to_string(index=False))


if __name__ == "__main__":
    main()
