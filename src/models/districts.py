"""Offline M2 experiments: B (pooled, categorical district) and C (eight specialists)."""
import gc
import hashlib
import tempfile
from pathlib import Path

import joblib
import lightgbm as lgb
import mlflow
import numpy as np
import pandas as pd

from src import config as c
from src.features.forecast import GRID, HOUR
from src.models.forecast import Blocks, PARAMS, VAL, TEST, columns, make_builder, origins, predict
from src.models.inference import load
from src.models.tracking import experiment, scores

LABELS = {
    "Алатау ауданы": "Alatau", "Алмалы ауданы": "Almaly",
    "Әуезов ауданы": "Auezov", "Бостандық ауданы": "Bostandyk",
    "Медеу ауданы": "Medeu", "Наурызбай ауданы": "Nauryzbay",
    "Түрксіб Ауданы": "Turksib", "Жетісу ауданы": "Zhetysu",
}
CITY = tuple(LABELS.values())
FEATURES = columns(6)
EXPERIMENT = "M2_District_Specialization"
STORE = c.ARTIFACTS_DIR / "districts"
OUTPUT = c.FIGURES_DIR / "districts"


def zones(geography, ids):
    # Вне города и при отсутствии метки сохраняем исходную E6.
    return geography.district.reindex(ids).map(LABELS).fillna("Outside").to_numpy()


def encode(names):
    codes = pd.Index(CITY).get_indexer(names).astype("float32")
    codes[codes < 0] = np.nan
    return codes


def prepare(builder, folder):
    # В исходном кэше нет идентификаторов. Привязываем их до удаления пропусков.
    ids = builder.values.columns.to_numpy()
    local = zones(builder.geo, ids)
    summary = []
    for split in ["train", "validation"]:
        for h in GRID:
            times = origins(builder.values, h, split)
            x, y, _, valid = builder.rows(times, h)
            if split == "train":
                assert valid.max() + HOUR <= VAL
            else:
                assert valid.min() >= VAL and valid.max() + HOUR <= TEST
            x = x[FEATURES].copy()
            x["district"] = np.tile(encode(local), len(times))
            x["location_id"] = np.tile(ids, len(times))
            x["target"] = y
            # Повторяем правило исходной E6 для ранней остановки.
            x = x.dropna(subset=["target", "last"] if split == "train" else ["target"])
            for k, group in x.groupby("district", dropna=False):
                summary.append(dict(split=split, h=h, district="Outside" if pd.isna(k) else CITY[int(k)],
                                    rows=len(group), stations=group.location_id.nunique()))
            x.to_parquet(folder / f"{split}_{h}.parquet", index=False)
            print(split, h, len(x), flush=True)
    table = pd.DataFrame(summary)
    for split in ["train", "validation"]:
        check = table[table.split == split].groupby("district").h.nunique()
        if not check.reindex(CITY).eq(len(GRID)).all():
            raise ValueError("Missing district or horizon")
    table.to_csv(OUTPUT / "sampling.csv", index=False)


def part(folder, split, h, name, features):
    filters = None if name == "B" else [("district", "=", float(CITY.index(name)))]
    return pd.read_parquet(folder / f"{split}_{h}.parquet", columns=features + ["target"], filters=filters)


def fit(folder, name):
    pooled = name == "B"
    features = FEATURES + (["district"] if pooled else [])
    categories = ["district"] if pooled else []
    labels = []
    path = folder / f"{name}.bin"
    with path.open("wb") as out:
        for h in GRID:
            frame = part(folder, "train", h, name, features)
            labels.append(frame.pop("target").to_numpy(copy=True))
            frame.to_numpy(np.float32).tofile(out)
    y = np.concatenate(labels)
    count = len(y)
    blocks = Blocks(path, (count, len(features)))
    training = lgb.Dataset(blocks, label=y, feature_name=features, categorical_feature=categories,
                           params=PARAMS).construct()
    del blocks, labels, y, frame
    gc.collect()
    val = pd.concat([part(folder, "validation", h, name, features) for h in GRID], ignore_index=True)
    target = val.pop("target")
    check = lgb.Dataset(val, label=target, reference=training, categorical_feature=categories)
    model = lgb.train(PARAMS, training, num_boost_round=120, valid_sets=[check],
                      callbacks=[lgb.early_stopping(12, verbose=False)])
    if pooled and not any("==" in str(t["tree_structure"]) for t in model.dump_model()["tree_info"]):
        raise ValueError("No categorical splits found in pooled model")
    prediction = predict(model, val)
    metrics = scores(target, prediction)
    mlflow.log_metrics(dict(train_rows=count, trees=model.current_iteration(), **metrics))
    for h in GRID:
        mask = val.h.eq(h)
        mlflow.log_metrics({f"h{h}_{k}": v for k, v in scores(target[mask], prediction[mask]).items()})
    sample = val[val["last"].notna()].groupby("h").sample(n=100, random_state=PARAMS["seed"])
    contributions = model.predict(sample, pred_contrib=True, num_threads=3)
    np.testing.assert_allclose(contributions.sum(axis=1), model.predict(sample, num_threads=3), atol=1e-6)
    shap = pd.DataFrame(dict(model=name, feature=features, mean_abs_shap=np.abs(contributions[:, :-1]).mean(axis=0)))
    shap = shap.sort_values("mean_abs_shap", ascending=False)
    shap_path = OUTPUT / f"shap_{name}.csv"
    shap.to_csv(shap_path, index=False)
    mlflow.log_artifact(str(shap_path))
    model_path = STORE / f"{name}.joblib"
    tmp = model_path.with_suffix(".tmp")
    run_id = mlflow.active_run().info.run_id
    joblib.dump(dict(name=name, model=model, districts=LABELS, codes=CITY, run_id=run_id), tmp, compress=3)
    np.testing.assert_allclose(predict(joblib.load(tmp)["model"], val), prediction, equal_nan=True)
    tmp.replace(model_path)
    mlflow.log_artifact(str(model_path), "models")
    return dict(model=name, train=count, trees=model.current_iteration(), run_id=run_id, **metrics)


def main():
    if load("hourly")["model"].feature_name() != FEATURES:
        raise ValueError("Frozen E6 schema mismatch")
    STORE.mkdir(exist_ok=True)
    OUTPUT.mkdir(exist_ok=True)
    source = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(dir=STORE) as temp:
        folder = Path(temp)
        builder = make_builder()
        prepare(builder, folder)
        del builder
        gc.collect()
        results = []
        for name in ("B", *CITY):
            print("Training", name, flush=True)
            with experiment(EXPERIMENT, "B_Global_District" if name == "B" else "C_" + name,
                            horizons=GRID, districts=CITY, features=FEATURES + (["district"] if name == "B" else []),
                            max_rounds=120, early_stopping=12, source_sha256=source, **PARAMS):
                results.append(fit(folder, name))
                mlflow.log_artifact(str(OUTPUT / "sampling.csv"))
            print(results[-1], flush=True)
            pd.DataFrame(results).to_csv(OUTPUT / "training.csv", index=False)
            gc.collect()


if __name__ == "__main__":
    main()
