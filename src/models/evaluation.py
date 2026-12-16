import matplotlib.pyplot as plt
import mlflow
import numpy as np
import pandas as pd
import shap

from src import config as c
from src.models.forecast import evaluate, make_builder, origins, cached
from src.models.inference import infer, load
from src.models.tracking import experiment, report, scores


def global_shap(bundle):
    model = bundle["model"]
    x = pd.concat([cached("validation", h).iloc[::250] for h in (0, 1, 6, 12, 24, 48)])
    x = x[model.feature_name()]
    values = shap.TreeExplainer(model).shap_values(x)
    importance = pd.Series(np.abs(values).mean(axis=0), index=x.columns).sort_values()
    importance.tail(20).plot.barh(figsize=(9, 7), title="Mean absolute SHAP contribution (ug/m3)")
    plt.tight_layout()
    path = c.FIGURES_DIR / "m2_shap.png"
    plt.savefig(path)
    plt.close()
    mlflow.log_artifact(str(path))
    report("m2_shap", importance.rename("importance").rename_axis("feature").reset_index())


def delay_check(bundle):
    rows = []
    for sensor_delay, weather_delay in [(0, 0), (1, 0), (2, 0), (0, 2)]:
        b = make_builder(sensor_delay, weather_delay)
        for h in (0, 1, 2, 6, 24, 48):
            t = origins(b.values, h, "validation")
            x, y, _, _ = b.rows(t, h)
            pred, _, _ = infer(bundle, x)
            rows.append(dict(sensor_delay=sensor_delay, weather_extra_delay=weather_delay,
                             h=h, **scores(y, pred)))
        del b
    report("m2_delays", rows)


def final():
    bundle = load("hourly")
    days = {h: load(f"day{h}") for h in range(3, 8)}
    with experiment("M2", "frozen-test", selected=bundle["selected"]):
        global_shap(bundle)
        delay_check(bundle)
        builder = make_builder()
        n = len(builder.locations)
        if builder.weather.available_at.max() < builder.values.index.max() - pd.Timedelta(hours=6):
            raise ValueError("Weather archive ends before the test window")
        by_station = []
        by_hour = []
        for daily in (False, True):
            rows = []
            name = "daily" if daily else "hourly"
            for h in (range(3, 8) if daily else range(49)):
                current = days[h] if daily else bundle
                models = {"E3": current["fallback"], current["selected"]: current["model"]}
                times = origins(builder.values, h, "test", daily)
                frame, y, naive, valid = builder.rows(times, h, daily)
                frame["target"], frame["yesterday"], frame["time_utc"] = y, naive, valid.repeat(n)
                results = evaluate(frame, h, models, current["climate"], n, daily, winter=True)
                if not daily and h in (0, 1, 2, 6, 12, 24, 48):
                    forecast, _, _ = infer(current, frame)
                    actual = y.reshape(-1, n)
                    forecast = forecast.reshape(-1, n)
                    for j, station in enumerate(builder.locations.index):
                        by_station.append(dict(h=h, location_id=station,
                                               **scores(actual[:, j], forecast[:, j])))
                    hour = valid.tz_convert(c.TZ_LOCAL).hour
                    for k in range(24):
                        by_hour.append(dict(h=h, hour=k, **scores(actual[hour == k], forecast[hour == k])))
                for r in results:
                    r["selected"] = r["model"] == current["selected"]
                    if r["selected"]:
                        mlflow.log_metrics({f"{name}_{h}_{k}": v for k, v in r.items()
                                            if k not in ("model", "selected", "h") and v is not None})
                rows.extend(results)
            table = report(name + "_test", rows)
            print(table[table.selected & table.h.isin([0, 1, 3, 4, 5, 6, 7, 12, 24, 48])].to_string(index=False))
            table.pivot(index="h", columns="model", values="mae").plot(
                title=f"{name.title()} test error", xlabel="Horizon", ylabel="MAE (ug/m3)")
            path = c.FIGURES_DIR / f"{name}_error.png"
            plt.tight_layout()
            plt.savefig(path)
            plt.close()
            mlflow.log_artifact(str(path))
        report("m2_test_stations", by_station)
        report("m2_test_hours", by_hour)


if __name__ == "__main__":
    final()
