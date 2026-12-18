import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import joblib
import numpy as np
import pandas as pd
from fastapi import HTTPException

from src.collectors.osm import STATIC
from src.map_routing import api, team_artifacts
from src.map_routing.release import HOUR, save_release
from src.models.inference import hourly_grid

T = pd.Timestamp("2026-12-18T04:00Z")


class TestModel:
    def feature_name(self):
        return ["last", "h"]

    def predict(self, features, num_threads):
        return features["last"] + features["h"]


class ForecastReleaseTests(unittest.TestCase):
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
