"""Optional B and C station inference, independent of the production service."""
import joblib
import numpy as np
import pandas as pd

from src.models.districts import CITY, FEATURES, LABELS, STORE, encode, zones
from src.models.inference import infer, load, make_builder, provenance


def load_models():
    baseline = load("hourly")
    if baseline["selected"] != "E6" or baseline["model"].feature_name() != FEATURES:
        raise ValueError("Expected the frozen E6 baseline")
    models = {"A": baseline}
    for name in ("B", *CITY):
        saved = joblib.load(STORE / f"{name}.joblib")
        expected = FEATURES + (["district"] if name == "B" else [])
        if (saved["name"] != name or saved["districts"] != LABELS or tuple(saved["codes"]) != CITY
                or saved["model"].feature_name() != expected):
            raise ValueError(f"Incompatible district model: {name}")
        models[name] = dict(selected=name, model=saved["model"], fallback=baseline["fallback"],
                            run_id=saved["run_id"])
    return models


def route(x, names, models, variant, explain=False):
    """Use frozen E6 outside Almaty and the shared E3/E0 fallback chain."""
    if variant not in ("A", "B", "C") or len(names) != len(x):
        raise ValueError("Expected A, B or C and one district per row")
    if variant == "A":
        return infer(models["A"], x, explain)
    names = np.asarray(names)
    keys = np.where(np.isin(names, CITY), "B" if variant == "B" else names, "A")
    pred = np.full(len(x), np.nan)
    method = np.full(len(x), "missing", dtype=object)
    why = [[] for _ in range(len(x))] if explain else None
    for key in np.unique(keys):
        ix = np.flatnonzero(keys == key)
        block = x.iloc[ix]
        if key == "B":
            block = block.assign(district=encode(names[ix]))
        pred[ix], method[ix], explanations = infer(models[key], block, explain)
        if explain:
            for j, row in zip(ix, explanations):
                why[j] = row
    return pred, method, why


def batch(issue, observations, geography, weather=None, *, variant, models=None):
    """Forecast all 49 station horizons from inputs available by the issue cutoff."""
    models = load_models() if models is None else models
    issue, builder = make_builder(issue, observations, geography, weather)
    ids = builder.values.columns
    names = zones(geography, ids)
    frames = []
    for h in range(49):
        x, _, _, valid = builder.rows(builder.values.index[-1:], h, metadata=True)
        pred, method, why = route(x, names, models, variant, explain=True)
        frames.append(pd.DataFrame(dict(location_id=ids, district=names, issue=issue, h=h,
                                        time_utc=valid[0], pm25=pred, method=method, reasons=why,
                                        **provenance(x, method, models["A"]))))
    return pd.concat(frames, ignore_index=True)
