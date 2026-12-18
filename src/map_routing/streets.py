"""Подготовка локальных графов улиц из OpenStreetMap."""

import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory

import osmnx as ox

from src import config
from src.collectors.osm import CRS
from src.map_routing.release import DIRECTORY

PROFILES = {"walk": "walk", "run": "walk", "bike": "bike"}
BLOCKED = {"no", "private", "use_sidepath", "dismount"}
ROAD_TYPES = {
    "residential", "unclassified", "service", "living_street", "tertiary", "secondary", "primary",
    "tertiary_link", "secondary_link", "primary_link", "track", "path", "cycleway", "footway",
    "pedestrian", "steps", "bridleway", "corridor",
}


def permitted(tags, mode):
    highway = tags.get("highway")
    if highway not in ROAD_TYPES or tags.get("area") == "yes":
        return False
    key = "foot" if mode == "walk" else "bicycle"
    access = tags.get(key, tags.get("access", "yes"))
    if access in BLOCKED or tags.get("service") == "emergency_access":
        return False
    if mode == "bike" and highway in {"steps", "footway", "pedestrian", "corridor", "bridleway"}:
        return tags.get("bicycle") in {"yes", "designated", "permissive"} and highway != "steps"
    if mode == "walk" and highway == "cycleway":
        return tags.get("foot") in {"yes", "designated", "permissive"}
    return True


def xml_graph(paths, mode, bbox):
    # Фрагменты API пересекаются. Сохраняем все узлы нужных линий и последние версии.
    nodes, ways = {}, {}
    for path in paths:
        root = ET.parse(path).getroot()
        if root.tag != "osm":
            raise ValueError(f"Expected an OpenStreetMap XML extract: {path.name}")
        for node in root.findall("node"):
            nodes[node.get("id")] = node
        for way in root.findall("way"):
            ways[way.get("id")] = way
    result = ET.Element("osm", {"version": "0.6", "generator": "AlmatyAir"})
    result.extend(nodes.values())
    for way in ways.values():
        tags = {tag.get("k"): tag.get("v") for tag in way.findall("tag")}
        if not permitted(tags, mode):
            continue
        refs = [ref.get("ref") for ref in way.findall("nd")]
        if len(refs) < 2 or any(ref not in nodes for ref in refs):
            continue
        # Для пеших дорог автомобильная односторонность неприменима.
        direction = tags.get("oneway:foot", "no") if mode == "walk" else tags.get("oneway:bicycle")
        if direction is not None:
            for tag in list(way.findall("tag")):
                if tag.get("k") == "oneway" or (tag.get("k") == "junction" and direction == "no"):
                    way.remove(tag)
            ET.SubElement(way, "tag", {"k": "oneway", "v": direction})
        result.append(way)
    with TemporaryDirectory() as folder:
        path = Path(folder) / "network.osm"
        ET.ElementTree(result).write(path, encoding="utf-8", xml_declaration=True)
        graph = ox.graph_from_xml(path, simplify=False, retain_all=True)
    graph = ox.truncate.truncate_graph_bbox(graph, bbox)
    graph.remove_nodes_from(list(node for node, degree in graph.degree() if degree == 0))
    return ox.simplification.simplify_graph(graph)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bbox", type=float, nargs=4, metavar=("WEST", "SOUTH", "EAST", "NORTH"))
    parser.add_argument("--osm", type=Path, nargs="+", help="Use local OpenStreetMap XML files.")
    args = parser.parse_args()
    south, west, north, east = config.ALMATY_BBOX
    bbox = tuple(args.bbox or (west, south, east, north))
    west, south, east, north = bbox
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        parser.error("Expected west < east and south < north.")
    ox.settings.cache_folder = config.RAW_DIR / "osm" / "cache"
    ox.settings.http_user_agent = "AlmatyAir/0.1 (+https://github.com/Pyrobyte06L/AlmatyAir)"
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    for mode in ("walk", "bike"):
        graph = xml_graph(args.osm, mode, bbox) if args.osm else ox.graph_from_bbox(
            bbox, network_type=mode, retain_all=True
        )
        if graph.number_of_edges() == 0:
            raise ValueError(f"No {mode} streets within the requested area.")
        graph = ox.project_graph(graph, to_crs=CRS)
        path = DIRECTORY / f"{mode}.graphml"
        temporary = path.with_suffix(".tmp")
        try:
            ox.save_graphml(graph, temporary)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        print(f"{mode}: {len(graph)} nodes, {graph.number_of_edges()} edges")
    metadata = DIRECTORY / "routing_bounds.json"
    temporary = metadata.with_suffix(".tmp")
    temporary.write_text(json.dumps(bbox))
    temporary.replace(metadata)


if __name__ == "__main__":
    main()
