# Проверяем срезы повторов и журнал фактических прогнозов на временных файлах.
# Вход — искусственные наблюдения и выпуски, выход — проверки метрик и архива.
# Запуск: python -m unittest discover -s tests -p test_station_backtest.py

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from src.map_routing.forecast import ISSUE_DELAY, InsufficientObservations, observation_slice
from src.map_routing.release import HOUR, save_release
from src.models import forecast_backtest as bt

T = bt.FIRST_ISSUE + 24 * HOUR


class StationBacktestTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.archive = self.root / "releases"
        self.path = self.root / "release.parquet"

    def test_revisions_and_staleness(self):
        history = pd.DataFrame(dict(location_id=[1, 2, 3, 4], pm25=[10., 20., 30., 40.],
                                    time_utc=[T - HOUR, T - HOUR, T - 6 * HOUR, T - 7 * HOUR]))
        cutoff = T + ISSUE_DELAY
        recent = pd.DataFrame(dict(location_id=[1, 1, 1, 2], pm25=[999., 15., 12., 999.],
                                   time_utc=[T - HOUR] * 3 + [T],
                                   available_at=[cutoff + HOUR, cutoff, T, T]))
        before, _ = observation_slice(history, recent.iloc[1:], T, cutoff, [1, 2, 3, 4])
        after, _ = observation_slice(history, recent, T, cutoff, [1, 2, 3, 4])
        pd.testing.assert_frame_equal(before, after)
        np.testing.assert_allclose(after.ffill().iloc[-1], [15, 20, 30, np.nan])
        with self.assertRaises(InsufficientObservations):
            observation_slice(history, recent, T + HOUR, cutoff + HOUR, [1, 2, 3, 4])

    def release(self, value, minute, mode="live"):
        grid = pd.DataFrame(dict(location_id=[-1], lat=43., lon=77., time_utc=T,
                                 support=4, reliable=1, pm25=value))
        stations = pd.DataFrame(dict(location_id=[1, 2], time_utc=T, issue=T, h=0,
                                     pm25=[value, np.nan], method=["E3", "missing"], weather_run_id=None))
        meta = dict(forecast_mode=mode, published_at=(T + pd.Timedelta(minutes=minute)).isoformat(),
                    input_cutoff=T.isoformat(), model_file="hourly.joblib", model_sha256="abc")
        save_release(grid, T, "forecast", self.path, metadata=meta, archive=self.archive, stations=stations)

    def test_first_live_release_matches_grid_and_survives_republication(self):
        self.release(90, 1, "replay")
        self.release(10, 2)
        first = pd.read_parquet(self.path).iloc[0]
        self.release(15, 3)
        with patch.object(bt, "load", side_effect=AssertionError):
            frame, = bt.published(self.archive, T)
        self.assertEqual(frame.run_id.unique().tolist(), [first.run_id])
        self.assertEqual(frame.grid_id.unique().tolist(), [first.grid_id])
        np.testing.assert_allclose(frame.pred, [10, np.nan])
        self.assertEqual(frame.method.tolist(), ["E3", "missing"])
        self.assertEqual(pd.read_parquet(self.path).pm25.item(), 15)

    def test_pending_mismatch_and_legacy_maps_are_not_scored(self):
        self.release(10, 2)
        path, = (self.archive / "stations").glob("*.parquet")
        def check(last, expected):
            inventory = bt.publication_inventory(self.archive, last)
            self.assertEqual(inventory.status.item(), expected)
            self.assertEqual(list(bt.published(self.archive, last, inventory)), [])

        check(T - HOUR, "awaiting_observations")
        frame = pd.read_parquet(path)
        frame.loc[1, "grid_id"] = "other"
        frame.to_parquet(path)
        check(T, "mismatch")
        path.unlink()
        check(T, "map_only")

    def test_published_scores_only_matching_station_and_hour(self):
        self.release(10, 2)
        facts = pd.DataFrame(dict(time_utc=[T, T, T + HOUR], location_id=[1, 2, 1],
                                  pm25=[13., 40., 100.]))
        bt.report(bt.published(self.archive, T), facts, [T], self.root, "published")
        row = pd.read_csv(self.root / "by_h.csv").iloc[0]
        self.assertEqual((row.n, row.mae, row.bias, row.coverage), (1, 3, -3, .5))

    def test_failed_switch_does_not_count_as_publication(self):
        with patch.object(Path, "replace", side_effect=OSError):
            with self.assertRaises(OSError):
                self.release(30, 2)
        self.assertEqual(list(bt.published(self.archive, T)), [])
        self.assertFalse(self.path.exists())

    def test_coverage_counts_missing_and_fallbacks_separately_from_errors(self):
        data = pd.DataFrame(dict(issue=T, model="hourly", h=6, method=["E6", "E3", "E0", "missing"],
                                 pred=[11., 17., 40., np.nan], fact=[10., 20., np.nan, 10.]))
        row = bt.score(data, "h").iloc[0]
        self.assertEqual((row.slots, row.forecasts, row.facts, row.n), (4, 3, 3, 2))
        self.assertEqual((row.coverage, row.mae, row.bias), (.75, 2, -1))
        self.assertAlmostEqual(row.rmse, np.sqrt(5))
        for method in data.method:
            self.assertEqual(row[f"share_{method}"], .25)

    def test_empty_archive_and_no_matched_targets(self):
        facts = pd.DataFrame(dict(time_utc=[T], location_id=[3], pm25=[7.]))
        self.release(10, 2)
        bt.report(bt.published(self.archive, T), facts, [T], self.root, "replay")
        self.assertTrue(pd.read_csv(self.root / "paired_by_h.csv").empty)
        bt.report([], facts, [T], self.root, "replay")
        self.assertFalse((self.root / "by_h.csv").exists())
        self.assertFalse(pd.read_csv(self.root / "issues.csv").available.item())
