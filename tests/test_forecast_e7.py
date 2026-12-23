# Проверки доступности CAMS, отбора общих строк и парного сравнения E7.
# Искусственные данные, без запросов к сети и без обученных моделей.
# Запуск: python -m unittest discover -s tests -p test_forecast_e7.py

import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from src.collectors.cams_single import unpack
from src.features.forecast import asof_runs, load_runs
from src.models.forecast_e7 import HOUR, intervals, paired, record, with_availability

T = pd.Timestamp("2026-10-01T00Z")


class CamsTests(unittest.TestCase):
    def test_run_identity_and_units(self):
        times = pd.date_range(T, periods=96, freq="h")
        payload = dict(utc_offset_seconds=0, hourly_units={"pm2_5": "μg/m³"},
                       hourly=dict(time=times.strftime("%Y-%m-%dT%H:%M"), pm2_5=[11.]*96))
        frame = unpack(payload, T)
        self.assertTrue(frame.init_at.eq(T).all())
        for invalid in [dict(utc_offset_seconds=3600), dict(hourly_units={"pm2_5": "mg/m³"}),
                        dict(hourly=payload["hourly"] | {"pm2_5": [None]*96})]:
            with self.assertRaises(ValueError):
                unpack(payload | invalid, T)
        with self.assertRaises(ValueError):
            unpack(payload, T + HOUR)

    def test_stitched_and_legacy_inputs(self):
        old = pd.DataFrame(dict(time_utc=[T], available_at=[T], pm25_cams=[10.]))
        with self.assertRaises(ValueError):
            with_availability(old)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old.parquet"
            old.to_parquet(path)
            self.assertIsNone(load_runs("cams", path=path))

    def test_future_revision_and_delay(self):
        data = pd.DataFrame(dict(init_at=[T-12*HOUR, T], time_utc=T+48*HOUR, pm25_cams=[5., 80.]))
        issue = pd.DatetimeIndex([T, T+12*HOUR])
        valid = pd.DatetimeIndex([T+48*HOUR]*2)
        joined = asof_runs(with_availability(data), issue, valid, cams=True)["center"]
        self.assertEqual(joined.pm25_cams.tolist(), [5., 80.])
        later = asof_runs(with_availability(data, 14), issue, valid, cams=True)["center"]
        self.assertTrue(np.isnan(later.pm25_cams.iloc[0]))
        self.assertEqual(later.pm25_cams.iloc[1], 5.)

    def test_duplicate_and_negative_lead(self):
        row = pd.DataFrame(dict(init_at=[T], time_utc=[T], pm25_cams=[1.]))
        with self.assertRaises(ValueError):
            with_availability(pd.concat([row, row]))
        with self.assertRaises(ValueError):
            with_availability(row.assign(time_utc=T-HOUR))

    def test_shared_mask(self):
        x = pd.DataFrame(dict(age=[5, 6, 0, 1, 2], weather_age=[6, 6, np.nan, 6, 6],
                              pm25_cams=[1, 2, 3, np.nan, 4]))
        self.assertEqual(paired(x, np.array([1, 1, 1, 1, np.nan])).tolist(),
                         [True, False, False, False, False])

    def test_daily_pairs_and_city_average(self):
        frame = pd.DataFrame(dict(issue=[T,T,T+24*HOUR], y=[1., 3., 2.], E6=3., E7=2.,
                                  control=3., CAMS=4., E0=5.))
        rows, days = [], []
        record(frame, "example", 6, 2, rows, days)
        row = next(r for r in rows if r["model"] == "E7")
        self.assertEqual(row["city_mae"], 0)
        self.assertAlmostEqual(row["mae"], 2/3)
        delta = intervals(pd.concat(days))
        self.assertAlmostEqual(delta[delta.reference == "E6"].delta_mae.item(), -1/3)
