"""Кэш подложки OpenStreetMap: плитку скачиваем, только когда её открыли на карте, и храним на диске.

Вход: GET /tiles/{z}/{x}/{y}.png. Выход: картинка из data/raw/tiles или переадресация на сервер OSM.
Подключается в api.py. Правила OSM (https://operations.osmfoundation.org/policies/tiles/) запрещают
скачивать плитки заранее, поэтому предзагрузки здесь нет и добавлять её нельзя.
"""

import logging
import os
import re
import time
from itertools import count
from math import asinh, pi, radians, tan
from tempfile import NamedTemporaryFile
from threading import BoundedSemaphore, Lock

import requests
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from src import config

log = logging.getLogger("uvicorn.error")
router = APIRouter()

TILES = config.RAW_DIR / "tiles"
SOURCE = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
USER_AGENT = "AlmatyAir/0.1 (+https://github.com/Pyrobyte06L/AlmatyAir)"
AREA = (42.6, 75.6, 43.95, 78.25)   # юг, запад, север, восток: город и окрестности на экране
MAX_ZOOM = 19
MIN_AGE = 7 * 24 * 3600             # не меньше недели, как просят правила OSM
MAX_AGE = 30 * 24 * 3600
MAX_CACHE_BYTES = 500 * 1024 ** 2
PRUNE_EVERY = 200                   # раз в столько сохранений проверяем размер кэша
PNG = b"\x89PNG\r\n\x1a\n"

# Медленный OSM не должен занять все потоки сервера и задержать прогноз и маршруты
DOWNLOADS = BoundedSemaphore(12)
PRUNING = Lock()
session = requests.Session()
session.mount("https://", requests.adapters.HTTPAdapter(pool_connections=1, pool_maxsize=12))
saved = count(1)


def tile_at(lat, lon, z):
    size = 2 ** z
    return int((lon + 180) / 360 * size), int((1 - asinh(tan(radians(lat))) / pi) / 2 * size)


def in_area(z, x, y):
    south, west, north, east = AREA
    left, top = tile_at(north, west, z)
    right, bottom = tile_at(south, east, z)
    return left <= x <= right and top <= y <= bottom


def lifetime(cache_control):
    found = re.search(r"max-age=(\d+)", cache_control or "")
    return min(MAX_AGE, max(MIN_AGE, int(found.group(1)) if found else 0))


def read(path):
    """Картинка и сколько секунд она ещё свежая. Срок годности хранится как время изменения файла."""
    try:
        with path.open("rb") as file:
            return file.read(), os.fstat(file.fileno()).st_mtime - time.time()
    except FileNotFoundError:
        return None, 0


def download(z, x, y, referer):
    headers = {"User-Agent": USER_AGENT}
    if referer:
        headers["Referer"] = referer  # OSM просит не терять адрес сайта, если запрос идёт через свой сервер
    answer = session.get(SOURCE.format(z=z, x=x, y=y), headers=headers, timeout=(3, 8))
    answer.raise_for_status()
    if not answer.content.startswith(PNG):
        raise ValueError("OpenStreetMap returned something other than a PNG tile.")
    return answer.content, lifetime(answer.headers.get("Cache-Control"))


def save(path, content, age):
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as file:
            temporary = file.name
            file.write(content)
        expires = time.time() + age
        os.utime(temporary, (expires, expires))
        os.replace(temporary, path)
        if next(saved) % PRUNE_EVERY == 0:
            prune()
    except OSError as exc:  # Нет прав или места: плитку всё равно отдаём
        log.warning("Map tile was not cached: %s", exc)
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)


def prune():
    # Кэш не должен заполнить диск: лишнее удаляем, начиная с плиток, срок которых истекает раньше
    if not PRUNING.acquire(blocking=False):
        return
    try:
        files = sorted((info.st_mtime, info.st_size, path) for path in TILES.rglob("*.png")
                       for info in [path.stat()])
        total = sum(size for _, size, _ in files)
        for _, size, path in files:
            if total <= MAX_CACHE_BYTES:
                break
            path.unlink(missing_ok=True)
            total -= size
    finally:
        PRUNING.release()


def image(content, age):
    return Response(content, media_type="image/png", headers={"Cache-Control": f"public, max-age={max(60, int(age))}"})


@router.get("/tiles/{z}/{x}/{y}.png", include_in_schema=False)
def tile(z: int, x: int, y: int, request: Request):
    if not (0 <= z <= MAX_ZOOM and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(404, "No such map tile.")
    # Запасной путь: браузер берёт плитку прямо у OSM, как раньше
    direct = RedirectResponse(SOURCE.format(z=z, x=x, y=y), 307, headers={"Cache-Control": "no-store"})
    if not in_area(z, x, y):
        return direct
    path = TILES / str(z) / str(x) / f"{y}.png"
    content, age = read(path)
    if content is not None and age > 0:
        return image(content, age)
    if DOWNLOADS.acquire(blocking=False):
        try:
            fresh, age = download(z, x, y, request.headers.get("referer"))
        except (requests.RequestException, ValueError) as exc:
            log.warning("Map tile %s/%s/%s was not downloaded: %s", z, x, y, exc)
        else:
            save(path, fresh, age)
            return image(fresh, age)
        finally:
            DOWNLOADS.release()
    # Просроченная плитка лучше пустого места на карте
    return image(content, 0) if content is not None else direct
