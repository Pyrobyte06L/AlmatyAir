import unittest
from unittest.mock import patch

import networkx as nx
import pandas as pd

from src.map_routing import api
from src.map_routing.best_time import find_options, search_day
from src.map_routing.exposure import Exposure
from src.map_routing.release import HOUR, TO_WGS84
from src.map_routing.routing import Router


class BestTimeTests(unittest.TestCase):
    def test_local_day_and_overnight_boundaries(self):
        now = pd.Timestamp("2026-12-19T21:10+05:00").tz_convert("UTC")
        self.assertEqual(search_day(now, now, "today", False), (now, now + pd.Timedelta(minutes=50)))
        lower, upper = search_day(now, now, "tomorrow", True)
        self.assertEqual(lower.tz_convert("Asia/Almaty").day, 20)
        self.assertEqual(lower.tz_convert("Asia/Almaty").hour, 0)
        self.assertEqual(upper - lower, 24 * HOUR)

    def test_ranks_route_starts_by_dose_and_respects_trip_end_and_spacing(self):
        hour = pd.Timestamp("2026-12-19T07:00+05:00").tz_convert("UTC")
        x, y = 655000, 4790000
        graph = nx.MultiDiGraph()
        graph.add_node(1, x=x + 100, y=y)
        graph.add_node(2, x=x + 900, y=y)
        graph.add_edge(1, 2)
        sites = [TO_WGS84.transform(x + offset, y) for offset in (250, 750)]
        values = [35, 30, 10, 35, 35, 20, 35, 15, 1]
        rows = [dict(location_id=-i - 1, lon=lon, lat=lat, time_utc=hour + j * HOUR,
                     pm25=pm25, coverage="reliable")
                for i, (lon, lat) in enumerate(sites) for j, pm25 in enumerate(values)]
        source = Exposure(Router(graph), pd.DataFrame(rows))
        a, b = TO_WGS84.transform(x + 100, y), TO_WGS84.transform(x + 900, y)
        options, status = find_options(source, a, b, 1.6, hour, hour + 9 * HOUR, hour + 8 * HOUR)
        self.assertEqual(status, "optimized")
        self.assertEqual(len(options), 3)
        self.assertEqual([item["route"]["properties"]["mean_pm25"] for item in options], [10, 15, 20])
        by_time = sorted(options, key=lambda item: item["departure_utc"])
        self.assertLessEqual(pd.Timestamp(by_time[-1]["arrival_utc"]), hour + 8 * HOUR)
        for first, second in zip(by_time, by_time[1:]):
            self.assertGreaterEqual(pd.Timestamp(second["departure_utc"]) - pd.Timestamp(first["arrival_utc"]), HOUR)
        now = hour + 3 * HOUR
        remaining, _ = find_options(source, a, b, 1.6, hour, hour + 9 * HOUR, hour + 8 * HOUR, clock=lambda: now)
        self.assertTrue(remaining)
        self.assertTrue(all(pd.Timestamp(item["departure_utc"]) >= now for item in remaining))

    def test_too_late_suggests_tomorrow_and_labels_e3(self):
        now = pd.Timestamp.now(tz="UTC")
        frame = pd.DataFrame({"kind": ["forecast"], "forecast_mode": ["live"], "run_id": ["release"],
                              "published_at": [now.isoformat()], "methods": ["E3"],
                              "time_utc": [now.floor("h")]})
        request = api.BestTimeInput(day="today", run_id="release",
                                    route={"type": "loop", "start": {"lat": 43.25, "lon": 76.93},
                                           "distance_km": 3})
        with patch.object(api, "snapshot", return_value=api.MapRelease(frame)) as snapshot, patch.object(
            api, "search_day", return_value=(now, now)
        ), patch.object(api, "estimator") as estimator:
            result = api.best_time(request)
        self.assertEqual(result["suggested_day"], "tomorrow")
        self.assertEqual(result["methods"], ["E3"])
        self.assertEqual(result["options"], [])
        estimator.assert_not_called()
        snapshot.assert_called_once_with("release")
