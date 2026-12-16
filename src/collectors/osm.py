import hashlib

import geopandas as gpd
import numpy as np
import osmnx as ox
import pandas as pd
import shapely

from src import config as c
from src.collectors.weather import fetch

CRS = "EPSG:32643"
STATIC = ["elevation", "road_m", "houses_500m", "industrial_fraction", "plant_m"]


def project(points):
    return gpd.GeoDataFrame(points, geometry=gpd.points_from_xy(points.lon, points.lat),
                            crs=4326).to_crs(CRS)


def grid(boundary):
    x0, y0, x1, y1 = boundary.bounds
    x, y = np.mgrid[x0:x1:500, y0:y1:500]
    inside = shapely.contains_xy(boundary, x, y)
    geo = gpd.GeoSeries(gpd.points_from_xy(x[inside], y[inside]), crs=CRS).to_crs(4326)
    return pd.DataFrame({"location_id": -np.arange(1, len(geo)+1), "lat": geo.y, "lon": geo.x})


def collect():
    ox.settings.cache_folder = c.RAW_DIR / "osm"
    south, west, north, east = c.ALMATY_BBOX
    city = ox.geocode_to_gdf("Almaty, Kazakhstan").to_crs(CRS).geometry.iloc[0]
    bbox = gpd.GeoSeries([shapely.box(west, south, east, north)], crs=4326).to_crs(CRS).iloc[0]
    mesh = grid(city.intersection(bbox))
    stations = pd.read_parquet(c.PROCESSED_DIR / "locations.parquet")
    points = pd.concat([stations[["location_id", "lat", "lon"]], mesh], ignore_index=True)
    sites = project(points)
    print("Grid cells:", len(mesh), flush=True)
    bbox = (west-.02, south-.01, east+.02, north+.01)
    # Для больших слоёв используем локальную выгрузку OSM от Geofabrik.
    extract = c.RAW_DIR / "osm" / "kazakhstan.osm.pbf"
    if extract.exists():
        polygons = gpd.read_file(extract, layer="multipolygons", bbox=bbox,
                                 columns=["building", "landuse", "name", "boundary", "admin_level"],
                                 where="building IN ('house','detached') OR landuse='industrial' OR boundary='administrative'")
        districts = polygons[polygons.admin_level.eq("6")].to_crs(CRS)
        if not districts.empty:
            points["district"] = sites.sjoin(districts[["name", "geometry"]], how="left",
                                              predicate="within").groupby(level=0).name.first()
    for key, tags in {
        "road_m": {"highway": ["motorway", "trunk", "primary", "secondary"]},
        "plant_m": {"power": "plant"},
        "industrial_fraction": {"landuse": "industrial"},
        "houses_500m": {"building": ["house", "detached"]},
    }.items():
        print(key, flush=True)
        if extract.exists() and key == "houses_500m":
            features = polygons[polygons.building.isin(tags["building"])]
        elif extract.exists() and key == "industrial_fraction":
            features = polygons[polygons.landuse.eq("industrial")]
        else:
            features = ox.features_from_bbox(bbox, tags)
        if features.empty:
            raise ValueError(f"Missing OSM layer: {key}")
        shapes = features.to_crs(CRS).geometry.make_valid()
        if key == "houses_500m":
            left, _ = shapes.centroid.sindex.query(sites.geometry, predicate="dwithin", distance=500)
            points[key] = np.bincount(left, minlength=len(sites))
        elif key == "industrial_fraction":
            areas = sites.buffer(1000)
            points[key] = areas.intersection(shapes.union_all()).area / areas.area
        else:
            _, distance = shapes.sindex.nearest(sites.geometry, return_all=False, return_distance=True)
            points[key] = distance
    elevations = []
    for i in range(0, len(points), 100):
        part = points.iloc[i:i+100]
        params = {"latitude": ",".join(part.lat.round(6).astype(str)),
                  "longitude": ",".join(part.lon.round(6).astype(str))}
        key = hashlib.sha256(str(params).encode()).hexdigest()[:16]
        elevations.extend(fetch(c.OPEN_METEO_ELEVATION, params, c.RAW_DIR / "elevation" / f"{key}.json")["elevation"])
    points["elevation"] = elevations
    points.to_parquet(c.PROCESSED_DIR / "geography.parquet", index=False)
    print(points.describe())


if __name__ == "__main__":
    collect()
