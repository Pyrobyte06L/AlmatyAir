"""Проверка фоновой подготовки маршрутов к новому выпуску. Данные проекта не нужны.

Запуск: python -m unittest tests.test_warm_up
"""

import unittest
from threading import Barrier, Event, Thread
from unittest.mock import patch

from src.map_routing import api


class WarmUpTest(unittest.TestCase):
    def run_checks(self, versions, prepare=None):
        """Проходит по списку версий выпуска и возвращает, на каких из них готовились оценки."""
        stop, seen, prepared = Event(), iter(versions), []
        current = [None]

        def version():
            current[0] = next(seen)
            if current[0] is None:
                raise FileNotFoundError
            return current[0]

        def ready():
            prepared.append(current[0])
            if prepare:
                prepare()

        left = [len(versions)]

        def wait(_seconds):
            left[0] -= 1
            if not left[0]:
                stop.set()

        with patch.object(api, "preload_routers"), patch.object(api, "release_version", version), \
                patch.object(api, "prepare_estimators", ready), patch.object(stop, "wait", wait):
            api.warm_up(stop)
        return prepared

    def test_each_release_is_prepared_once(self):
        self.assertEqual(self.run_checks([None, "a", "a", "b", "b"]), ["a", "b"])

    def test_failed_release_does_not_stop_the_watch(self):
        def fail():
            raise RuntimeError("bad release")

        with self.assertLogs("uvicorn.error", "ERROR"):
            self.assertEqual(self.run_checks(["a", "a", "b"], fail), ["a", "b"])

    def test_missing_network_does_not_block_the_other(self):
        built = []

        def build(mode, _current):
            built.append(mode)
            if mode == "walk":
                raise RuntimeError("no graph")

        with patch.object(api, "snapshot"), patch.object(api, "estimator", build), \
                self.assertLogs("uvicorn.error", "ERROR"):
            api.prepare_estimators()
        self.assertEqual(set(built), {"walk", "bike"})

    def test_parallel_requests_share_one_estimator(self):
        release, barrier, results, built = api.MapRelease(None), Barrier(2), [], []

        def build(*_args):
            built.append(1)
            Event().wait(0.05)
            return object()

        def ask():
            barrier.wait()
            results.append(api.estimator("walk", release))

        self.addCleanup(api.build_estimator.cache_clear)
        with patch.object(api, "router"), patch.object(api, "Exposure", build):
            threads = [Thread(target=ask) for _ in range(2)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual(len(built), 1)
        self.assertIs(results[0], results[1])


if __name__ == "__main__":
    unittest.main()
