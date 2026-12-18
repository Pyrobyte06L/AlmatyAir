"""Подключение почасового комплекта и географии из доверенного архива команды."""

from pathlib import Path
from shutil import copy2
from tempfile import NamedTemporaryFile

import joblib
import pandas as pd
import pyarrow.parquet as pq

from src import config
from src.collectors.osm import STATIC
from src.map_routing.observations import atomic_parquet
from src.map_routing.release import demo_cells

GEOGRAPHY = config.PROCESSED_DIR / "geography.parquet"


def recover_geography(source, mapping):
    if mapping["model"] is not None:
        raise ValueError("This spatial model requires the original geography.parquet.")
    cache = source / "training" / "hourly"
    ids = pd.Index(joblib.load(cache / "hourly_baselines.joblib")["columns"], name="location_id")
    if not ids.is_unique or not set(mapping["sources"]).issubset(ids):
        raise ValueError("The validation cache does not match the mapping bundle.")

    samples = pq.ParquetFile(cache / "validation_0.parquet").iter_batches(
        batch_size=2 * len(ids), columns=["time_utc", *STATIC]
    )
    rows = next(samples).to_pandas()
    first, second = rows.iloc[:len(ids)], rows.iloc[len(ids):]
    if len(rows) != 2 * len(ids) or first.time_utc.nunique() != 1 or second.time_utc.nunique() != 1:
        raise ValueError("Expected two complete hourly validation blocks.")
    if first.time_utc.iloc[0] >= second.time_utc.iloc[0] or not first[STATIC].reset_index(
        drop=True
    ).equals(second[STATIC].reset_index(drop=True)):
        raise ValueError("Station order or static features differ between validation hours.")

    catalog = pd.read_parquet(config.PROCESSED_DIR / "locations.parquet").set_index("location_id")
    features = first[STATIC].set_axis(ids).join(catalog[["lat", "lon"]])
    if features[["lat", "lon", *STATIC]].isna().any().any():
        raise ValueError("Missing station coordinates or static features in the team archive.")
    # В IDW для ячеек нужны координаты. Признаки E6 восстановлены для станций.
    return pd.concat([features.reset_index(), demo_cells()], ignore_index=True)


def copy_bundle(source, target):
    with NamedTemporaryFile(dir=target.parent, delete=False) as output:
        path = Path(output.name)
    try:
        copy2(source, path)
        path.replace(target)
    finally:
        path.unlink(missing_ok=True)


def import_team(source):
    hourly = source / "hourly.joblib"
    mapping_file = source / "mapping.joblib"
    joblib.load(hourly)
    mapping = joblib.load(mapping_file)
    supplied = [source / "geography.parquet", source / "data" / "processed" / "geography.parquet"]
    matches = [path for path in supplied if path.exists()]
    if matches:
        geo = pd.read_parquet(matches[0])
        geo["source"] = "team_geography"
    elif GEOGRAPHY.exists():
        geo = pd.read_parquet(GEOGRAPHY)
    else:
        geo = recover_geography(source, mapping)
        geo["source"] = "team_station_features_local_idw_grid"
    if geo.location_id.duplicated().any() or not set(mapping["sources"]).issubset(geo.location_id):
        raise ValueError("Geography does not cover the trained mapping sources.")

    atomic_parquet(geo, GEOGRAPHY)
    for path in (hourly, mapping_file):
        copy_bundle(path, config.ARTIFACTS_DIR / path.name)
    print(f"Team bundles imported. Stations: {geo.location_id.gt(0).sum()}, cells: {geo.location_id.lt(0).sum()}.")
