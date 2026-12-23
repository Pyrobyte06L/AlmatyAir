# M4: поиск сломанных датчиков AirGradient (Isolation Forest).
# Для каждой станции и суток считаем, насколько она расходится с 5 ближайшими соседями.
# Признаки относительные (делим на уровень соседей), чтобы зимой высокий уровень загрязнения
# сам по себе не выглядел аномалией. Порог оцениваем на временных блоках обучения.
# Проверка: искусственные поломки (зависание, выброс, сдвиг) на валидации, тесте и свежей неделе,
# плюс настоящая поломка KBTU (KNOWN_FAULTS).
# Запуск: python -m src.models.faults   (для свежей недели сначала: python -m src.map_routing.observations --hours 168)
# Выход: artifacts/faults.joblib (модель, порог, признаки), reports/figures/m4_injections.csv

from pathlib import Path
from tempfile import NamedTemporaryFile

import joblib
import mlflow
import sklearn
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.metrics import f1_score, precision_recall_curve, precision_score, recall_score

from src import config as c
from src.features.spatial import distances
from src.map_routing.observations import RECENT
from src.models.tracking import SEED, experiment, report
from src.processing.dataset import cutoff, network, sensors, stations

FRESH_START = "2026-12-13"  # неделя после конца архива: её не видел ни один этап
MIN_RECALL = 0.8            # порог должен находить хотя бы 80% поломок на валидации


BASE = ["bias", "deviation", "peak", "correlation", "spread", "repeat"]
SIGNALS = ["impulse", "persistent", "local_spike", "local_shift", "flat"]
CANDIDATES = {
    "seasonal": BASE,
    "robust": ["severity", "contrast", "flat", "local_shift", "local_spike"],
    "combined": ["severity", "contrast", "flat", "correlation", "spread"],
    "extended": BASE + SIGNALS,
    "signals": SIGNALS,
    "hybrid": SIGNALS + ["correlation", "spread", "repeat"],
}
SCHEMA = 2
ARTIFACT = c.ARTIFACTS_DIR / "faults.joblib"


def daily_features(values):
    values = values.sort_index().asfreq("h")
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
        # Скачок относительно соседей должен исчезнуть на следующем часу.
        # Не соединяем края суток или измерения через пропущенный час.
        prev = gap.groupby(day).shift()
        following = gap.groupby(day).shift(-1)
        jump = np.minimum(gap - prev, gap - following).clip(lower=0)
        impulse = jump.groupby(day).max().fillna(0)
        # Нижний квантиль абсолютной величины устойчивого однонаправленного сдвига.
        lo = gap.groupby(day).quantile(.2)
        hi = gap.groupby(day).quantile(.8)
        persistent = np.maximum(lo, -hi).clip(lower=0)
        # Корень смягчает влияние общего фона без сильного подавления зимних сбоев.
        scale = np.sqrt(level)
        frame["impulse"] = impulse
        frame["persistent"] = persistent
        frame["local_spike"] = impulse / scale
        frame["local_shift"] = persistent / scale
        frame["flat"] = frame["repeat"].pow(3)
        # Сопоставляем часовой выброс с устойчивым сдвигом на масштабе sqrt(24).
        # Для контраста используем типичный разброс разности с соседями за сутки.
        median = gap.groupby(day).transform("median")
        mad = (gap - median).abs().groupby(day).median()
        magnitude = np.maximum(impulse / np.sqrt(24), persistent)
        frame["severity"] = np.maximum(magnitude.fillna(0), 100 * frame["flat"].fillna(0))
        frame["contrast"] = np.maximum((magnitude / (5 + mad)).fillna(0), 10 * frame["flat"].fillna(0))
        frame = frame[pairs.groupby(day).sum() >= 12]
        frame["location_id"] = station
        results.append(frame)
    return pd.concat(results).reset_index().set_index(["time_utc", "location_id"]).dropna()


def inject(values, seed=SEED, varied=False):
    # Искусственные поломки: каждые сутки у трёх случайных станций с полными 24 часами
    rng = np.random.default_rng(seed)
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
                hour = rng.integers(24) if varied else 12
                altered.loc[part.index[hour], station] += 300
            else:
                altered.loc[part.index, station] += 50
    return altered, labels


def scores(model, x):
    # Чем больше, тем подозрительнее (у IsolationForest score_samples наоборот)
    return -model.score_samples(x[list(model.feature_names_in_)])


