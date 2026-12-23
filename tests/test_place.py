import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from fastapi import HTTPException

from src.map_routing import api, place
from src.map_routing.release import TO_METRES, TO_WGS84, save_release


class Model:
    # Подставная модель: каждый признак даёт одинаковый вклад scale, как pred_contrib у LightGBM
    def __init__(self, names, scale):
        self.names, self.scale = names, scale

    def feature_name(self):
        return self.names

    def predict(self, x, pred_contrib=False, num_threads=1):
        return np.hstack([np.full((len(x), len(self.names)), self.scale), np.ones((len(x), 1))])


class ReasonTests(unittest.TestCase):
    def setUp(self):
        stations = pd.DataFrame({"x": [0, 1000, 5000, 20000], "y": [0, 0, 0, 0]}, index=[1, 2, 3, 4])
        self.enterContext(patch.object(place, "station_xy", return_value=stations))

    def test_features_are_grouped_and_the_model_is_chosen_like_inference(self):
        e6 = Model(["h", "last", "blh", "wind_speed", "weather_age", "near_mean"], 2.0)
        e3 = Model(["h", "last", "hour"], -1.0)
        x = pd.DataFrame({"h": [1, 1, 1], "last": [10, 20, np.nan], "blh": 1, "wind_speed": 1,
                          "weather_age": [3, np.nan, 3], "near_mean": 1, "hour": 1})
        out = place.explain({"model": e6, "fallback": e3}, x)
        self.assertEqual(out.loc[0, "mixing"], 2)
        self.assertEqual(out.loc[0, "recent"], 2)
        self.assertEqual(out.loc[1, "time"], -1)
        self.assertTrue(np.isnan(out.loc[1, "mixing"]))
        self.assertTrue(out.loc[2].isna().all())  # Нет последнего замера: E0, объяснять нечего

    def test_point_reasons_use_three_nearest_stations_and_drop_small_effects(self):
        reasons = pd.DataFrame({"location_id": [1, 2, 3, 4] * 2, "h": [1] * 4 + [2] * 4})
        for group in place.SHOWN:
            reasons[group] = 0.0
        reasons.loc[reasons.h.eq(1), "mixing"] = [6, 6, 6, 100]
        reasons.loc[reasons.h.eq(1), "wind"] = [-3, -3, -3, 0]
        reasons.loc[reasons.h.eq(2), "recent"] = 0.2
        result = place.point_reasons(reasons, 100, 0)
        self.assertEqual(result[1], [
            {"text": "Smoke is stuck under a low layer of air", "effect": 6.0},
            {"text": "Wind is carrying the smoke away", "effect": -3.0},
        ])
        self.assertEqual(result[2], [])

    def test_point_days_skip_missing_stations(self):
        days = pd.DataFrame({"location_id": [1, 2, 3, 4], "day": 3, "date": "2026-12-26",
                             "pm25": [30, 30, np.nan, 90]})
        self.assertEqual(place.point_days(days, 0, 0), [{"date": "2026-12-26", "pm25": 30.0}])

    def test_cluster_names_are_ranked_from_clean_to_polluted(self):
        names = place.cluster_names({0: "Winter mean 54 ug/m3, peak 20:00", 1: "Winter mean 31 ug/m3, peak 21:00",
                                     2: "Winter mean 88 ug/m3, peak 19:00"})
        self.assertEqual([names[k][0] for k in (1, 0, 2)], [0, 1, 2])
        self.assertTrue(names[2][1].startswith("Most polluted areas"))


class PlaceEndpointTests(unittest.TestCase):
    def setUp(self):
        self.x, self.y = TO_METRES.transform(76.93, 43.25)
        self.issue = pd.Timestamp("2026-12-01T00:00Z")
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = folder / "release.parquet"
        self.enterContext(patch.object(api, "RELEASE", self.path))
        self.enterContext(patch.object(place, "REASONS", folder / "reasons.parquet"))
        self.enterContext(patch.object(place, "DAYS", folder / "days.parquet"))
        lon, lat = TO_WGS84.transform(self.x, self.y)
        hours = pd.date_range(self.issue, periods=3, freq="h")
        grid = pd.DataFrame({"location_id": -1, "time_utc": hours, "lat": lat, "lon": lon,
                             "pm25": 20.0, "reliable": 1, "support": 4})
        save_release(grid, self.issue, "forecast", self.path)
        self.run_id = api.health()["run_id"]
        # Одна станция прямо в центре ячейки
        self.enterContext(patch.object(place, "station_xy",
                                       return_value=pd.DataFrame({"x": [self.x], "y": [self.y]}, index=[7])))

    def forecast(self):
        lon, lat = TO_WGS84.transform(self.x, self.y)
        return api.point_forecast(lat, lon)

    def test_forecast_has_no_reasons_until_the_extras_exist(self):
        result = self.forecast()
        self.assertTrue(all(hour.reasons == [] for hour in result.hours))
        self.assertEqual(result.days, [])

    def test_forecast_attaches_reasons_by_hour_and_days(self):
        reasons = pd.DataFrame({"location_id": [7], "h": [1], "time_utc": [self.issue + pd.Timedelta(hours=1)]})
        for group in place.SHOWN:
            reasons[group] = 0.0
        reasons["wind"] = -4.0
        days = pd.DataFrame({"location_id": [7], "day": [3], "date": ["2026-12-04"], "pm25": [33.3]})
        place.save_extras(self.run_id, reasons, days)
        result = self.forecast()
        self.assertEqual(result.hours[0].reasons, [])
        self.assertEqual(result.hours[1].reasons[0].text, "Wind is carrying the smoke away")
        self.assertEqual(result.days[0].pm25, 33.3)

        # Причины от прошлого выпуска не показываем
        place.save_extras("old-run", reasons, days)
        self.assertEqual(self.forecast().hours[1].reasons, [])

    def test_address_score_and_clusters(self):
        lon, lat = TO_WGS84.transform(self.x, self.y)
        table = pd.DataFrame({"lat": [lat], "lon": [lon], "year": [31.24], "winter": [62.0], "cleaner_than": [40.0],
                              "cluster": [2], "cluster_name": ["Most polluted areas"]},
                             index=pd.Index([-1], name="location_id"))
        table.attrs["period"] = (self.issue - pd.Timedelta(days=365), self.issue)
        with patch.object(place, "area_table", return_value=table):
            api.clusters_layer.cache_clear()
            score = api.address_score(lat, lon)
            self.assertEqual((score.year_mean, score.cleaner_than_pct, score.cluster.id), (31.2, 40, 2))
            with self.assertRaises(HTTPException) as error:
                api.address_score(lat + 0.05, lon)
            self.assertEqual(error.exception.status_code, 404)
            layer = api.clusters()
            self.assertEqual(layer["features"][0]["properties"], {"cell_id": -1, "cluster": 2, "name": "Most polluted areas"})


if __name__ == "__main__":
    unittest.main()
