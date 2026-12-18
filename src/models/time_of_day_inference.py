"""Optional station-level alternative to global E6; never changes the live selection."""
import joblib
import numpy as np
import pandas as pd

from src.features.forecast import Builder, HOUR
from src.features.time_periods import PERIODS, period_at
from src.models.inference import infer, load, provenance
from src.models.time_of_day import FEATURES, MODELS


def specialists(global_bundle):
    result = {}
    for period in PERIODS:
        saved = joblib.load(MODELS / f"{period}.joblib")
        if saved["period"] != period or saved["model"].feature_name() != FEATURES:
            raise ValueError(f"Unexpected specialist bundle: {period}")
        result[period] = dict(selected=period, model=saved["model"],
                              fallback=global_bundle["fallback"], run_id=saved["run_id"])
    return result


def route(x, targets, models, explain=False):
    # Выбор по целевому часу, включая переходы через полночь.
    periods = period_at(targets)
    if len(x) != len(periods):
        raise ValueError("Expected one target time per feature row")
    pred = np.full(len(x), np.nan)
    methods = np.empty(len(x), dtype=object)
    why = [[] for _ in range(len(x))]
    for period, bundle in models.items():
        positions = np.flatnonzero(periods == period)
        if not len(positions):
            continue
        pred[positions], methods[positions], text = infer(bundle, x.iloc[positions], explain)
        if explain:
            for i, reasons in zip(positions, text):
                why[i] = reasons
    return pred, methods, why


def batch(issue, observations, geography, weather=None):
    """Predict h=0..48 from the same wide station inputs as the original batch."""
    issue = pd.Timestamp(issue).tz_convert("UTC")
    if issue != issue.floor("h"):
        raise ValueError("Issue must be an hour boundary")
    start = issue - 168 * HOUR
    if not observations.empty:
        start = min(start, observations.index.min())
    times = pd.date_range(start, issue, freq="h")
    values = observations.loc[observations.index < issue].reindex(times)
    builder = Builder(values, geography, weather)
    models = specialists(load("hourly"))
    rows = []
    for h in range(49):
        x, _, _, valid = builder.rows(times[-1:], h, metadata=True)
        period = period_at(valid)[0]
        pred, method, why = route(x, valid.repeat(len(x)), models, explain=True)
        rows.append(pd.DataFrame(dict(location_id=values.columns, issue=issue, h=h,
                                      time_utc=valid[0], period=period, pm25=pred,
                                      method=method, reasons=why,
                                      **provenance(x, method, models[period]))))
    return pd.concat(rows, ignore_index=True)
