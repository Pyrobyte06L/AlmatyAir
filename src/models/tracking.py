import hashlib
import subprocess
from contextlib import contextmanager
from functools import lru_cache

import joblib
import mlflow
import numpy as np
import pandas as pd

from src import config as c

SEED = 42
STORE = c.ARTIFACTS_DIR / "mlflow"


@lru_cache
def snapshot():
    digest = hashlib.sha256()
    for path in sorted(c.PROCESSED_DIR.rglob("*.parquet")):
        digest.update(path.relative_to(c.PROCESSED_DIR).as_posix().encode())
        with path.open("rb") as source:
            digest.update(hashlib.file_digest(source, "sha256").digest())
    return digest.hexdigest()


@contextmanager
def experiment(group, name, **params):
    STORE.mkdir(exist_ok=True)
    mlflow.set_tracking_uri(f"sqlite:///{(STORE / 'tracking.db').as_posix()}")
    if mlflow.get_experiment_by_name(group) is None:
        mlflow.create_experiment(group, artifact_location=(STORE / "runs" / group).as_uri())
    mlflow.set_experiment(group)
    with mlflow.start_run(run_name=name) as run:
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=c.ROOT, text=True).strip()
        diff = subprocess.check_output(["git", "diff", "HEAD", "--", "src"], cwd=c.ROOT)
        mlflow.set_tags({"revision": revision, "data_sha256": snapshot(),
                         "source_diff_sha256": hashlib.sha256(diff).hexdigest()})
        mlflow.log_params(dict(seed=SEED, validation=c.VALIDATION_START, test=c.TEST_START,
                               calibration_test=c.CALIBRATION_TEST) | params)
        mlflow.log_artifact(str(c.ROOT / "requirements.txt"))
        yield run.info.run_id


def save(name, model):
    path = c.ARTIFACTS_DIR / f"{name}.joblib"
    tmp = path.with_suffix(".tmp")
    joblib.dump(model, tmp, compress=3)
    loaded = joblib.load(tmp)
    tmp.replace(path)
    mlflow.log_artifact(str(path), "models")
    return loaded


def scores(truth, prediction):
    truth, prediction = np.asarray(truth, float), np.asarray(prediction, float)
    valid = np.isfinite(truth)
    both = valid & np.isfinite(prediction)
    error = prediction[both] - truth[both]
    out = dict(coverage=both.sum() / max(1, valid.sum()), count=int(both.sum()))
    if len(error):
        out.update(mae=np.abs(error).mean(), rmse=np.sqrt(np.mean(error ** 2)), bias=error.mean())
    return out


def report(name, rows):
    table = pd.DataFrame(rows)
    path = c.FIGURES_DIR / f"{name}.csv"
    table.to_csv(path, index=False)
    mlflow.log_artifact(str(path))
    return table
