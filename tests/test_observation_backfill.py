# Проверяем дозагрузку на временном архиве и подставных ответах OpenAQ.
# Запуск: python -m unittest discover -s tests -p test_observation_backfill.py

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from src.map_routing import observations as collection
from src.map_routing.release import HOUR


START = pd.Timestamp("2026-12-18T10:00Z")
END = START + 2 * HOUR
ISSUE = END + 12 * HOUR


def readings(*hours, value=20.):
    return pd.DataFrame({"time_utc": pd.DatetimeIndex(hours, tz="UTC"),
                         "value": value, "coverage_pct": 100.})


class ObservationBackfillTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.archive = folder / "history.parquet"
        self.catalog = folder / "stations.parquet"
        self.recent = folder / "recent.parquet"
        self.checkpoint = folder / "observations_checkpoint.parquet"
        pd.DataFrame(dict(time_utc=[START - HOUR] * 2, location_id=[1, 2],
                          pm25=[10., 11.], period="network")).to_parquet(self.archive)
        pd.DataFrame(dict(location_id=[1, 2], pm25_sensor_id=[101, 102])).to_parquet(self.catalog)
        self.enterContext(patch.multiple(collection, DIRECTORY=folder, RECENT=self.recent))
        self.enterContext(patch.object(collection.config, "OPENAQ_API_KEY", "test"))

    def backfill(self, issue=ISSUE):
        collection.backfill(self.archive, self.catalog, issue, 12)
        return pd.read_parquet(self.checkpoint).iloc[0]

    def test_empty_response_keeps_legacy_checkpoint_and_recovers_next_hour(self):
        pd.DataFrame({"next_hour": [START]}).to_parquet(self.checkpoint)
        full = readings(START, START + HOUR)
        with patch.object(collection, "fetch_hours", side_effect=[readings(), readings(), full, full]) as fetch:
            first = self.backfill()
            self.assertEqual((first.next_hour, first.retry_end, first.attempts), (START, END, 1))
            self.assertFalse(self.recent.exists())
            self.backfill()
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(self.backfill(ISSUE + HOUR).next_hour, END)
        self.assertEqual({call.args[2] for call in fetch.call_args_list}, {END})
        self.assertEqual(len(pd.read_parquet(self.recent)), 4)

    def test_partial_retry_skips_complete_station_and_preserves_first_download(self):
        full = readings(START, START + HOUR)
        partial = readings(START)
        with patch.object(collection, "fetch_hours", side_effect=[full, partial, readings(START + HOUR)]) as fetch:
            self.assertEqual(self.backfill().next_hour, START)
            before = pd.read_parquet(self.recent)
            self.assertEqual(len(before), 3)
            self.assertEqual(self.backfill(ISSUE + HOUR).next_hour, END)
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [101, 102, 102])
        after = pd.read_parquet(self.recent)
        self.assertEqual(len(after), 4)
        keys = ["time_utc", "location_id"]
        prior = before.set_index(keys).available_at.sort_index()
        pd.testing.assert_series_equal(after.set_index(keys).available_at.loc[prior.index], prior)

    def test_missing_hours_stop_retrying_after_three_attempts_and_new_window_runs(self):
        full = readings(START, START + HOUR)
        with patch.object(collection, "fetch_hours", side_effect=[full, readings(), readings(), readings(),
                                                                   readings(END), readings(END)]) as fetch:
            self.assertEqual(self.backfill().attempts, 1)
            self.assertEqual(self.backfill(ISSUE + HOUR).attempts, 2)
            self.assertEqual(self.backfill(ISSUE + 2 * HOUR).next_hour, END)
            next_window = self.backfill(ISSUE + 3 * HOUR)
            self.assertEqual((next_window.next_hour, next_window.attempts), (END, 1))
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [101, 102, 102, 102, 101, 102])
        self.assertEqual(fetch.call_args.args[2], END + 3 * HOUR)

    def test_hours_already_loaded_live_are_reused_as_they_age_out(self):
        pd.DataFrame(dict(time_utc=[START, START + HOUR] * 2, location_id=[1, 1, 2, 2],
                          pm25=20., available_at=ISSUE - HOUR)).to_parquet(self.recent)
        with patch.object(collection, "fetch_hours") as fetch:
            self.assertEqual(self.backfill().next_hour, END)
        fetch.assert_not_called()

    def test_outage_longer_than_week_keeps_backfill_windows_bounded(self):
        boundary = START + 168 * HOUR
        hours = pd.date_range(START, boundary, freq="h", inclusive="left")
        with patch.object(collection, "fetch_hours", return_value=readings(*hours)) as fetch:
            self.assertEqual(self.backfill(ISSUE + 200 * HOUR).next_hour, boundary)
        self.assertEqual({call.args[2] for call in fetch.call_args_list}, {boundary})

    def test_initial_empty_history_establishes_backfill_cursor(self):
        history = pd.read_parquet(self.archive).assign(pm25=float("nan"))
        history.to_parquet(self.archive)
        with patch.object(collection, "fetch_hours") as fetch:
            self.assertEqual(self.backfill().next_hour, END)
        fetch.assert_not_called()
