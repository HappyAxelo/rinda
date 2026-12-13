"""Place names for any position in the monitoring area: cell, sector and district, nearest named village, coordinates.

Two optional sources, read only if present, so a location can be given the way a field team finds it:
  * Cell outlines (GADM 4.1, level 4). GADM's licence forbids redistribution and the repository is public, so the file
    is never bundled: it is read from the user's data folder (RINDA_GADM_FILE, default
    My PhD/07_Data/Satellite_Repository/04_Geospatial_Boundaries/Source_Files/gadm4.json). Where it is missing (the
    hosted copy) answers fall back to coordinates and map squares.
  * Named villages and landmarks from OpenStreetMap (ODbL, may be redistributed with attribution) in
    config/geo/osm_places.json, written by scripts/fetch_osm_places.py.
Cell outlines are GADM's interpretation, not official NISR boundaries; answers say "GADM cell".
"""
from __future__ import annotations

import json
import math
import os
from functools import lru_cache
from pathlib import Path

from engine import ROOT

BBOX = (30.14, -1.97, 30.30, -1.81)          # lon0, lat0, lon1, lat1: the monitoring area with a margin
DEFAULT_GADM = ROOT.parents[1] / "07_Data" / "Satellite_Repository" / "04_Geospatial_Boundaries" / "Source_Files" / "gadm4.json"
OSM_FILE = ROOT / "config" / "geo" / "osm_places.json"
DIRS = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]


def gadm_file() -> Path:
    p = os.environ.get("RINDA_GADM_FILE", "").strip()
    return Path(p) if p else DEFAULT_GADM


def _rings(g: dict) -> list:
    return [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"] if g["type"] == "MultiPolygon" else []


def _bbox(g: dict) -> tuple:
    xs, ys = [], []
    for poly in _rings(g):
        for x, y in poly[0]:
            xs.append(x)
            ys.append(y)
    return min(xs), min(ys), max(xs), max(ys)


def _in_ring(lat: float, lon: float, ring: list) -> bool:
    inside, j = False, len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][:2]
        xj, yj = ring[j][:2]
        if ((yi > lat) != (yj > lat)) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _centroid(g: dict) -> tuple[float, float]:
    ring = max((p[0] for p in _rings(g)), key=len)
    return (round(sum(y for _, y in ring) / len(ring), 5), round(sum(x for x, _ in ring) / len(ring), 5))


@lru_cache(maxsize=1)
def cells() -> list[dict]:
    p = gadm_file()
    if not p.exists():
        return []
    out = []
    for f in json.loads(p.read_text(encoding="utf-8")).get("features", []):
        g = f.get("geometry") or {}
        if g.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        x0, y0, x1, y1 = _bbox(g)
        if x1 < BBOX[0] or x0 > BBOX[2] or y1 < BBOX[1] or y0 > BBOX[3]:
            continue
        pr = f["properties"]
        out.append({"cell": _tidy(pr.get("NAME_4")), "sector": _tidy(pr.get("NAME_3")), "district": _tidy(pr.get("NAME_2")),
                    "bbox": (x0, y0, x1, y1), "geometry": g, "centre": _centroid(g)})
    return out


def _tidy(n: str | None) -> str | None:
    if not n:
        return n
    return n.replace("KabugaIi", "Kabuga II").replace("KabugaI", "Kabuga I")


@lru_cache(maxsize=1)
def villages() -> list[dict]:
    if not OSM_FILE.exists():
        return []
    return json.loads(OSM_FILE.read_text(encoding="utf-8")).get("places", [])


def available() -> dict:
    return {"cells": len(cells()), "villages": len(villages()), "gadm_file_found": gadm_file().exists()}


def cell_at(lat: float, lon: float) -> dict | None:
    for c in cells():
        x0, y0, x1, y1 = c["bbox"]
        if not (x0 <= lon <= x1 and y0 <= lat <= y1):
            continue
        for poly in _rings(c["geometry"]):
            if _in_ring(lat, lon, poly[0]) and not any(_in_ring(lat, lon, h) for h in poly[1:]):
                return c
    return None


def _dist_bearing(lat1, lon1, lat2, lon2) -> tuple[float, str]:
    dy = (lat2 - lat1) * 111320.0
    dx = (lon2 - lon1) * 111320.0 * math.cos(math.radians(lat1))
    ang = (math.degrees(math.atan2(dx, dy)) + 360) % 360
    return math.hypot(dx, dy), DIRS[int((ang + 22.5) // 45) % 8]


def near(lat: float, lon: float, max_m: float = 3000) -> dict | None:
    """Nearest named village or landmark, as 'about 600 m south-east of X' (direction from the village to the point)."""
    best = None
    for v in villages():
        d, b = _dist_bearing(v["lat"], v["lon"], lat, lon)
        if d <= max_m and (best is None or d < best[0]):
            best = (d, b, v)
    if not best:
        return None
    d, b, v = best
    dist = f"{int(round(d, -1))} m" if d < 1000 else f"{d / 1000:.1f} km"
    return {"name": v["name"], "kind": v.get("kind"), "distance_m": int(d),
            "text": f"at {v['name']}" if d < 150 else f"about {dist} {b} of {v['name']}"}


def label(c: dict | None) -> str | None:
    return f"{c['cell']} cell, {c['sector']} sector, {c['district']} district" if c else None


def describe(lat: float | None, lon: float | None) -> dict:
    """Everything a field team needs to find a position."""
    if lat is None or lon is None:
        return {}
    c = cell_at(lat, lon)
    n = near(lat, lon)
    out = {"lat": round(float(lat), 5), "lon": round(float(lon), 5), "coordinates": f"{float(lat):.5f}, {float(lon):.5f}"}
    if c:
        out |= {"cell": c["cell"], "sector": c["sector"], "district": c["district"], "where": label(c)}
    if n:
        out["near"] = n["text"]
    return out


def find(name: str) -> list[dict]:
    """Cells, sectors and villages whose name matches (case-insensitive, start of word)."""
    q = name.strip().lower()
    if not q:
        return []
    hits = []
    for c in cells():
        if c["cell"] and c["cell"].lower().startswith(q):
            hits.append({"type": "cell", "name": c["cell"], "where": label(c), "lat": c["centre"][0], "lon": c["centre"][1]})
    sectors = {}
    for c in cells():
        if c["sector"] and c["sector"].lower().startswith(q):
            sectors.setdefault(c["sector"], c)
    for s, c in sectors.items():
        cs = [x["cell"] for x in cells() if x["sector"] == s]
        hits.append({"type": "sector", "name": s, "district": c["district"], "cells": cs})
    for v in villages():
        if v["name"].lower().startswith(q) or f" {q}" in v["name"].lower():
            d = describe(v["lat"], v["lon"])
            hits.append({"type": v.get("kind") or "place", "name": v["name"], **{k: d.get(k) for k in ("where", "lat", "lon")}})
    return hits[:15]
