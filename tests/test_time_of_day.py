import unittest

import numpy as np
import pandas as pd

from src import config as c
from src.features.forecast import GRID, HOUR, Builder, load_runs
from src.features.time_periods import PERIODS, period_at
from src.models.forecast import VAL, WORK, cached, predict
from src.models.inference import infer, load
from src.models.time_of_day import FEATURES, MODELS, audit
from src.models.time_of_day_inference import batch, route, specialists
from src.processing.dataset import network, read


class TimePeriods(unittest.TestCase):
    def test_every_minute_and_midnight(self):
        local = pd.date_range("2026-09-01", periods=1440, freq="min", tz=c.TZ_LOCAL)
        labels = period_at(local.tz_convert("UTC"))
        expected = np.repeat(["night", "morning", "day", "evening", "night"],
                             np.array([7, 3, 7, 4, 3]) * 60)
        np.testing.assert_array_equal(labels, expected)

    def test_utc_almaty_boundary(self):
        ix = pd.date_range("2026-09-01 01:00", periods=2, freq="h", tz="UTC")
        self.assertEqual(period_at(ix).tolist(), ["night", "morning"])

    def test_invalid_timestamps(self):
        with self.assertRaises(ValueError):
            period_at([pd.Timestamp("2026-09-01")])
        with self.assertRaises(ValueError):
            period_at(pd.DatetimeIndex([pd.NaT], tz="UTC"))


@unittest.skipUnless((MODELS / "night.joblib").exists() and WORK.exists(), "Requires local fitted bundles and cache")
class SpecialistReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.global_bundle = load("hourly")
        cls.models = specialists(cls.global_bundle)
        cls.values = network()
        cls.geo = read("geography").set_index("location_id")
        cls.issue = VAL + 51 * HOUR
        cls.weather = load_runs()
        cls.history = cls.values.loc[cls.issue - 168 * HOUR:cls.issue - HOUR]
        cls.result = batch(cls.issue, cls.history, cls.geo, cls.weather)

    def test_cache_partition(self):
        counts, _ = audit()
        self.assertEqual(len(counts), len(GRID)*4*2)
        self.assertTrue((counts.usable > 0).all())
        for h in GRID:
            raw = cached("train", h, ["target"])
            actual = counts[(counts.split == "train") & (counts.h == h)]
            self.assertEqual(actual.usable.sum(), len(raw))

    def test_schema_and_serialization(self):
        self.assertEqual(FEATURES, self.global_bundle["model"].feature_name())
        reloaded = specialists(self.global_bundle)
        frame = cached("validation", 0)
        for period in PERIODS:
            sample = frame[period_at(frame.time_utc) == period].head(15)
            np.testing.assert_allclose(predict(self.models[period]["model"], sample),
                                       predict(reloaded[period]["model"], sample))

    def test_full_horizon_and_target_routing(self):
        out = self.result
        self.assertEqual(len(out), 49 * len(self.history.columns))
        self.assertFalse(out.duplicated(["location_id", "h"]).any())
        self.assertEqual(sorted(out.h.unique()), list(range(49)))
        self.assertTrue((out.time_utc == self.issue + pd.to_timedelta(out.h, unit="h")).all())
        np.testing.assert_array_equal(out.period, period_at(out.time_utc))
        self.assertEqual(set(out.period), set(PERIODS))
        active = out[out.method.isin(PERIODS)]
        self.assertTrue(active.method.eq(active.period).all())
        self.assertTrue(active.reasons.map(len).eq(3).all())
        self.assertEqual(set(active.method), set(PERIODS))

    def test_history_across_periods(self):
        # В 07:00 локального времени последний лаг относится к ночи.
        t = VAL + 50 * HOUR
        builder = Builder(self.history, self.geo)
        x, _, _, valid = builder.rows(pd.DatetimeIndex([t]), 0)
        self.assertEqual(period_at(valid)[0], "morning")
        np.testing.assert_allclose(x.lag1, self.history.loc[t-HOUR].values)

    def test_future_data_isolation(self):
        # Сравнение воспроизведения со всей историей и с физически обрезанным архивом.
        times = self.values.loc[self.history.index[0]:self.issue + 50*HOUR]
        truncated = self.weather[self.weather.available_at <= self.issue + pd.Timedelta(minutes=10)]
        other = batch(self.issue, times, self.geo, truncated)
        pd.testing.assert_frame_equal(self.result, other)

    def test_mixed_rows_match_individual_models(self):
        frame = cached("validation", 48).iloc[::197]
        pred, methods, _ = route(frame, frame.time_utc, self.models)
        for p in PERIODS:
            mask = period_at(frame.time_utc) == p
            y, actual, _ = infer(self.models[p], frame.loc[mask])
            np.testing.assert_allclose(pred[mask], y)
            np.testing.assert_array_equal(methods[mask], actual)

    def test_weather_fallback(self):
        frame = cached("validation", 6).iloc[::251].copy()
        frame["weather_age"] = np.nan
        pred, methods, _ = route(frame, frame.time_utc, self.models)
        reference, expected, _ = infer(self.global_bundle, frame)
        np.testing.assert_allclose(pred, reference)
        np.testing.assert_array_equal(methods, expected)
        self.assertIn("E3", methods)
