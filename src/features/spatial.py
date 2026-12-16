import numpy as np
import pandas as pd
from pyproj import Transformer
from scipy.spatial.distance import cdist


def distances(target, source):
    transform = Transformer.from_crs(4326, 32643, always_xy=True)

    def coords(d):
        return np.column_stack(transform.transform(d.lon.to_numpy(), d.lat.to_numpy()))

    return cdist(coords(target), coords(source))


def interpolate(values, dist, radius=5000, power=2):
    # Строки — часы. Порядок столбцов совпадает с источниками в матрице расстояний.
    output = np.full((5, len(values), len(dist)), np.nan, dtype="float32")
    for i, row in enumerate(dist):
        order = np.argsort(row)
        order = order[row[order] <= radius]
        output[3, :, i] = 0
        if not order.size:
            continue
        x = values[:, order]
        ok = np.isfinite(x)
        selected = ok & (ok.cumsum(axis=1) <= 5)
        count = ok.sum(axis=1)
        first = ok.argmax(axis=1)
        closest = row[order][first]
        nearest = x[np.arange(len(x)), first]
        weights = selected * (1 / np.maximum(row[order], 1) ** power)
        denom = weights.sum(axis=1)
        estimate = (np.nan_to_num(x) * weights).sum(axis=1) / np.where(count, denom, np.nan)
        output[0, :, i] = np.where(closest == 0, nearest, estimate)
        output[1, :, i] = nearest
        output[2, :, i] = np.where(count, closest, np.nan)
        output[3, :, i] = count
        output[4, :, i] = (count >= 3) & (closest <= 2000)
    return dict(zip(["idw", "nearest", "distance", "support", "reliable"], output))


def neighbor_history(values, locations, k=5):
    d = distances(locations, locations)
    np.fill_diagonal(d, np.inf)
    nearest = np.argsort(d, axis=1)[:, :k]
    return np.stack([values[:, indices] for indices in nearest], axis=1)
