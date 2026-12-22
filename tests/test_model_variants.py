import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from src import config
from src.map_routing import model_variants as mv
from src.map_routing import release

T = pd.Timestamp("2026-12-19T15:00Z")


class ExperimentalReleaseTests(unittest.TestCase):
    def test_default_is_production_and_paths_are_disjoint(self):
        if not release.EXPERIMENTAL:
            self.assertEqual(config.SERVICE_FORECAST, "hourly")
            self.assertEqual(release.RELEASE, release.DIRECTORY / "release.parquet")
            with self.assertRaises(RuntimeError):
                mv.sync()
        root = config.ROOT / "model-output"
        outputs = {release.variant_directory(root, v) for v in release.VARIANTS}
        self.assertEqual(len(outputs), 5)
        self.assertNotIn(release.DIRECTORY, outputs)
        for value in ("", "../map_routing", "other"):
            with self.assertRaises(ValueError):
                release.variant_directory(root, value)

    def test_source_mode_and_expiry(self):
        source = dict(kind="forecast", issue=T, forecast_mode="live")
        self.assertEqual(mv.release_mode(source, T), "live")
        self.assertEqual(mv.release_mode(source, T + 49 * release.HOUR), "replay")
        self.assertEqual(mv.release_mode(dict(source, forecast_mode="replay"), T), "replay")
        with self.assertRaises(ValueError):
            mv.release_mode(source, T - release.HOUR)

    def test_shared_weather_never_fetches_and_respects_cutoff(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            key = "2026121906"
            self.assertIsNone(mv.shared_weather(root, key, T))
            with self.assertRaises(ValueError):
                mv.shared_weather(root, "../secret", T)
            (root / f"ifs_{key}.parquet").touch()
            runs = pd.DataFrame(dict(weather_run_id=[key, key, "2026121900"],
                                     available_at=[T, T + release.HOUR, T]))
            with patch.object(mv, "load_runs", return_value=runs):
                result = mv.shared_weather(root, key, T)
            self.assertEqual(result.index.size, 1)
            self.assertEqual(result.available_at.iloc[0], T)

    def test_variant_dispatch(self):
        args = (T, object(), object(), None)
        mapping = object()
        with patch.object(mv, "load") as load, patch.object(mv, "hourly_grid") as hourly:
            for variant, name in [("global", "hourly"), ("final", "hourly_final")]:
                mv.variant_grid(variant, *args, mapping)
                load.assert_called_with(name)
                hourly.assert_called_with(*args, hourly=load.return_value, mapping=mapping)
        with patch.object(mv.district_inference, "batch") as district, patch.object(
            mv.time_of_day_inference, "batch"
        ) as periods, patch.object(mv, "spatial_grid") as grid:
            for variant, letter in [("district", "C"), ("district_feature", "B")]:
                mv.variant_grid(variant, *args, mapping)
                district.assert_called_with(*args, variant=letter)
                grid.assert_called_with(T, district.return_value, args[2], None, mapping)
            mv.variant_grid("time_of_day", *args, mapping)
            periods.assert_called_once_with(*args)
            with self.assertRaises(ValueError):
                mv.variant_grid("unknown", *args, mapping)

    def test_sync_tracks_production_without_modifying_it(self):
        with tempfile.TemporaryDirectory() as folder:
            source_dir = Path(folder)
            dest = source_dir / "district"
            dest.mkdir()
            output = dest / "release.parquet"
            source_path = source_dir / "release.parquet"
            source = pd.DataFrame([dict(kind="forecast", issue=T, run_id="original", forecast_mode="replay",
                                        published_at=T.isoformat(), weather_runs="")])
            source.to_parquet(source_path)
            original = source_path.read_bytes()
            geo = source_dir / "geo.parquet"
            pd.DataFrame(dict(location_id=[-1])).to_parquet(geo)
            with patch.multiple(mv, VARIANT="district", OUTPUT=dest, DIRECTORY=source_dir,
                                RELEASE=output, GEOGRAPHY=geo), patch.object(mv, "load"), patch.object(
                mv, "station_inputs", return_value=(None, T)
            ) as inputs, patch.object(mv, "variant_grid", return_value=(None, None)), patch.object(
                mv, "publish_grid"
            ) as publish:
                self.assertTrue(mv.sync())
                self.assertEqual(inputs.call_args.args[2], T)
                self.assertEqual(publish.call_args.kwargs["source_run_id"], "original")
                self.assertEqual(publish.call_args.args[-1], dest / "releases")
                pd.DataFrame([dict(source_run_id="original", forecast_mode="replay",
                                   forecast_variant="district")]).to_parquet(output)
                self.assertFalse(mv.sync())
                self.assertEqual(source_path.read_bytes(), original)
                source.assign(run_id="next").to_parquet(source_path)
                self.assertTrue(mv.sync())
                self.assertEqual(publish.call_count, 2)
                self.assertEqual(publish.call_args.kwargs["source_run_id"], "next")