def pick_threshold(score, faulty):
    # Порог с максимальным F1 среди тех, что находят хотя бы MIN_RECALL поломок
    if not np.any(faulty) or np.all(faulty):
        raise ValueError("Threshold selection needs both normal and faulty station days.")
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


def samples(values, seed=SEED, varied=False):
    altered, labels = inject(values, seed, varied)
    x = daily_features(altered)
    return x, np.array([labels.get(key, "normal") for key in x.index])


def metrics(score, actual, threshold):
    faulty = actual != "normal"
    flagged = score >= threshold
    row = dict(station_days=len(actual), faults=int(faulty.sum()),
               tp=int((flagged & faulty).sum()), fp=int((flagged & ~faulty).sum()),
               precision=precision_score(faulty, flagged, zero_division=0),
               recall=recall_score(faulty, flagged, zero_division=0),
               f1=f1_score(faulty, flagged, zero_division=0))
    for fault in ("stuck", "spike", "shift"):
        mask = actual == fault
        row[fault] = flagged[mask].mean() if mask.any() else np.nan
        row[fault + "_hits"] = int(flagged[mask].sum())
        row[fault + "_total"] = int(mask.sum())
    return row


def evaluate(model, threshold, values):
    x, actual = samples(values)
    return metrics(scores(model, x), actual, threshold)


def fit(x, features):
    return IsolationForest(random_state=SEED, n_jobs=3).fit(x[features])


def calibrate(train, validation):
    # Порог на вневыборочных оценках. Каждая дата со всеми станциями целиком
    # принадлежит одному блоку. Тест и свежие замеры в подборе не участвуют.
    clean = daily_features(train)
    altered, labels = samples(train)
    xval, yval = samples(validation)
    blocks = np.array_split(clean.index.get_level_values(0).unique().sort_values(), 4)
    bundles, rows = {}, []
    for name, features in CANDIDATES.items():
        full = fit(clean, features)
        if name == "seasonal":
            base = scores(full, xval)
            old_threshold = pick_threshold(base, yval != "normal")
            bundles["baseline"] = (full, old_threshold)
            rows.append(dict(candidate="baseline", split="validation", threshold=old_threshold,
                             **metrics(base, yval, old_threshold)))
        oof = np.full(len(altered), np.nan)
        for dates in blocks:
            keep = ~clean.index.get_level_values(0).isin(dates)
            test = altered.index.get_level_values(0).isin(dates)
            oof[test] = scores(fit(clean[keep], features), altered[test])
        if not np.isfinite(oof).all():
            raise ValueError("Incomplete out-of-fold scores.")
        threshold = pick_threshold(oof, labels != "normal")
        bundles[name] = (full, threshold)
        rows.append(dict(candidate=name, split="train_oof", threshold=threshold,
                         **metrics(oof, labels, threshold)))
        rows.append(dict(candidate=name, split="validation", threshold=threshold,
                         **metrics(scores(full, xval), yval, threshold)))
        print(name, rows[-2]["f1"], rows[-1]["f1"], flush=True)
    # Оба периода имеют одинаковый вес. Не выбираем модель только по чистому сентябрю.
    frame = pd.DataFrame(rows)
    eligible = frame[frame.candidate != "baseline"].groupby("candidate")
    quality = eligible.f1.mean()[eligible.recall.min() >= MIN_RECALL]
    best = quality.idxmax() if not quality.empty else "baseline"
    return bundles, best, rows


def load_faults(path=ARTIFACT):
    # Загружаем только доверенные локальные артефакты команды.
    bundle = joblib.load(path)
    if not isinstance(bundle, dict) or bundle.get("schema_version") != SCHEMA:
        raise ValueError("Incompatible M4 artifact. Run python -m src.models.faults to retrain.")
    validate_model(bundle)
    if "reference" not in bundle or bundle["reference"].get("candidate") != "baseline":
        raise ValueError("Missing M4 reference detector.")
    validate_model(bundle["reference"])
    return bundle


def validate_model(bundle):
    model = bundle.get("model")
    features = bundle.get("features")
    threshold = bundle.get("threshold")
    candidate = bundle.get("candidate")
    expected = BASE if candidate == "baseline" else CANDIDATES.get(candidate)
    if (not isinstance(model, IsolationForest) or not hasattr(model, "estimators_")
            or features != list(getattr(model, "feature_names_in_", []))
            or features != expected
            or not isinstance(threshold, (float, int)) or not 0 < threshold <= 1):
        raise ValueError("Invalid M4 model, feature order or threshold.")


