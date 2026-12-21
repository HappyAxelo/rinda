"""Sector outlines around Gikomero, so every position can be named down to sector and district on any installation.

    python scripts/make_sector_names.py [gb_adm3.geojson] [gadm4.json]

Writes config/geo/sectors_area.geojson: the geoBoundaries gbOpen RWA ADM3 sectors (from NISR, 2012, CC BY 4.0) that
overlap the monitoring area, coordinates rounded to 5 decimals (about 1 m). Unlike GADM, this licence allows the file
to be published, so the hosted copy can name sectors although it has no cell outlines. District names come from
GADM's sector-to-district table when that file is present (names only, no GADM geometry is written).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT.parents[1] / "07_Data" / "Satellite_Repository" / "04_Geospatial_Boundaries" / "Source_Files"
OUT = ROOT / "config" / "geo" / "sectors_area.geojson"
BBOX = (30.14, -1.97, 30.30, -1.81)          # lon0, lat0, lon1, lat1, as in server/places.py


def _rings(g: dict) -> list:
    return [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]


def _round(g: dict) -> dict:
    def r(ring):
        out = [[round(x, 5), round(y, 5)] for x, y in ring]
        return [p for i, p in enumerate(out) if i == 0 or p != out[i - 1]]
    polys = [[r(ring) for ring in poly] for poly in _rings(g)]
    return {"type": "Polygon", "coordinates": polys[0]} if g["type"] == "Polygon" else {"type": "MultiPolygon", "coordinates": polys}


def _bbox(g: dict) -> tuple:
    xs = [p[0] for poly in _rings(g) for ring in poly for p in ring]
    ys = [p[1] for poly in _rings(g) for ring in poly for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def main(gb: Path, gadm: Path) -> None:
    districts: dict[str, set] = {}
    if gadm.exists():
        for f in json.loads(gadm.read_text(encoding="utf-8"))["features"]:
            x0, y0, x1, y1 = _bbox(f["geometry"])
            if not (x1 < BBOX[0] - .1 or x0 > BBOX[2] + .1 or y1 < BBOX[1] - .1 or y0 > BBOX[3] + .1):
                districts.setdefault(f["properties"]["NAME_3"].lower(), set()).add(f["properties"]["NAME_2"])
    feats = []
    for f in json.loads(gb.read_text(encoding="utf-8"))["features"]:
        x0, y0, x1, y1 = _bbox(f["geometry"])
        if x1 < BBOX[0] or x0 > BBOX[2] or y1 < BBOX[1] or y0 > BBOX[3]:
            continue
        name = f["properties"]["shapeName"]
        ds = sorted(districts.get(name.lower(), ()))
        feats.append({"type": "Feature", "geometry": _round(f["geometry"]),
                      "properties": {"sector": name, "district": ds[0] if len(ds) == 1 else None}})
    feats.sort(key=lambda f: f["properties"]["sector"])
    OUT.write_text(json.dumps({
        "type": "FeatureCollection",
        "source": "geoBoundaries gbOpen RWA ADM3 (NISR, 2012); districts named from GADM 4.1 attributes",
        "licence": "CC BY 4.0. Attribution: geoBoundaries (www.geoboundaries.org), National Institute of Statistics of Rwanda.",
        "note": "Administrative boundaries as of 2012; confirm current boundaries with NISR before official use.",
        "features": feats}, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(feats)} sectors, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    a = sys.argv[1:]
    main(Path(a[0]) if a else SRC / "gb_adm3.geojson", Path(a[1]) if len(a) > 1 else SRC / "gadm4.json")
