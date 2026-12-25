"""Ограничения длины и поиск вариантов A → B на направленном графе."""

from collections import defaultdict
from dataclasses import dataclass
from heapq import nsmallest
from itertools import count
from math import hypot

from src.map_routing.routing import Traversal, distance_tree

TOLERANCE = 0.10
EPSILON_M = 1e-6


@dataclass(frozen=True)
class DistanceLimit:
    mode: str
    target_m: float

    @property
    def lower_m(self):
        return self.target_m * (1 - TOLERANCE) if self.mode == "around" else 0.0

    @property
    def upper_m(self):
        return self.target_m * (1 + TOLERANCE) if self.mode == "around" else self.target_m

    def includes(self, length):
        return self.lower_m - EPSILON_M <= length <= self.upper_m + EPSILON_M


class Corridor:
    """Узлы графа, через которые путь A → B ещё укладывается в заданную длину.

    Заменяет nx.subgraph_view: тот вызывает фильтр при каждом обходе соседей,
    а здесь соседи узла отбираются один раз и дальше берутся из словаря.
    """

    def __init__(self, graph, start, finish, upper):
        self.graph = graph
        self.nodes = graph.nodes
        self.start, self.finish = (start.x, start.y), (finish.x, finish.y)
        self.limit = upper + EPSILON_M
        self.allowed = {}
        self.adjacent = {}

    def has_node(self, node):
        inside = self.allowed.get(node)
        if inside is None:
            inside = False
            if node in self.graph:
                attrs = self.nodes[node]
                x, y = attrs["x"], attrs["y"]
                lower_bound = hypot(x - self.start[0], y - self.start[1])
                lower_bound += hypot(x - self.finish[0], y - self.finish[1])
                inside = lower_bound <= self.limit
            self.allowed[node] = inside
        return inside

    __contains__ = has_node

    def __getitem__(self, node):
        neighbors = self.adjacent.get(node)
        if neighbors is None:
            neighbors = {other: edges for other, edges in self.graph[node].items() if self.has_node(other)}
            self.adjacent[node] = neighbors
        return neighbors


def corridor(router, start, finish, upper):
    return Corridor(router.graph, start.point, finish.point, upper)


def simple_path(parts):
    junctions = [part.edge[1] for part in parts[:-1]]
    if len(junctions) != len(set(junctions)):
        return False
    # Не набираем расстояние разворотом на том же ребре между двумя частичными сегментами.
    roads = [frozenset(part.edge[:2]) for part in parts]
    return len(roads) == len(set(roads))


def join_trees(router, start, finish, limit, region):
    # К ребру u → v присоединяем доступные по направлению пути A → u и v → B.
    out = distance_tree(router, start, limit.upper_m + EPSILON_M, True,
                        allowed=region.has_node)
    home = distance_tree(router, finish, limit.upper_m + EPSILON_M, False,
                         allowed=region.has_node)
    seen = set()
    yield from cross_edges(router, limit, out, home, seen)
    if limit.mode == "around":
        # Второе дерево возврата помогает найти обходы, когда кратчайшие пути
        # из обоих деревьев проходят по одному и тому же участку.
        outward_streets = {frozenset(part.edge[:2]) for _, part in out.parents.values() if part}
        home = distance_tree(router, finish, limit.upper_m + EPSILON_M, False,
                             allowed=region.has_node, avoided=outward_streets)
        yield from cross_edges(router, limit, out, home, seen)


def cross_edges(router, limit, out, home, seen):
    graph = router.graph
    serial = count()
    buckets = defaultdict(list)
    for u, prefix in out.distances.items():
        for v, edges in graph[u].items():
            suffix = home.distances.get(v)
            if suffix is None:
                continue
            attrs = graph.nodes[v]
            tile = (int(attrs["x"] // 1000), int(attrs["y"] // 1000))
            for key, edge in edges.items():
                part = Traversal((u, v, key), 0, edge["route_length"])
                total = prefix + part.length + suffix
                if part.length > 0 and limit.includes(total):
                    band = int(total / limit.upper_m * 12)
                    rank = abs(total - limit.target_m) if limit.mode == "around" else total
                    buckets[tile, band].append((rank, next(serial), part))
    # Ограничиваем число детальных оценок, сохраняя варианты из разных районов и по длине.
    sampled = [nsmallest(12, group) for group in buckets.values()]
    for bucket in range(12):
        for group in sampled:
            if bucket >= len(group):
                continue
            _, _, part = group[bucket]
            u, v, _ = part.edge
            path = out.path(u) + (part,) + home.path(v)
            if path not in seen and simple_path(path) and limit.includes(sum(p.length for p in path)):
                seen.add(path)
                yield path
                if len(seen) >= 320:
                    return