def detect(values, path=ARTIFACT):
    bundle = load_faults(path)
    x = daily_features(values)
    score = scores(bundle["model"], x) if len(x) else np.array([], dtype=float)
    reference = bundle["reference"]
    other = scores(reference["model"], x) if len(x) else np.array([], dtype=float)
    return pd.DataFrame(dict(score=score, flagged=score >= bundle["threshold"],
                             reference_score=other, reference_flagged=other >= reference["threshold"]),
                        index=x.index)


def publish(bundle, probe, path=ARTIFACT):
    # Сначала сверяем оценки после сериализации, затем атомарно заменяем файл.
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
    try:
        joblib.dump(bundle, tmp, compress=3)
        restored = load_faults(tmp)
        for original, copy in [(bundle, restored), (bundle["reference"], restored["reference"])]:
            np.testing.assert_array_equal(scores(original["model"], probe), scores(copy["model"], probe))
            if copy["threshold"] != original["threshold"]:
                raise ValueError("M4 threshold changed after serialization.")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def train():
    values = network()
    valid, end = cutoff(c.VALIDATION_START), cutoff(c.TEST_START)
    validation = values[(values.index >= valid) & (values.index < end)]
    bundles, best, selection = calibrate(values[values.index < valid], validation)
    model, threshold = bundles[best]
    bundle = dict(schema_version=SCHEMA, model=model, threshold=float(threshold),
                  features=list(model.feature_names_in_), candidate=best,
                  sklearn_version=sklearn.__version__, train_end_exclusive=valid.isoformat(),
                  score="-score_samples", min_recall=MIN_RECALL)
    reference, limit = bundles["baseline"]
    bundle["reference"] = dict(candidate="baseline", model=reference, features=BASE, threshold=float(limit))
    print(f"Selected {best}, threshold {threshold:.8f}", flush=True)
    splits = {"validation": validation, "test": values[values.index >= end]}
    fresh = fresh_values()
    if fresh is not None:
        splits["fresh"] = fresh

    # После выбора сохраняем парное сравнение. Дополнительные прогоны меняют
    # станции и час выброса, но не участвуют в выборе порога или признаков.
    comparison, stress, real = [], [], []
    chosen = {name: bundles[name] for name in ("baseline", best)}
    for split, part in splits.items():
        for seed in ([SEED] if split == "validation" else [SEED, 101, 202, 303]):
            x, actual = samples(part, seed=seed, varied=seed != SEED)
            if x.empty or not (actual != "normal").any():
                continue
            for name, (candidate, limit) in chosen.items():
                row = metrics(scores(candidate, x), actual, limit)
                target = comparison if seed == SEED else stress
                target.append(dict(split=split, candidate=name, seed=seed, **row))

    history = sensors("calib").pivot(index="time_utc", columns="location_id", values="pm25")
    probe = daily_features(history)
    for station, dates in c.KNOWN_FAULTS.items():
        x = probe.xs(station, level="location_id")
        bad = (x.index >= cutoff(dates[0])) & (x.index <= cutoff(dates[1]))
        for name, (candidate, limit) in chosen.items():
            flags = scores(candidate, x) >= limit
            real.append(dict(station=station, candidate=name, fault_days=int(bad.sum()),
                             detected=int(flags[bad].sum()), other_days=int((~bad).sum()),
                             other_flagged=int(flags[~bad].sum())))

    with experiment("M4-seasonal", best, features=bundle["features"], threshold=float(threshold),
                    schema_version=SCHEMA, **model.get_params()):
        mlflow.log_artifact(__file__, "source")
        mlflow.log_param("reference_threshold", bundle["reference"]["threshold"])
        report("m4_selection", selection)
        report("m4_comparison", comparison)
        report("m4_stress", stress)
        report("m4_known_faults", real)
        results = []
        for item in comparison:
            if item["candidate"] == best:
                result = {k: v for k, v in item.items() if k not in ("candidate", "seed")}
                results.append(result)
                mlflow.log_metrics({f"{item['split']}_{k}": v for k, v in result.items() if k != "split"})
        print(report("m4_injections", results).round(3).to_string(index=False))
        print(pd.DataFrame(real).to_string(index=False))
        publish(bundle, probe)
        mlflow.log_artifact(str(ARTIFACT), "models")


if __name__ == "__main__":
    train()
