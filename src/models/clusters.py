import joblib
import mlflow
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, silhouette_score
from sklearn.preprocessing import StandardScaler

from src import config as c
from src.collectors.osm import STATIC
from src.models.mapping import spatial_frame, estimate
from src.models.tracking import SEED, experiment, report, save
from src.processing.dataset import cutoff, network, read


def profiles(values, geo):
    local = values.index.tz_convert(c.TZ_LOCAL)
    hours = values.groupby(local.hour).mean().T.add_prefix("hour_")
    seasons = values.groupby((local.month % 12) // 3).mean().T.add_prefix("season_")
    winter = values[local.month.isin([12, 1, 2])]
    bad = (winter >= 35.5).where(winter.notna()).mean().rename("winter_high")
    return pd.concat([hours, seasons, bad, geo.loc[values.columns, STATIC[:3]]], axis=1)


def grid_profiles(values, geo):
    mapping = joblib.load(c.ARTIFACTS_DIR / "mapping.joblib")
    weather = read("weather_hourly").query("point_id == 'center'").set_index("time_utc")
    cells = geo[geo.index < 0]
    chunks = []
    for i in range(0, len(cells), 40):
        target = cells.iloc[i:i+40]
        x = spatial_frame(values, geo.loc[mapping["sources"]], target, weather)
        prediction = estimate(x, mapping["model"])
        prediction = np.where(x.reliable == 1, prediction, np.nan)
        frame = pd.DataFrame(prediction.reshape(len(values), -1), index=values.index, columns=target.index)
        chunks.append(profiles(frame, target))
    return pd.concat(chunks)


def train():
    values = network()
    values = values[values.index < cutoff(c.VALIDATION_START)]
    geo = read("geography").set_index("location_id")
    x = profiles(values, geo).dropna()
    scaler = StandardScaler().fit(x)
    scaled = scaler.transform(x)
    rows, models = [], {}
    for k in range(3, 7):
        with experiment("KMeans", f"k{k}", k=k, features=list(x)):
            model = KMeans(k, n_init=20, random_state=SEED).fit(scaled)
            models[k] = model
            stability = [adjusted_rand_score(model.labels_,
                         KMeans(k, n_init=20, random_state=s).fit_predict(scaled)) for s in range(5)]
            row = dict(k=k, inertia=model.inertia_, silhouette=silhouette_score(scaled, model.labels_),
                       stability=np.mean(stability))
            mlflow.log_metrics(row)
            rows.append(row)
    with experiment("KMeans", "profiles"):
        table = report("kmeans_validation", rows)
        print(table, flush=True)
        best = table.loc[table.silhouette.idxmax(), "k"]
        model = models[best]
        avg = x.groupby(model.labels_).mean()
        names = {}
        for i, row in avg.iterrows():
            peak = int(row.filter(like="hour_").idxmax().split("_")[-1])
            names[i] = f"Winter mean {row['season_0']:.0f} ug/m3, peak {peak:02d}:00"
        print(names, flush=True)
        grid = grid_profiles(values, geo).dropna()
        labels = pd.concat([pd.Series(model.labels_, index=x.index),
                            pd.Series(model.predict(scaler.transform(grid)), index=grid.index)])
        save("clusters", dict(scaler=scaler, model=model, names=names, labels=labels))
        report("kmeans_profiles", avg.assign(profile=pd.Series(names)).reset_index())
        mlflow.log_params(dict(k=int(best), stations=len(x), cells=len(grid)))


if __name__ == "__main__":
    train()
