# Финальная модель прогноза M2 для сервиса.
# Берёт конфигурацию, выбранную на валидации (artifacts/hourly.joblib: E6 + резервная E3),
# и переобучает её на ВСЕХ данных (обучение + валидация + тест) с тем же числом деревьев.
# Метрики теста в отчёте остаются от исходной модели, эта модель нужна только живому прогнозу.
# Запуск: python -m src.models.forecast_final
# Вход: data/processed (наблюдения, погода, geography), artifacts/hourly.joblib
# Выход: artifacts/hourly_final.joblib

import gc

import lightgbm as lgb
import numpy as np
import pandas as pd

from src import config as c
from src.features.forecast import GRID
from src.models import forecast as f
from src.models.inference import load
from src.models.tracking import experiment, save

WORK = c.ARTIFACTS_DIR / "training" / "final"


def all_origins(values, h):
    # Все моменты выпуска, для которых цель уже известна (час h от выпуска есть в архиве)
    times = values.index
    mask = times + (h + 1) * f.HOUR <= values.index.max() + f.HOUR
    if h > 6:
        mask &= times.hour % 3 == 0  # как в исходном обучении: длинные горизонты на каждом третьем часе
    return times[mask]


def build_rows(builder):
    # Строим строки обучения один раз для всех горизонтов и кладём на диск по горизонтам
    WORK.mkdir(parents=True, exist_ok=True)
    for h in GRID:
        path = WORK / f"all_{h}.parquet"
        if path.exists():
            print(f"h={h}: rows already built", flush=True)  # строки уже построены прошлым запуском
            continue
        X, y, _, _ = builder.rows(all_origins(builder.values, h), h)
        X["target"] = y
        X = X.dropna(subset=["target", "last"])
        X.to_parquet(path, index=False)
        print(f"h={h}: {len(X)} rows", flush=True)


def fit_fixed(features, rounds):
    # Обучение без ранней остановки: число деревьев берём у модели, выбранной на валидации
    labels = []
    path = WORK / "training.bin"
    with path.open("wb") as stream:
        for h in GRID:
            frame = pd.read_parquet(WORK / f"all_{h}.parquet", columns=features + ["target"])
            labels.append(frame.pop("target").to_numpy(copy=True))
            frame.to_numpy(np.float32).tofile(stream)
    y = np.concatenate(labels)
    blocks = f.Blocks(path, (len(y), len(features)))
    data = lgb.Dataset(blocks, label=y, feature_name=features, params=f.PARAMS).construct()
    del blocks, labels
    gc.collect()
    return lgb.train(f.PARAMS, data, num_boost_round=rounds)


def main():
    bundle = load("hourly")
    builder = f.make_builder()
    print(f"Training data until {builder.values.index.max()}", flush=True)
    build_rows(builder)
    final = dict(bundle)
    for key, name in (("model", bundle["selected"]), ("fallback", "E3")):
        features = bundle[key].feature_name()
        rounds = bundle[key].current_iteration()
        print(f"Training final {name}: {len(features)} features, {rounds} trees", flush=True)
        with experiment("M2", f"final-{name}", features=features, rounds=rounds):
            final[key] = fit_fixed(features, rounds)
    final["climate"] = f.climatology(builder.values)
    final["trained_until"] = str(builder.values.index.max())
    save("hourly_final", final)
    print("Saved artifacts/hourly_final.joblib", flush=True)


if __name__ == "__main__":
    main()