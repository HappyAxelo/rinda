"""Named villages and landmarks around Gikomero from OpenStreetMap, for place names in RINDA's answers (server/places.py).

    python scripts/fetch_osm_places.py              # queries the Overpass API (public servers are often busy: retries)
    python scripts/fetch_osm_places.py saved.json   # converts an Overpass JSON reply saved earlier

Writes config/geo/osm_places.json. OpenStreetMap data is ODbL: it may be redistributed with the attribution kept in the file.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "config" / "geo" / "osm_places.json"
BBOX = "-1.97,30.14,-1.81,30.30"
QUERY = f"""[out:json][timeout:90];(
node["place"~"village|hamlet|isolated_dwelling|locality|neighbourhood|suburb|town"]({BBOX});
node["amenity"~"school|clinic|hospital|place_of_worship|marketplace"]["name"]({BBOX});
node["natural"="water"]["name"]({BBOX});way["natural"="water"]["name"]({BBOX}););out center tags;"""
SERVERS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]


def fetch() -> dict:
    data = urllib.parse.urlencode({"data": QUERY}).encode()
    for wait in (0, 30, 90, 240):
        time.sleep(wait)
        for url in SERVERS:
            try:
                req = urllib.request.Request(url, data=data, headers={"User-Agent": "rinda-gazetteer/1.0"})
                with urllib.request.urlopen(req, timeout=150) as r:
                    return json.loads(r.read().decode("utf-8"))
            except Exception as e:  # noqa: BLE001  busy public servers: try the next, then wait
                print(f"{url}: {type(e).__name__} {str(e)[:80]}", file=sys.stderr)
    raise SystemExit("Overpass did not answer; try again later.")


def convert(j: dict) -> dict:
    places, seen = [], set()
    for e in j.get("elements", []):
        t = e.get("tags", {})
        name = t.get("name") or t.get("name:rw") or t.get("name:en")
        lat, lon = e.get("lat") or (e.get("center") or {}).get("lat"), e.get("lon") or (e.get("center") or {}).get("lon")
        if not name or lat is None:
            continue
        kind = t.get("place") or t.get("amenity") or ("water" if t.get("natural") == "water" else "place")
        key = (name.lower(), round(lat, 3), round(lon, 3))
        if key in seen:
            continue
        seen.add(key)
        places.append({"name": name, "kind": kind, "lat": round(lat, 6), "lon": round(lon, 6), "osm": f"{e['type']}/{e['id']}"})
    places.sort(key=lambda p: (p["kind"], p["name"]))
    return {"source": "OpenStreetMap contributors, via the Overpass API", "licence": "ODbL 1.0 (openstreetmap.org/copyright)",
            "retrieved_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "bbox": BBOX, "places": places}


if __name__ == "__main__":
    j = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")) if len(sys.argv) > 1 else fetch()
    out = convert(j)
    OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    kinds = {}
    for p in out["places"]:
        kinds[p["kind"]] = kinds.get(p["kind"], 0) + 1
    print(f"{len(out['places'])} places -> {OUT}  {kinds}")
