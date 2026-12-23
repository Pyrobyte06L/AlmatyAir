# Проверяем суточные признаки, калибровку и сохранение пакета M4.
# Вход — искусственная сеть и временные файлы, выход — проверки без рабочего архива.
# Запуск: python -m unittest discover -s tests -p test_faults.py

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import joblib
import numpy as np
import pandas as pd

from src.models import faults as m4


class FaultTests(unittest.TestCase):
    def setUp(self):
        times = pd.date_range("2026-01-01", periods=48, freq="h", name="time_utc", tz="UTC")
        self.values = pd.DataFrame(np.tile(np.arange(48)[:, None] + 10., (1, 6)), index=times)
        sites = pd.DataFrame(dict(lat=np.arange(6) / 100 + 43., lon=77.))
        mock = patch.object(m4, "stations", return_value=sites)
        mock.start()
        self.addCleanup(mock.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "faults.joblib"

    def test_city_peak_and_local_faults(self):
        values = self.values.copy()
        values.iloc[10] += 300
        values.iloc[12, 0] += 300
        values.iloc[:24, 1] += 50
        values.iloc[:24, 2] = 20
        x = m4.daily_features(values).loc[values.index[0]]
        self.assertEqual(x.loc[0, "impulse"], 300)
        self.assertEqual(x.loc[1, "persistent"], 50)
        self.assertGreater(x.loc[2, "flat"], .8)
        self.assertEqual(x.loc[3, "impulse"], 0)

    def test_skip_missing_hours_and_day_boundaries(self):
        values = self.values.copy()
        values.iloc[23, 0] += 300
        values.iloc[12, 0] += 300
        values.iloc[:13, 1] = np.nan
        x = m4.daily_features(values.drop(values.index[11])).loc[values.index[0]]
        self.assertNotIn(1, x.index)
        self.assertEqual(x.loc[0, "impulse"], 0)

    def test_threshold_and_invalid_calibration(self):
        y = np.array([False, True, True, True, True, True])
        score = np.array([.65, .9, .8, .75, .7, .1])
        self.assertAlmostEqual(m4.pick_threshold(score, y), .1)
        # При втором ложном срабатывании выше F1 у порога с полнотой ровно 80%.
        self.assertAlmostEqual(m4.pick_threshold(np.append(score, .6), np.append(y, False)), .7)
        with self.assertRaises(ValueError):
            m4.pick_threshold(score, np.zeros(len(y), bool))

    def test_reject_legacy_artifact(self):
        joblib.dump(m4.IsolationForest(), self.path)
        with self.assertRaisesRegex(ValueError, "Incompatible M4"):
            m4.load_faults(self.path)

    def test_roundtrip_and_bad_replacement(self):
        values, _ = m4.inject(self.values)
        x = m4.daily_features(values)
        names = m4.CANDIDATES["robust"]
        model = m4.fit(x, names)
        bundle = dict(schema_version=m4.SCHEMA, features=names, candidate="robust", model=model,
                      threshold=.55)
        bundle["reference"] = dict(candidate="baseline", model=m4.fit(x, m4.BASE),
                                   features=m4.BASE, threshold=.65)
        m4.publish(bundle, x, self.path)
        saved = self.path.read_bytes()
        result = m4.detect(values, self.path)
        np.testing.assert_array_equal(result.score, -model.score_samples(x[names]))
        np.testing.assert_array_equal(result.flagged, result.score >= .55)
        np.testing.assert_array_equal(result.reference_flagged, result.reference_score >= .65)
        for change in (dict(reference={}), dict(features=names[::-1]), dict(threshold=np.nan), dict(threshold=1.2)):
            with self.assertRaises(ValueError):
                m4.publish(bundle | change, x, self.path)
            self.assertEqual(self.path.read_bytes(), saved)

    def test_injections_reproducible_and_input_unchanged(self):
        copy = self.values.copy()
        first, labels = m4.inject(self.values, 101, True)
        second, again = m4.inject(self.values, 101, True)
        pd.testing.assert_frame_equal(copy, self.values)
        pd.testing.assert_frame_equal(first, second)
        self.assertEqual(labels, again)
        self.assertEqual(len(labels), 6)
