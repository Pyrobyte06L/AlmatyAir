# Честная проверка финальной модели прогноза на неделе, которую не видела ни одна модель.
# Обе модели (hourly — обучена до 31.08, hourly_final — до 12.12 14:00 UTC) прогнозируют 13–19 декабря,
# сравниваем с фактом AirGradient по горизонтам и по времени суток. Базовая линия — «как сейчас» (E0).
# Перед запуском: python -m src.map_routing.observations --hours 168  (факты за последнюю неделю)
# Запуск: python -m src.models.forecast_backtest
# Выход: reports/figures/backtest_by_h.csv, reports/figures/backtest_by_period.csv

import numpy as np
import pandas as pd

from src import config as c
from src.features.time_periods import period_at
from src.map_routing.evaluation import replay_weather, target_observations
from src.map_routing.observations import default_archive
from src.map_routing.team_artifacts import GEOGRAPHY
from src.models.inference import infer, load, make_builder

FIRST_ISSUE = pd.Timestamp("2026-12-13T00:00Z")  # первый выпуск после конца обучения финальной модели
ISSUE_STEP = pd.Timedelta(hours=6)
HORIZONS = [1, 3, 6, 12, 24, 48]
HOUR = pd.Timedelta(hours=1)
HISTORY = 336 * HOUR  # две недели истории перед выпуском хватает для всех лагов


def score(group):
    # Ошибки по одним и тем же станциям и часам для всех моделей
    error = group.pred - group.fact
    return pd.Series(dict(n=len(group), mae=error.abs().mean(),
                          rmse=np.sqrt((error ** 2).mean()), bias=error.mean()))


def main():
    facts = target_observations(default_archive())
    wide = facts.pivot(index="time_utc", columns="location_id", values="pm25")
    geo = pd.read_parquet(GEOGRAPHY).set_index("location_id")
    wide = wide.reindex(columns=sorted(set(wide.columns) & set(geo.index)))
    last_fact = wide.index.max()
    bundles = {"E6 old (to 31.08)": load("hourly"), "E6 final (to 12.12)": load("hourly_final")}
    issues = pd.date_range(FIRST_ISSUE, last_fact - max(HORIZONS) * HOUR, freq=ISSUE_STEP)
    print(f"Facts until {last_fact}, {len(issues)} issues from {issues[0]} to {issues[-1]}", flush=True)

    rows = []
    for issue in issues:
        weather = replay_weather(issue)
        # Вход модели — только факты строго до момента выпуска
        past = wide[(wide.index < issue) & (wide.index >= issue - HISTORY)]
        _, builder = make_builder(issue, past, geo, weather)
        origin = builder.values.index[-1:]
        for h in HORIZONS:
            x, _, _, valid = builder.rows(origin, h, metadata=True)
            target = valid[0]
            fact = wide.loc[target].to_numpy() if target in wide.index else np.full(len(x), np.nan)
            frame = pd.DataFrame(dict(h=h, time_utc=target, fact=fact))
            frame["E0 (as now)"] = x["last"].to_numpy()  # последнее известное значение
            for name, bundle in bundles.items():
                pred, method, _ = infer(bundle, x)
                frame[name] = np.where(method == "E6", pred, np.nan)  # только сама E6, без резервной E3
            rows.append(frame)
        print(f"{issue}: done", flush=True)

    data = pd.concat(rows, ignore_index=True)
    models = ["E0 (as now)", *bundles]
    # Только строки, где есть факт и прогнозы всех моделей: сравнение парное
    data = data.dropna(subset=["fact", *models])
    data["period"] = period_at(data.time_utc)
    long = data.melt(id_vars=["h", "period", "fact"], value_vars=models, var_name="model", value_name="pred")

    by_h = long.groupby(["model", "h"]).apply(score).reset_index()
    by_period = long.groupby(["model", "period"]).apply(score).reset_index()
    by_h.to_csv(c.FIGURES_DIR / "backtest_by_h.csv", index=False)
    by_period.to_csv(c.FIGURES_DIR / "backtest_by_period.csv", index=False)
    pd.set_option("display.width", 200)
    print("\nError by horizon, µg/m³:")
    print(by_h.pivot(index="h", columns="model", values=["mae", "rmse", "bias"]).round(2).to_string())
    print("\nError by time of day, all horizons, µg/m³:")
    print(by_period.pivot(index="period", columns="model", values=["mae", "rmse", "bias"]).round(2).to_string())
    print(f"\nPaired rows: {len(data)}")


if __name__ == "__main__":
    main()