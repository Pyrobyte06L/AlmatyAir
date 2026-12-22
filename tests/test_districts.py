import unittest

import numpy as np
import pandas as pd

from src.features.forecast import GRID, HOUR
from src.models.district_evaluation import paired, spatial_errors, summarize
from src.models.district_inference import batch, load_models, route
from src.models.districts import CITY, FEATURES, LABELS, OUTPUT, STORE, encode, zones
from src.models.forecast import VAL, TEST, make_builder, origins, predict
from src.models.inference import infer


class DistrictLogic(unittest.TestCase):
    def test_exact_eight_and_unknown(self):
        names = list(LABELS) + [None, "Other"]
        geo = pd.DataFrame({"district": names})
        actual = zones(geo, range(11))
        self.assertEqual(actual.tolist(), [*CITY, "Outside", "Outside", "Outside"])
        np.testing.assert_equal(encode(actual), [*range(8), np.nan, np.nan, np.nan])

    def test_common_rows_and_weighted_scores(self):
        y = np.array([10., 14., 12., np.nan])
        p = np.array([[9., 8., 8., 8.], [9., 9., 9., 9.], [10., np.nan, 10., 10.]])
        terms = paired(y, p, np.full(p.shape, "model"))
        row = summarize(terms.assign(h=0), ["h"]).iloc[0]
        self.assertEqual(row["count"], 2)
        self.assertEqual(row.targets, 3)
        self.assertAlmostEqual(row.A_mae, 2.5)
        self.assertAlmostEqual(row.C_coverage, 2/3)

    def test_citywide_shift_cancels_in_contrasts(self):
        values = np.arange(40.).reshape(1, 40)
        names = np.repeat(CITY, 5)
        errors = spatial_errors(np.stack([values, values+5, values-2, values]), names, [1], [7])
        for row in errors:
            self.assertEqual(row["A"], 0)
            self.assertEqual(row["B"], 0)


@unittest.skipUnless(all((STORE / f"{name}.joblib").exists() for name in ("B", *CITY)),
                     "Requires locally trained district models")
class DistrictReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = load_models()
        cls.builder = make_builder()
        cls.issue = VAL + 60*HOUR
        cls.names = zones(cls.builder.geo, cls.builder.values.columns)
        cls.frame = cls.builder.rows(pd.DatetimeIndex([cls.issue]), 24)[0]

    def test_category_and_features(self):
        pooled = self.models["B"]["model"]
        self.assertEqual(pooled.feature_name(), FEATURES + ["district"])
        self.assertGreater(pooled.feature_importance()[-1], 0)
        self.assertTrue((pooled.trees_to_dataframe().decision_type == "==").any())
        for district in CITY:
            self.assertEqual(self.models[district]["model"].feature_name(), FEATURES)

    def test_observed_partitions_and_time_bounds(self):
        table = pd.read_csv(OUTPUT / "sampling.csv")
        counts = pd.read_csv(OUTPUT / "training.csv").set_index("model")
        grouped = table[table.split == "train"].groupby("district").rows.sum()
        self.assertEqual(grouped.sum(), counts.loc["B", "train"])
        for district in CITY:
            self.assertEqual(counts.loc[district, "train"], grouped[district])
        for h in GRID:
            train = origins(self.builder.values, h, "train")
            valid = origins(self.builder.values, h, "validation")
            self.assertLessEqual(train.max() + (h+1)*HOUR, VAL)
            self.assertGreaterEqual(valid.min() + h*HOUR, VAL)
            self.assertLessEqual(valid.max() + (h+1)*HOUR, TEST)

    def test_unchanged_outside_and_routing(self):
        a = infer(self.models["A"], self.frame)[0]
        outer = self.names == "Outside"
        self.assertTrue(outer.any())
        for variant in ("B", "C"):
            pred, _, _ = route(self.frame, self.names, self.models, variant)
            np.testing.assert_allclose(pred[outer], a[outer], equal_nan=True)
            for d in CITY:
                select = self.names == d
                x = self.frame.loc[select]
                if variant == "B":
                    x = x.assign(district=encode(self.names[select]))
                expected = predict(self.models["B" if variant == "B" else d]["model"], x)
                np.testing.assert_allclose(expected, pred[select], equal_nan=True)

    def test_no_weather_uses_shared_e3(self):
        x = self.frame.assign(weather_age=np.nan)
        a, method, _ = infer(self.models["A"], x)
        self.assertIn("E3", method)
        for variant in ("B", "C"):
            pred, flags, _ = route(x, self.names, self.models, variant)
            np.testing.assert_allclose(pred, a, equal_nan=True)
            np.testing.assert_array_equal(flags, method)

    def test_full_batch_and_cutoff(self):
        start = self.issue - 168*HOUR
        observations = self.builder.values.loc[start:self.issue+48*HOUR]
        weather = self.builder.weather
        before = weather[weather.available_at <= self.issue + pd.Timedelta(minutes=10)]
        for variant in ("B", "C"):
            args = dict(variant=variant, models=self.models)
            full = batch(self.issue, observations, self.builder.geo, weather, **args)
            truncated = batch(self.issue, observations.loc[:self.issue-HOUR], self.builder.geo, before, **args)
            pd.testing.assert_frame_equal(full, truncated)
            self.assertEqual(len(full), 49 * len(self.names))
            self.assertFalse(full.duplicated(["h", "location_id"]).any())
            self.assertEqual(set(full.h), set(range(49)))
            active = full[full.method.isin([*CITY, "B"])]
            self.assertEqual(set(active.district), set(CITY))
            self.assertTrue(active.reasons.map(len).eq(3).all())
