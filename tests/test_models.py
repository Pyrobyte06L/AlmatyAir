import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from src.collectors.openaq import clean_long, drop_sparse, to_wide
from src.features.forecast import asof_runs, HOUR
from src.features.spatial import interpolate
from src.features.forecast import Builder, STATIC
from src.models.forecast import origins, VAL, TEST, categories
from src.models.inference import infer

TEST_STATIONS = pd.DataFrame(
    {"lat": 43.25, "lon": 76.90 + np.arange(6) * 0.01, "point_id": "center"},
    index=pd.Index(range(6), name="location_id"),
)


class Safety(unittest.TestCase):
    def test_training_only_coverage(self):
        raw = pd.DataFrame(dict(time_utc=[VAL-HOUR, VAL, VAL+HOUR], sensor_id=1,
                                coverage_pct=[25., 100., 100.], value=7., period="network"))
        mapping = pd.DataFrame(dict(sensor_id=[1], param=["pm25"], location_id=[2]))
        self.assertEqual(len(clean_long(raw, mapping)), 3)

    def test_gap_and_new_station(self):
        frame = pd.DataFrame(dict(location_id=2, period="network", param="pm25", value=[1., 5.],
                                  time_utc=[VAL-3*HOUR, VAL-HOUR]))
        locs = pd.DataFrame(dict(location_id=[2], name=["new"]))
        x = drop_sparse(to_wide(frame), locs)
        self.assertEqual(len(x), 3)
        self.assertTrue(x.pm25_missing.iloc[1])
        self.assertTrue(pd.isna(x.pm25.iloc[1]))

    def test_spatial_mask(self):
        values = np.array([[2., 9., 8.], [np.nan, 9., 8.]])
        out = interpolate(values, np.array([[0., 1000, 3000], [6000, 7000, 8000]]))
        self.assertEqual(out["idw"][0, 0], 2)
        self.assertTrue(np.isnan(out["idw"][:, 1]).all())
        self.assertEqual(out["reliable"][:, 0].tolist(), [1, 0])

    def test_revision_and_cutoff(self):
        t = pd.DatetimeIndex([VAL])
        runs = pd.DataFrame(dict(time_utc=VAL, point_id="center", init_at=VAL-6*HOUR,
                                 available_at=[VAL+pd.Timedelta(minutes=m) for m in (10, 11)],
                                 pm25_cams=[5, 80]))
        self.assertEqual(asof_runs(runs, t, t, cams=True)["center"].pm25_cams.iloc[0], 5)

    @patch("src.features.forecast.stations", return_value=TEST_STATIONS)
    def test_future_and_local_days(self, _stations):
        ix = pd.date_range(VAL-200*HOUR, periods=500, freq="h")
        ids = pd.Index(range(6), name="location_id")
        geo = pd.DataFrame(0., index=ids, columns=STATIC)
        data = pd.DataFrame(5., index=ix, columns=ids)
        before = Builder(data, geo)
        data.loc[VAL:] = 777
        after = Builder(data, geo)
        for h in (0, 24, 48):
            t = pd.DatetimeIndex([VAL])
            pd.testing.assert_frame_equal(before.rows(t, h)[0], after.rows(t, h)[0])
        self.assertTrue((after.rows(t, 3, True)[1] == 777).all())
        self.assertTrue((after.rows(t, 24)[2] == 5).all())
        self.assertTrue((origins(data, 48, "train") + 49*HOUR <= VAL).all())
        self.assertTrue((origins(data, 7, "validation", True) + 8*24*HOUR <= TEST).all())

    def test_categories(self):
        self.assertEqual(categories([9, 9.1, 35.4, 35.5, 55.5, 125.5, 225.5]).tolist(), [0, 1, 1, 2, 3, 4, 5])

    def test_no_weather_and_missing_history(self):
        class Model:
            def __init__(self, names, value):
                self.names, self.value = names, value

            def feature_name(self):
                return self.names

            def predict(self, x, **kwargs):
                return np.full(len(x), self.value)

        bundle = dict(selected="E4", model=Model(["weather_age"], 9), fallback=Model(["last"], 3))
        x = pd.DataFrame(dict(last=[3, 2, np.nan], age=[0, 0, np.nan], weather_age=[6, np.nan, 6]))
        y, methods, _ = infer(bundle, x)
        np.testing.assert_allclose(y, [9, 3, np.nan])
        self.assertEqual(list(methods), ["E4", "E3", "missing"])

    @patch("src.features.forecast.stations", return_value=TEST_STATIONS)
    def test_incomplete_local_day_has_no_target(self, _stations):
        ids = pd.Index(range(6), name="location_id")
        geo = pd.DataFrame(0., index=ids, columns=STATIC)
        ix = pd.date_range(VAL, periods=120, freq="h")
        data = pd.DataFrame(5., index=ix, columns=ids)
        data.iloc[70, 0] = np.nan
        _, y, _, valid = Builder(data, geo).rows(ix[:1], 3, True)
        self.assertEqual(valid[0], VAL + 67*HOUR)
        self.assertTrue(np.isnan(y[0]))
        self.assertTrue((y[1:] == 5).all())


if __name__ == "__main__":
    unittest.main()
