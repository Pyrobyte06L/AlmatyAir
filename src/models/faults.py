# M4: поиск сломанных датчиков AirGradient (Isolation Forest).
# Для каждой станции и суток считаем, насколько она расходится с 5 ближайшими соседями.
# Признаки относительные (делим на уровень соседей), чтобы зимой высокий уровень загрязнения
# сам по себе не выглядел аномалией. Порог аномальности подбираем на валидации.
# Проверка: искусственные поломки (зависание, выброс, сдвиг) на валидации, тесте и свежей неделе,
# плюс настоящая поломка KBTU (KNOWN_FAULTS).
# Запуск: python -m src.models.faults   (для свежей недели сначала: python -m src.map_routing.observations --hours 168)
# Выход: artifacts/faults.joblib (модель, порог, признаки), reports/figures/m4_injections.csv

import mlflow
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.metrics import f1_score, precision_recall_curve, precision_score, recall_score

from src import config as c
from src.features.spatial import distances
from src.map_routing.observations import RECENT
from src.models.tracking import SEED, experiment, report, save
from src.processing.dataset import cutoff, network, sensors, stations

FRESH_START = "2026-12-13"  # неделя после конца архива: её не видел ни один этап
MIN_RECALL = 0.8            # порог должен находить хотя бы 80% поломок на валидации


def daily_features(values):
    loc = stations().loc[values.columns]
    distance = distances(loc, loc)
    np.fill_diagonal(distance, np.inf)
    results = []
    for station, order in zip(values, distance.argsort(axis=1)):
        signal = values[station]
        # Сама станция стоит в конце сортировки (расстояние inf), поэтому её не берём
        peers = values.iloc[:, order[:min(5, len(order) - 1)]].median(axis=1)
        day = signal.index.floor("D")
        pairs = signal.notna() & peers.notna()
        together = signal.where(pairs)
        other = peers.where(pairs)

        def mean(x):
            return x.groupby(day).mean()

        level = mean(other) + 5  # уровень соседей; +5 защищает от деления на почти ноль в чистые дни
        gap = together - other
        cov = mean(together * other) - mean(together) * mean(other)
        norm = together.groupby(day).std(ddof=0) * other.groupby(day).std(ddof=0)
        corr = cov.div(norm.where(norm > 0)).fillna(0).clip(-1, 1)
        repeat = signal.eq(signal.groupby(day).shift()).where(signal.notna())
        spread = np.log((together.groupby(day).std(ddof=0) + 1) / (other.groupby(day).std(ddof=0) + 1))
        frame = pd.DataFrame(dict(
            bias=mean(gap) / level,                       # систематически выше или ниже соседей
            deviation=mean(gap.abs()) / level,            # средний разрыв с соседями
            peak=gap.abs().groupby(day).max() / level,    # самый большой разовый разрыв (выбросы)
            correlation=corr,                             # ходит ли вместе с соседями
            spread=spread,                                # своя изменчивость против соседской (лог-отношение)
            repeat=mean(repeat),                          # доля часов с тем же значением, что час назад
        ))
        frame = frame[pairs.groupby(day).sum() >= 12]
        frame["location_id"] = station
        results.append(frame)
    return pd.concat(results).reset_index().set_index(["time_utc", "location_id"]).dropna()


def inject(values):
    # Искусственные поломки: каждые сутки у трёх случайных станций с полными 24 часами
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


def scores(model, x):
    # Чем больше, тем подозрительнее (у IsolationForest score_samples наоборот)
    return -model.score_samples(x)


def pick_threshold(score, faulty):
    # Порог с максимальным F1 среди тех, что находят хотя бы MIN_RECALL поломок
    precision, recall, thresholds = precision_recall_curve(faulty, score)
    f1 = 2 * precision * recall / (precision + recall + 1e-12)
    allowed = np.where(recall[:-1] >= MIN_RECALL, f1[:-1], -1)
    return thresholds[np.argmax(allowed)]


def fresh_values():
    # Свежая неделя из последней загрузки AirGradient
    if not RECENT.exists():
        return None
    recent = pd.read_parquet(RECENT, columns=["time_utc", "location_id", "pm25"]).dropna()
    recent = recent[recent.time_utc >= cutoff(FRESH_START)]
    recent = recent.drop_duplicates(["time_utc", "location_id"], keep="last")
    if recent.empty:
        return None
    return recent.pivot(index="time_utc", columns="location_id", values="pm25").asfreq("h").astype("float32")


def evaluate(model, threshold, values):
    altered, labels = inject(values)
    x = daily_features(altered)
    actual = np.array([labels.get(key, "normal") for key in x.index])
    faulty = actual != "normal"
    flagged = scores(model, x) >= threshold
    metrics = dict(station_days=len(x), faults=int(faulty.sum()),
                   precision=precision_score(faulty, flagged, zero_division=0),
                   recall=recall_score(faulty, flagged, zero_division=0),
                   f1=f1_score(faulty, flagged, zero_division=0))
    for fault in ("stuck", "spike", "shift"):
        metrics[fault] = flagged[actual == fault].mean()
    return metrics


def train():
    values = network()
    valid, end = cutoff(c.VALIDATION_START), cutoff(c.TEST_START)
    validation = values[(values.index >= valid) & (values.index < end)]
    features = daily_features(values[values.index < valid])
    model = IsolationForest(random_state=SEED, n_jobs=3).fit(features)
    with experiment("M4", "isolation-forest-relative", features=list(features), **model.get_params()):
        # Порог подбираем только на валидации
        altered, labels = inject(validation)
        x = daily_features(altered)
        faulty = np.array([labels.get(key, "normal") != "normal" for key in x.index])
        threshold = pick_threshold(scores(model, x), faulty)
        print(f"Threshold chosen on validation: {threshold:.4f}", flush=True)
        mlflow.log_param("threshold", float(threshold))

        splits = [("validation", validation), ("test", values[values.index >= end])]
        fresh = fresh_values()
        if fresh is not None:
            splits.append(("fresh week", fresh))
        rows = []
        for label, part in splits:
            metrics = evaluate(model, threshold, part)
            mlflow.log_metrics({label.replace(" ", "_") + "_" + k: v for k, v in metrics.items()})
            rows.append(dict(split=label, **metrics))
        print(report("m4_injections", rows).round(3).to_string(index=False))

        # Настоящая поломка: KBTU в апреле–сентябре 2025 (соседи — другие станции калибровки)
        history = sensors("calib").pivot(index="time_utc", columns="location_id", values="pm25")
        for station, dates in c.KNOWN_FAULTS.items():
            x = daily_features(history).xs(station, level="location_id")
            bad = (x.index >= cutoff(dates[0])) & (x.index <= cutoff(dates[1]))
            flags = scores(model, x) >= threshold
            print(f"KBTU fault days flagged: {flags[bad].sum()} / {bad.sum()}; "
                  f"healthy days flagged: {flags[~bad].sum()} / {(~bad).sum()}")
            mlflow.log_metrics(dict(kbtu_days=int(bad.sum()), kbtu_flagged=int(flags[bad].sum()),
                                    kbtu_healthy_flagged=int(flags[~bad].sum())))
        save("faults", dict(model=model, threshold=float(threshold), features=list(features)))


if __name__ == "__main__":
    train()