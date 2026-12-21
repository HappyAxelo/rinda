"""Place names for any position in the monitoring area: cell, sector and district, nearest named village, coordinates.

Two optional sources, read only if present, so a location can be given the way a field team finds it:
  * Cell outlines (GADM 4.1, level 4). GADM's licence forbids redistribution and the repository is public, so the file
    is never bundled: it is read from the user's data folder (RINDA_GADM_FILE, default
    My PhD/07_Data/Satellite_Repository/04_Geospatial_Boundaries/Source_Files/gadm4.json). Where it is missing (the
    hosted copy) answers fall back to coordinates and map squares.
  * Named villages and landmarks from OpenStreetMap (ODbL, may be redistributed with attribution) in
    config/geo/osm_places.json, written by scripts/fetch_osm_places.py.
  * Sector outlines (geoBoundaries ADM3 from NISR 2012, CC BY 4.0) in config/geo/sectors_area.geojson, written by
    scripts/make_sector_names.py. Bundled, so the hosted copy names sector and district where it has no cells.
Cell outlines are GADM's interpretation, not official NISR boundaries; answers say "GADM cell".
"""
from __future__ import annotations

import json
import math
import os
from functools import lru_cache
from pathlib import Path

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query

from engine import ROOT
from security import User, require

router = APIRouter(tags=["places"])

BBOX = (30.14, -1.97, 30.30, -1.81)          # lon0, lat0, lon1, lat1: the monitoring area with a margin
# The user's data folder sits two levels above the app (My PhD/08_Code/rinda-platform). In a container the app is at /app,
# which has no such parent: then there is no default and cells come only from RINDA_GADM_FILE.
_UP = ROOT.parents[1] if len(ROOT.parents) > 1 else None
DEFAULT_GADM = _UP / "07_Data" / "Satellite_Repository" / "04_Geospatial_Boundaries" / "Source_Files" / "gadm4.json" if _UP else None
OSM_FILE = ROOT / "config" / "geo" / "osm_places.json"
SECTOR_FILE = ROOT / "config" / "geo" / "sectors_area.geojson"
DIRS = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]


def gadm_file() -> Path:
    p = os.environ.get("RINDA_GADM_FILE", "").strip()
    return Path(p) if p else (DEFAULT_GADM or Path("/nonexistent/gadm4.json"))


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


@lru_cache(maxsize=1)
def sectors() -> list[dict]:
    if not SECTOR_FILE.exists():
        return []
    out = []
    for f in json.loads(SECTOR_FILE.read_text(encoding="utf-8")).get("features", []):
        g = f["geometry"]
        out.append({**f["properties"], "bbox": _bbox(g), "geometry": g})
    return out


def sector_at(lat: float, lon: float) -> dict | None:
    for s in sectors():
        x0, y0, x1, y1 = s["bbox"]
        if x0 <= lon <= x1 and y0 <= lat <= y1 and any(
                _in_ring(lat, lon, poly[0]) and not any(_in_ring(lat, lon, h) for h in poly[1:]) for poly in _rings(s["geometry"])):
            return s
    return None


def available() -> dict:
    return {"cells": len(cells()), "sectors": len(sectors()), "villages": len(villages()), "gadm_file_found": gadm_file().exists()}


def dms(lat: float, lon: float) -> str:
    """Degrees, minutes and seconds, as many handheld GPS units show them: 1°50'45.4"S 30°13'53.9"E."""
    def one(v: float, pos: str, neg: str) -> str:
        a = abs(v)
        d, m = int(a), int((a * 60) % 60)
        s = (a * 3600) % 60
        if round(s, 1) >= 60:
            s, m = 0.0, m + 1
        if m >= 60:
            d, m = d + 1, 0
        return f"{d}°{m:02d}'{s:04.1f}\"{pos if v >= 0 else neg}"
    return f"{one(lat, 'N', 'S')} {one(lon, 'E', 'W')}"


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


def zone_name(c: dict) -> str:
    return f"{c['cell']} ({c['sector']})"


