import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import joblib
import numpy as np
import pandas as pd
from fastapi import HTTPException

from src.collectors.osm import STATIC
from src.features.forecast import WEATHER
from src.map_routing import api, team_artifacts, update
from src.map_routing.forecast import ISSUE_DELAY, observations
from src.map_routing import observations as collection
from src.map_routing.release import HOUR, save_release
from src.models.inference import hourly_grid

T = pd.Timestamp("2026-12-18T04:00Z")


class TestModel:
    def feature_name(self):
        return ["last", "h"]

    def predict(self, features, num_threads):
        return features["last"] + features["h"]


class ForecastReleaseTests(unittest.TestCase):
    def test_sleep_across_hour_uses_current_utc_after_resume(self):
        wake = T + HOUR + pd.Timedelta(minutes=2)
        resumed = wake + pd.Timedelta(minutes=3)
        with patch.object(update, "utc_now", side_effect=[T, resumed]), \
                patch.object(update.time, "sleep") as sleep:
            update.wait_until(wake)
        sleep.assert_called_once_with(30)

    def test_replay_excludes_target_values_and_late_sensor_revisions(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "history.parquet"
            recent = Path(folder) / "recent.parquet"
            history = pd.DataFrame({
                "location_id": [1, 2, 3] * 3,
                "time_utc": [T - HOUR] * 3 + [T] * 3 + [T + HOUR] * 3,
                "pm25": [20.] * 3 + [500.] * 3 + [900.] * 3,
                "period": "network",
            })
            history.to_parquet(archive)
            pd.DataFrame({
                "location_id": [1, 2], "time_utc": [T - HOUR, T - HOUR], "pm25": [30., 700.],
                "available_at": [T + pd.Timedelta(minutes=5), T + pd.Timedelta(minutes=11)],
            }).to_parquet(recent)
            values, latest = observations(archive, T, T + ISSUE_DELAY, [1, 2, 3], recent_path=recent)
            self.assertEqual(latest, T - HOUR)
            self.assertEqual(values.loc[T - HOUR].tolist(), [30., 20., 20.])
            self.assertTrue((values.index < T).all())

    def test_weather_uses_latest_complete_run_known_at_the_cutoff(self):
        issue = pd.Timestamp("2026-12-18T06:00Z")
        deadline = issue + pd.Timedelta(minutes=10)
        points = list(update.config.WEATHER_POINTS)
        times = pd.date_range(issue, periods=49, freq="h")
        full = pd.MultiIndex.from_product([points, times], names=["point_id", "time_utc"]).to_frame(index=False)
        full = full.assign(**{name: 1. for name in WEATHER[:-1]})
        files = [Path("new.parquet"), Path("incomplete.parquet"), Path("eligible.parquet")]
        runs = {
            files[0]: full.assign(available_at=deadline + pd.Timedelta(minutes=1)),
            files[1]: full.iloc[:-1].assign(available_at=issue - HOUR),
            files[2]: full.assign(available_at=issue - 6 * HOUR),
        }
        with patch.object(update, "capture_weather", side_effect=files) as capture, patch.object(
            update, "load_runs", side_effect=lambda path: runs[path]
        ), patch.object(update, "utc_now", return_value=deadline + HOUR):
            self.assertEqual(update.latest_weather(issue), files[2])
            self.assertEqual([call.args[0] for call in capture.call_args_list],
                             [issue, issue - 6 * HOUR, issue - 12 * HOUR])

    def test_update_reuses_weather_and_archive_for_fixed_live_issue(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            weather = path / "ifs.parquet"
            with patch.object(update, "DIRECTORY", path), patch.object(
                update, "utc_now", return_value=T + pd.Timedelta(minutes=1)
            ), patch.object(update, "latest_weather", return_value=weather), patch.object(
                update, "collect_recent", side_effect=RuntimeError("Temporary provider failure")
            ) as collect, patch.object(update, "publish") as publish:
                update.update()
            self.assertEqual(collect.call_args.args[2], T)
            self.assertEqual(publish.call_args.kwargs,
                             dict(live_issue=T, weather_path=weather, archive=path / "releases"))

    def test_update_publishes_before_backfill(self):
        with tempfile.TemporaryDirectory() as folder:
            steps = []
            weather = Path(folder) / "ifs.parquet"
            with patch.object(update, "DIRECTORY", Path(folder)), patch.object(
                update, "utc_now", return_value=T
            ), patch.object(update, "latest_weather", return_value=weather), patch.object(
                update, "collect_recent", side_effect=lambda *a, **kw: steps.append("live")
            ), patch.object(update, "publish", side_effect=lambda *a, **kw: steps.append("publish")), patch.object(
                update, "backfill", side_effect=lambda *a: steps.append("backfill")
            ):
                update.update()
            self.assertEqual(steps, ["live", "publish", "backfill"])

    def test_backfill_resumes_failed_window_and_preserves_download_time(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            archive, catalog, recent = [path / name for name in ("history.parquet", "stations.parquet", "recent.parquet")]
            issue = pd.Timestamp.now(tz="UTC").floor("h")
            last_archive_hour = issue - 24 * HOUR
            pd.DataFrame(dict(time_utc=[last_archive_hour], location_id=[1], pm25=[10.], period=["network"])).to_parquet(archive)
            pd.DataFrame(dict(location_id=[1], pm25_sensor_id=[101])).to_parquet(catalog)
            pd.DataFrame(dict(time_utc=[issue - 2 * HOUR], location_id=[1], pm25=[20.], available_at=[issue])).to_parquet(recent)
            gap_hours = pd.date_range(last_archive_hour + HOUR, issue - 13 * HOUR, freq="h")
            downloaded = pd.DataFrame(dict(time_utc=gap_hours, value=30., coverage_pct=100.))
            with patch.object(collection, "DIRECTORY", path), patch.object(collection, "RECENT", recent), patch.object(
                collection.config, "OPENAQ_API_KEY", "test"
            ), patch.object(collection, "fetch_hours", side_effect=[RuntimeError("Temporary failure"), downloaded]) as fetch:
                with self.assertRaisesRegex(RuntimeError, "Temporary failure"):
                    collection.backfill(archive, catalog, issue, 12)
                self.assertFalse((path / "observations_checkpoint.parquet").exists())
                collection.backfill(archive, catalog, issue, 12)
                collection.backfill(archive, catalog, issue + HOUR, 12)

            self.assertEqual(fetch.call_count, 2)
            fetch.assert_called_with(101, last_archive_hour, issue - 12 * HOUR)
            saved = pd.read_parquet(recent)
            recovered = saved[saved.time_utc.isin(gap_hours)]
            self.assertEqual(set(recovered.time_utc), set(gap_hours))
            self.assertTrue(recovered.available_at.ge(issue).all())
            self.assertIn(issue - 2 * HOUR, set(saved.time_utc))

    def test_archive_matches_the_active_release_and_survives_the_next_one(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "release.parquet"
            archive = path.parent / "archive"
            frame = pd.DataFrame(dict(location_id=[-1], lat=[43.25], lon=[76.93], time_utc=[T],
                                      support=[4], reliable=[1], pm25=[10]))
            save_release(frame, T, "forecast", path, archive=archive)
            first, = archive.glob("*.parquet")
            self.assertEqual(first.read_bytes(), path.read_bytes())
            save_release(frame.assign(pm25=19), T, "forecast", path, archive=archive)
            self.assertEqual(len(list(archive.glob("*.parquet"))), 2)
            self.assertEqual(pd.read_parquet(first).pm25.item(), 10)
            self.assertEqual(pd.read_parquet(path).pm25.item(), 19)

    def test_recover_team_station_features_in_training_order(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            cache = path / "training" / "hourly"
            cache.mkdir(parents=True)
            joblib.dump({"columns": [2, 1]}, cache / "hourly_baselines.joblib")
            catalog = pd.DataFrame(dict(location_id=[1, 2], lat=[43.21, 43.22], lon=[76.91, 76.92]))
            catalog.to_parquet(path / "locations.parquet", index=False)
            values = {name: [20., 10., 20., 10.] for name in STATIC}
            rows = pd.DataFrame(values).assign(time_utc=[T, T, T + HOUR, T + HOUR])
            validation = cache / "validation_0.parquet"
            rows.to_parquet(validation, index=False)
            cells = pd.DataFrame(dict(location_id=[-1], lat=[43.22], lon=[76.94]))
            with patch.object(team_artifacts.config, "PROCESSED_DIR", path), patch.object(
                team_artifacts, "demo_cells", return_value=cells
            ):
                geo = team_artifacts.recover_geography(path, dict(model=None, sources=[1, 2]))
                self.assertEqual(geo.location_id.tolist(), [2, 1, -1])
                self.assertEqual(geo.loc[0, "lat"], 43.22)
                np.testing.assert_allclose(geo.loc[0, STATIC].astype(float), 20.)
                rows.loc[2, STATIC[0]] = 30.
                rows.to_parquet(validation, index=False)
                with self.assertRaisesRegex(ValueError, "static features differ"):
                    team_artifacts.recover_geography(path, dict(model=None, sources=[1, 2]))

    def test_hourly_model_uses_closed_observations_without_daily_artifacts(self):
        geo = pd.DataFrame(
            {"lat": [43.25, 43.251, 43.252, 43.253], "lon": [76.93] * 4},
            index=[1, 2, 3, -1],
        ).assign(**{name: 0 for name in STATIC})
        obs = pd.DataFrame(10., columns=[1, 2, 3], index=pd.date_range(T - 168 * HOUR, T, freq="h"))
        obs.loc[T] = 9999
        model = TestModel()
        hourly = dict(selected="E3", model=model, fallback=model)
        mapping = dict(model=None, sources=[1, 2, 3])
        with patch("src.features.forecast.stations", return_value=geo.loc[[1, 2, 3]].assign(point_id="center")), patch(
            "src.models.inference.load", side_effect=AssertionError("Hourly publication needs no other bundles")
        ):
            stations, grid = hourly_grid(T, obs, geo, hourly=hourly, mapping=mapping)
        self.assertEqual(set(stations.method), {"E3"})
        self.assertEqual(len(stations), 49 * 3)
        self.assertEqual(grid.time_utc.max(), T + 48 * HOUR)
        self.assertTrue(grid.reliable.eq(1).all())
        np.testing.assert_allclose(grid.pm25, np.arange(49) + 10)

    def test_new_publication_invalidates_same_hour_map_and_rejects_stale_run(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "release.parquet"
            frame = pd.DataFrame(dict(location_id=[-1], lat=[43.25], lon=[76.93], time_utc=[T],
                                      support=[4], reliable=[1], pm25=[10]))
            with patch.object(api, "RELEASE", path):
                save_release(frame, T, "forecast", path)
                first = api.health()
                self.assertEqual(api.map_layer(T.isoformat(), first["run_id"])["features"][0]["properties"]["pm25"], 10)
                save_release(frame.assign(pm25=19), T, "forecast", path)
                second = api.health()
                with self.assertRaises(HTTPException) as context:
                    api.map_layer(T.isoformat(), first["run_id"])
                self.assertEqual(context.exception.status_code, 409)
                self.assertEqual(api.map_layer(T.isoformat(), second["run_id"])["features"][0]["properties"]["pm25"], 19)

    def test_earliest_start_depends_on_publication_and_live_clock(self):
        published = T + pd.Timedelta(minutes=15, seconds=1)
        metadata = dict(forecast_mode="live", published_at=published.isoformat())
        self.assertEqual(api.earliest_start(metadata, T), T + pd.Timedelta(minutes=16))
        self.assertEqual(api.earliest_start(metadata, T + HOUR), T + HOUR)
        self.assertIsNone(api.earliest_start(dict(metadata, forecast_mode="replay"), T + HOUR))
