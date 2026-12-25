"""Проверка кэша подложки и сжатия ответов. Интернет и данные проекта не нужны.

Запуск: python -m unittest tests.test_tiles
"""

import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import requests
from fastapi import HTTPException
from starlette.middleware.gzip import GZipMiddleware

from src.map_routing import api, tiles

Z = 13
X, Y = tiles.tile_at(43.24, 76.92, Z)
PICTURE = tiles.PNG + b"tile"


def answer(content=PICTURE, status=200, cache="max-age=60"):
    result = requests.Response()
    result.status_code, result._content = status, content
    result.headers["Cache-Control"] = cache
    return result


class TilesTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / str(Z) / str(X) / f"{Y}.png"
        for change in (patch.object(tiles, "TILES", Path(folder.name)),
                       patch.object(tiles.session, "get", return_value=answer())):
            mock = change.start()
            self.addCleanup(change.stop)
        self.get = mock

    def ask(self, z=Z, x=X, y=Y):
        return tiles.tile(z, x, y, SimpleNamespace(headers={"referer": "https://site.example/"}))

    def expire(self):
        os.utime(self.path, (time.time() - 10,) * 2)

    def test_tile_is_downloaded_once(self):
        self.assertEqual([self.ask().body, self.ask().body], [PICTURE, PICTURE])
        self.get.assert_called_once()
        headers = self.get.call_args.kwargs["headers"]
        self.assertEqual(headers, {"User-Agent": tiles.USER_AGENT, "Referer": "https://site.example/"})
        self.assertGreater(self.path.stat().st_mtime, time.time() + tiles.MIN_AGE - 60)

    def test_expired_tile_is_refreshed(self):
        self.ask()
        self.expire()
        self.get.return_value = answer(PICTURE + b"new")
        self.assertEqual(self.ask().body, PICTURE + b"new")

    def test_expired_tile_survives_an_outage(self):
        self.ask()
        self.expire()
        self.get.side_effect = requests.ConnectionError("offline")
        with self.assertLogs("uvicorn.error", "WARNING"):
            self.assertEqual(self.ask().body, PICTURE)

    def test_errors_fall_back_to_osm_and_are_not_cached(self):
        for bad in (answer(status=429), answer(b"<html>")):
            self.get.return_value = bad
            with self.assertLogs("uvicorn.error", "WARNING"):
                result = self.ask()
            self.assertEqual((result.status_code, result.headers["cache-control"]), (307, "no-store"))
            self.assertFalse(self.path.exists())

    def test_other_places_are_not_proxied(self):
        self.assertEqual(self.ask(Z, 0, 0).status_code, 307)
        with self.assertRaises(HTTPException):
            self.ask(Z, 2 ** Z, 0)
        self.get.assert_not_called()

    def test_busy_downloads_do_not_wait(self):
        with patch.object(tiles.DOWNLOADS, "acquire", return_value=False):
            self.assertEqual(self.ask().status_code, 307)
        self.get.assert_not_called()

    def test_cache_size_is_limited(self):
        self.ask()
        self.ask(Z, X + 1, Y)
        self.expire()
        with patch.object(tiles, "MAX_CACHE_BYTES", len(PICTURE)):
            tiles.prune()
        self.assertEqual([p.parent.name for p in tiles.TILES.rglob("*.png")], [str(X + 1)])

    def test_api_serves_tiles_and_compresses_answers(self):
        self.assertEqual(str(api.app.url_path_for("tile", z=Z, x=X, y=Y)), f"/tiles/{Z}/{X}/{Y}.png")
        self.assertIn(GZipMiddleware, [item.cls for item in api.app.user_middleware])


if __name__ == "__main__":
    unittest.main()