def at_link(lat: float, lon: float, name: str | None = None, layers: str = "forecast,grid") -> str:
    """#/map link that opens the map at a position with a labelled pin."""
    q = f"#/map?layers={layers}&at={float(lat):.5f},{float(lon):.5f}"
    return q + (f"&label={quote(name[:60], safe='')}" if name else "")


def cell_link(c: dict, layers: str = "forecast,grid", highlight: list[str] | None = None) -> str:
    """#/map link that draws the cell's outline and zooms to it."""
    q = f"#/map?layers={layers}&cell={quote(zone_name(c), safe='')}"
    return q + (f"&highlight={','.join(highlight[:40])}" if highlight else "")


def describe(lat: float | None, lon: float | None, name: str | None = None) -> dict:
    """Everything a field team needs to find a position, with links that open the map there."""
    if lat is None or lon is None:
        return {}
    c = cell_at(lat, lon)
    n = near(lat, lon)
    out = {"lat": round(float(lat), 5), "lon": round(float(lon), 5), "coordinates": f"{float(lat):.5f}, {float(lon):.5f}",
           "map_link": at_link(lat, lon, name or f"{float(lat):.5f}, {float(lon):.5f}")}
    out["dms"] = dms(lat, lon)
    if c:
        out |= {"cell": c["cell"], "sector": c["sector"], "district": c["district"], "where": label(c), "cell_link": cell_link(c)}
    else:
        s = sector_at(lat, lon)
        if s:
            out |= {"sector": s["sector"], "district": s["district"],
                    "where": f"{s['sector']} sector" + (f", {s['district']} district" if s["district"] else "")}
    if n:
        out["near"] = n["text"]
    return out


def cell_by_name(name: str) -> dict | None:
    q = name.strip().lower()
    return next((c for c in cells() if zone_name(c).lower() == q), None) or \
        next((c for c in cells() if c["cell"] and c["cell"].lower() == q.split(" (")[0]), None)


@router.get("/places/at")
def place_at(lat: float = Query(..., ge=-3.0, le=-1.0), lon: float = Query(..., ge=28.8, le=31.0),
             u: User = Depends(require("read:forecast"))):
    """How to name and reach one position: cell or sector, nearest named landmark, coordinates in two formats."""
    d = describe(lat, lon)
    d["source"] = ("Cell: GADM 4.1 (not official NISR boundaries)." if d.get("cell") else
                   "Sector: geoBoundaries from NISR, 2012." if d.get("sector") else "Outside the named sectors.") + \
        (" Landmark: OpenStreetMap." if d.get("near") else "")
    return d


@router.get("/places/cell")
def get_cell(name: str, u: User = Depends(require("read:forecast"))):
    """One cell's outline for the map (GADM 4.1, read from this computer's data folder; not bundled)."""
    c = cell_by_name(name)
    if not c:
        raise HTTPException(404, f"No cell named {name[:60]} is loaded on this installation.")
    return {"type": "Feature", "geometry": c["geometry"],
            "properties": {"name": zone_name(c), "where": label(c), "centre": c["centre"], "source": "GADM 4.1 (not official NISR boundaries)"}}


def find(name: str) -> list[dict]:
    """Cells, sectors and villages whose name matches (case-insensitive, start of word)."""
    q = name.strip().lower()
    if not q:
        return []
    hits = []
    for c in cells():
        if c["cell"] and c["cell"].lower().startswith(q):
            hits.append({"type": "cell", "name": c["cell"], "where": label(c), "lat": c["centre"][0], "lon": c["centre"][1], "link": cell_link(c)})
    sectors = {}
    for c in cells():
        if c["sector"] and c["sector"].lower().startswith(q):
            sectors.setdefault(c["sector"], c)
    for s, c in sectors.items():
        cs = [x["cell"] for x in cells() if x["sector"] == s]
        hits.append({"type": "sector", "name": s, "district": c["district"], "cells": cs})
    for v in villages():
        if v["name"].lower().startswith(q) or f" {q}" in v["name"].lower():
            d = describe(v["lat"], v["lon"], v["name"])
            hits.append({"type": v.get("kind") or "place", "name": v["name"], **{k: d.get(k) for k in ("where", "lat", "lon")}, "link": d["map_link"]})
    return hits[:15]
