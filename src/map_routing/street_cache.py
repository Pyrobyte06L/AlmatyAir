"""Быстрая загрузка графа улиц: рядом с GraphML держим его копию в pickle.

Вход: <mode>.graphml из src.map_routing.streets. Выход: граф и файл <mode>.graph.pickle.
Копия создаётся сама при первой загрузке и обновляется, если GraphML изменился. Вызывается из api.py.
"""

import logging
import os
import pickle
from tempfile import NamedTemporaryFile

import networkx as nx
import osmnx as ox

log = logging.getLogger("uvicorn.error")


def load_graph(path):
    info = path.stat()
    # Версия networkx в метке: копию мог записать другой Python (Docker и локальный запуск делят data/)
    stamp = info.st_size, info.st_mtime_ns, nx.__version__
    cache = path.with_suffix(".graph.pickle")
    try:
        with cache.open("rb") as file:
            if pickle.load(file) == stamp:
                return pickle.load(file)
    except FileNotFoundError:
        pass
    except Exception as exc:  # Битая или несовместимая копия: граф всегда можно прочитать из GraphML
        log.warning("Street graph cache %s is unreadable, rebuilding: %s", cache.name, exc)
    graph = ox.load_graphml(path)
    save(cache, stamp, graph)
    return graph


def save(cache, stamp, graph):
    temporary = None
    try:
        with NamedTemporaryFile(dir=cache.parent, suffix=".tmp", delete=False) as file:
            temporary = file.name
            pickle.dump(stamp, file, protocol=5)
            pickle.dump(graph, file, protocol=5)
        os.replace(temporary, cache)
    except OSError as exc:  # Нет прав или места: сервис работает и без копии
        log.warning("Street graph cache %s was not saved: %s", cache.name, exc)
        if temporary is not None and os.path.exists(temporary):
            os.unlink(temporary)
