"""Подложка OSM со всеми дорогами независимо от пешеходного и велосипедного графов."""

import argparse
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import NamedTemporaryFile

import geopandas as gpd
import osmnx as ox
from shapely import LineString, STRtree, box

from src import config
from src.collectors.osm import CRS
from src.map_routing.release import DIRECTORY, TO_METRES, TO_WGS84

BASEMAP = DIRECTORY / "basemap.parquet"
RANKS = {
    "motorway": 0, "trunk": 0,
    "primary": 1, "secondary": 1,
    "tertiary": 2, "unclassified": 2, "residential": 2, "living_street": 2,
    "pedestrian": 3, "service": 3, "track": 3, "path": 3, "footway": 3, "cycleway": 3,
    "steps": 3, "bridleway": 3, "corridor": 3,
}
DETAILS = {"overview": (1, 7), "streets": (2, 3), "paths": (3, 0.3)}


def rank(highway):
    return RANKS.get(str(highway).removesuffix("_link"))


def feature(ident, tags, line):
    level = rank(tags.get("highway"))
    if level is None or tags.get("area") == "yes" or line.geom_type != "LineString":
        return None
    structure = "tunnel" if tags.get("tunnel") not in (None, "", "no") else "bridge" if (
        tags.get("bridge") not in (None, "", "no")
    ) else "surface"
    return dict(osm_id=str(ident), rank=level, structure=structure, name=tags.get("name") or "",
                geometry=line)


def from_xml(paths):
    nodes, ways = {}, {}
    for path in paths:
        root = ET.parse(path).getroot()
        if root.tag != "osm":
            raise ValueError(f"Expected an OpenStreetMap XML extract: {path.name}")
        for node in root.iter("node"):
            nodes[node.get("id")] = float(node.get("lon")), float(node.get("lat"))
        for way in root.iter("way"):
            tags = {tag.get("k"): tag.get("v") for tag in way.iter("tag")}
            if rank(tags.get("highway")) is not None:
                ways[way.get("id")] = (tags, [ref.get("ref") for ref in way.iter("nd")])
    for ident, (tags, refs) in ways.items():
        if len(refs) < 2 or any(ref not in nodes for ref in refs):
            continue
        row = feature(ident, tags, LineString([nodes[ref] for ref in refs]))
        if row:
            yield row


def from_overpass(bounds):
    ox.settings.cache_folder = config.RAW_DIR / "osm" / "cache"
    ox.settings.http_user_agent = "AlmatyAir/0.1 (+https://github.com/Pyrobyte06L/AlmatyAir)"
    highway = [*RANKS, *(f"{road}_link" for road, value in RANKS.items() if value < 3)]
    raw = ox.features_from_bbox(bounds, {"highway": highway}).fillna(
        {"name": "", "tunnel": "no", "bridge": "no", "area": "no"}
    )
    for index, row in raw.iterrows():
        selected = feature(index[-1], row, row.geometry)
        if selected:
            yield selected


def prepare(paths, bounds, output=BASEMAP):
    rows = list(from_xml(paths) if paths else from_overpass(bounds))
    if not rows:
        raise ValueError("No street geometry found for the basemap.")
    frame = gpd.GeoDataFrame(rows, crs=4326)
    frame = gpd.clip(frame, box(*bounds), keep_geom_type=True)
    frame = frame.explode(ignore_index=True)
    frame = frame[frame.geometry.geom_type.eq("LineString") & ~frame.geometry.is_empty].to_crs(CRS)
    if frame.empty:
        raise ValueError("No streets intersect the basemap area.")
    # Один проспект сохраняет уровень видимости по всей длине, включая участки с другим highway.
    names = frame.name.str.casefold()
    named = frame["rank"].lt(3) & names.ne("")
    frame.loc[named, "rank"] = frame.loc[named, "rank"].groupby(names[named]).transform("min")
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, suffix=".parquet", delete=False) as handle:
        path = Path(handle.name)
    try:
        frame.to_parquet(path, index=False)
        path.replace(output)
    finally:
        path.unlink(missing_ok=True)
    print(f"Basemap: {len(frame)} street segments.")


class Basemap:
    def __init__(self, frame):
        self.frame = frame
        self.index = STRtree(frame.geometry.to_list())

    def collection(self, detail, bounds):
        limit, tolerance = DETAILS[detail]
        if bounds:
            west, south, east, north = bounds
            x, y = TO_METRES.transform([west, west, east, east], [south, north, south, north])
            indices = self.index.query(box(min(x), min(y), max(x), max(y)), predicate="intersects")
            frame = self.frame.iloc[indices]
        else:
            frame = self.frame
        paths, names = {}, {}
        for row in frame[frame["rank"].le(limit)].itertuples(index=False):
            line = row.geometry.simplify(tolerance)
            lon, lat = TO_WGS84.transform(*zip(*line.coords))
            paths.setdefault((row.rank, row.structure), []).append(list(zip(lon, lat)))
            if detail != "overview" and row.rank <= 2 and row.name and line.length >= 55:
                old = names.get(row.name)
                if old is None or line.length > old[0]:
                    p = line.interpolate(0.5, normalized=True)
                    names[row.name] = line.length, TO_WGS84.transform(p.x, p.y)
        return {
            "type": "FeatureCollection",
            "labels": [{"name": name, "coordinates": coordinates} for name, (_, coordinates)
                       in sorted(names.items(), key=lambda item: -item[1][0])[:90]],
            "features": [
                {"type": "Feature", "properties": {"class": level, "structure": structure},
                 "geometry": {"type": "MultiLineString", "coordinates": lines}}
                for (level, structure), lines in sorted(
                    paths.items(), key=lambda item: ({"tunnel": 0, "surface": 1, "bridge": 2}[item[0][1]],
                                                     -item[0][0])
                )
            ],
        }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bbox", type=float, nargs=4, metavar=("WEST", "SOUTH", "EAST", "NORTH"))
    parser.add_argument("--osm", type=Path, nargs="+", help="Read street geometry from local OSM XML files.")
    args = parser.parse_args()
    south, west, north, east = config.ALMATY_BBOX
    bounds = tuple(args.bbox or (west, south, east, north))
    west, south, east, north = bounds
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        parser.error("Expected west < east and south < north.")
    prepare(args.osm, bounds)


if __name__ == "__main__":
    main()
