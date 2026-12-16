import mlflow
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.metrics import precision_score, recall_score

from src import config as c
from src.features.spatial import distances
from src.models.tracking import SEED, experiment, report, save
from src.processing.dataset import network, sensors, stations, cutoff


def daily_features(values):
    loc = stations().loc[values.columns]
    distance = distances(loc, loc)
    np.fill_diagonal(distance, np.inf)
    results = []
    for station, order in zip(values, distance.argsort(axis=1)):
        signal = values[station]
        peers = values.iloc[:, order[:5]].median(axis=1)
        day = signal.index.floor("D")
        pairs = signal.notna() & peers.notna()
        together = signal.where(pairs)
        other = peers.where(pairs)
        def mean(x):
            return x.groupby(day).mean()
        cov = mean(together * other) - mean(together) * mean(other)
        norm = together.groupby(day).std(ddof=0) * other.groupby(day).std(ddof=0)
        corr = cov.div(norm.where(norm > 0)).fillna(0).clip(-1, 1)
        repeat = signal.eq(signal.groupby(day).shift()).where(signal.notna())
        frame = pd.DataFrame(dict(deviation=mean((signal - peers).abs()), correlation=corr,
                                  variance=signal.groupby(day).var(), repeat=mean(repeat)))
        frame = frame[pairs.groupby(day).sum() >= 12]
        frame["location_id"] = station
        results.append(frame)
    return pd.concat(results).reset_index().set_index(["time_utc", "location_id"]).dropna()


def inject(values):
    rng = np.random.default_rng(SEED)
    altered = values.copy()
    labels = {}
    for day, part in values.groupby(values.index.floor("D")):
        eligible = part.columns[part.notna().sum() == 24]
        if len(eligible) < 3:
            continue
        for station, fault in zip(rng.choice(eligible, 3, replace=False), ["stuck", "spike", "shift"]):
            labels[day, station] = fault
            if fault == "stuck":
                altered.loc[part.index, station] = part[station].iloc[0]
            elif fault == "spike":
                altered.loc[part.index[12], station] += 300
            else:
                altered.loc[part.index, station] += 50
    return altered, labels


def train():
    values = network()
    valid = cutoff(c.VALIDATION_START)
    end = cutoff(c.TEST_START)
    features = daily_features(values[values.index < valid])
    model = IsolationForest(random_state=SEED, n_jobs=3).fit(features)
    with experiment("M4", "isolation-forest", features=list(features), **model.get_params()):
        rows = []
        for label, mask in [("validation", (values.index >= valid) & (values.index < end)),
                            ("test", values.index >= end)]:
            altered, labels = inject(values[mask])
            x = daily_features(altered)
            actual = np.array([labels.get(key, "normal") for key in x.index])
            flagged = model.predict(x) == -1
            metrics = dict(precision=precision_score(actual != "normal", flagged, zero_division=0),
                           recall=recall_score(actual != "normal", flagged, zero_division=0))
            for fault in ("stuck", "spike", "shift"):
                metrics[fault] = flagged[actual == fault].mean()
            mlflow.log_metrics({label + "_" + k: v for k, v in metrics.items()})
            rows.append(dict(split=label, **metrics))
        print(report("m4_injections", rows))
        history = sensors("calib").pivot(index="time_utc", columns="location_id", values="pm25")
        for station, dates in c.KNOWN_FAULTS.items():
            x = daily_features(history).xs(station, level="location_id")
            bad = (x.index >= cutoff(dates[0])) & (x.index <= cutoff(dates[1]))
            flags = model.predict(x) == -1
            print("KBTU flagged days (historical peers only):", flags[bad].sum(), "/", bad.sum())
            mlflow.log_metrics(dict(kbtu_days=int(bad.sum()), kbtu_flagged=int(flags[bad].sum()),
                                    kbtu_healthy_flagged=int(flags[~bad].sum())))
        save("faults", model)


if __name__ == "__main__":
    train()
