"""Zone risk: which parts of the pilot area face the highest chance of new water, and why.

A zone is an administrative cell when NISR cell outlines are loaded (config/geo), otherwise a fixed square of the
monitoring area (2 km by default, RINDA_ZONE_KM), named by column letter from the west and row number from the north,
like a map grid ("Square C4"). Squares are stable from day to day, so a team can be sent to "C4" without a cell map.

How zones are ranked (stated in every answer, so the ranking can be checked):
  expected new-water points = the sum of the 7- or 14-day site-forecast probabilities of the zone's monitoring points,
  i.e. how many of its points the model expects to turn wet. Ties are broken by the daily outlook's places in the zone.

Why a zone ranks high comes from the model itself: per-feature contributions (TreeSHAP, log-odds) of its highest
points, summed by feature family and turned into plain sentences. Facts from records (daily-outlook places, field
findings) are listed beside them and never mixed into the score. Nothing here is a breeding-site claim.
"""
from __future__ import annotations

import math
import os
import threading
from collections import defaultdict
from functools import lru_cache

import numpy as np
from fastapi import APIRouter, Depends, Query

import geo as G
import places as P
import rules as R
import surveillance as SV
from data import store
from db import tx
from engine import ENGINE, family_of
from security import User, require

router = APIRouter(tags=["zones"])
ZONE_KM = float(os.environ.get("RINDA_ZONE_KM", "2"))
TOP_POINTS = 3          # points per zone whose model drivers explain the zone
_CACHE: dict = {}
_LOCK = threading.Lock()
_COMPUTE = threading.Lock()   # held while model contributions are computed

# What a feature family pushing the forecast UP means, in words field staff use.
WHY = {
    "Site water history": "these points have held water often in past radar passes",
    "Site water history, same orbit": "recent passes on the same satellite track saw water at or near these points",
    "Radar surface state": "the latest radar pass shows a wet or saturated surface",
    "Rainfall and soil moisture": "recent rain and wet soils",
    "Rainfall forecast": "rain forecast for the days ahead",
    "Terrain and land cover": "low-lying ground and land cover where water collects",
    "Optical (Sentinel-2)": "Sentinel-2 imagery shows conditions that go with pooling (vegetation and water indices)",
    "Orbit geometry": "the satellite's viewing geometry for the target pass",
    "Temperature": "recent temperatures",
    "Humidity": "recent humidity",
    "Acquisition quality": "how much usable radar data the last pass had",
    "Season": "the time of year",
    "Other": "other inputs",
}


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()
    _zone_cached.cache_clear()


# ------------------------------------------------------------------ zone geometry
def _grid() -> dict:
    s = store().sites
    lat0, lon0 = float(s.latitude.max()), float(s.longitude.min())        # north-west corner
    dlat = ZONE_KM / 111.32
    dlon = ZONE_KM / (111.32 * math.cos(math.radians(float(s.latitude.mean()))))
    return {"lat0": lat0, "lon0": lon0, "dlat": dlat, "dlon": dlon}


def _col(i: int) -> str:
    return chr(65 + i) if i < 26 else chr(64 + i // 26) + chr(65 + i % 26)


def _mode() -> str:
    """cells (GADM cells via places.py), config (NISR cells in config/geo) or squares. RINDA_ZONES=squares forces squares."""
    if os.environ.get("RINDA_ZONES", "").strip().lower() == "squares":
        return "squares"
    if P.cells():
        return "cells"
    return "config" if G.boundaries()["cells"] else "squares"


def _square(lat: float, lon: float) -> str:
    g = _grid()
    c = max(int((lon - g["lon0"]) // g["dlon"]), 0)
    r = max(int((g["lat0"] - lat) // g["dlat"]), 0)
    return f"{_col(c)}{r + 1}"


@lru_cache(maxsize=4096)
def _zone_cached(lat: float, lon: float, mode: str) -> str:
    if mode == "cells":
        c = P.cell_at(lat, lon)
        if c:
            return f"{c['cell']} ({c['sector']})"
    elif mode == "config":
        cell = G.area_of(lat, lon)["cell"]
        if cell:
            return cell
    return _square(lat, lon)


def zone_of(lat: float | None, lon: float | None) -> str | None:
    if lat is None or lon is None:
        return None
    return _zone_cached(round(float(lat), 6), round(float(lon), 6), _mode())


def zone_kind() -> str:
    return {"cells": "cell", "config": "cell"}.get(_mode(), f"{ZONE_KM:g} km square")


def zone_centre(z: str) -> tuple[float, float] | None:
    if _mode() == "cells":
        for c in P.cells():
            if f"{c['cell']} ({c['sector']})" == z:
                return c["centre"]
    if not z[:1].isalpha() or not z[-1:].isdigit() or " " in z:
        return None
    g = _grid()
    letters = "".join(ch for ch in z if ch.isalpha())
    n = int("".join(ch for ch in z if ch.isdigit()))
    c = ord(letters[-1]) - 65 + (26 * (ord(letters[0]) - 64) if len(letters) > 1 else 0)
    return (round(g["lat0"] - (n - 0.5) * g["dlat"], 5), round(g["lon0"] + (c + 0.5) * g["dlon"], 5))


# ------------------------------------------------------------------ model drivers
def _contributions(h: int, d: str, ids: list[str]) -> dict:
    """Per-site family contributions (log-odds) at one issue date, for the named sites only.

    TreeSHAP over every point takes about a minute of processor time at 7 days, so only the points that explain a
    returned zone are computed. Each is kept per issue and model. One request computes at a time, so requests that
    arrive together wait for the first result instead of repeating the work."""
    m = ENGINE.models.get(h)
    tbl = ENGINE.tables.get(h)
    key = (h, d, getattr(m, "fingerprint", None))
    with _COMPUTE:
        with _LOCK:
            done = _CACHE.setdefault(key, {})
        missing = set(ids) - done.keys()
        if missing and m is not None and tbl is not None:
            X = tbl.at_date(d) if hasattr(tbl, "at_date") else tbl[tbl.date == d]
            X = X[X.site_id.astype(str).isin(missing)].reset_index(drop=True)
            if len(X):
                C = np.asarray(m.contributions(X))[:, :-1]
                fams = [family_of(c) for c in m.fcols]
                uniq = sorted(set(fams))
                idx = {f: [i for i, x in enumerate(fams) if x == f] for f in uniq}
                for row, sid in zip(C, X.site_id.astype(str)):
                    done[sid] = {f: float(row[idx[f]].sum()) for f in uniq}
        return {s: done[s] for s in ids if s in done}


def _reasons(fam_sum: dict) -> tuple[list[dict], list[str]]:
    pos = {k: v for k, v in fam_sum.items() if v > 0}
    total = sum(pos.values()) or 1.0
    top = sorted(pos.items(), key=lambda kv: -kv[1])[:3]
    drivers = [{"family": k, "share_of_upward_push": round(v / total, 2), "log_odds": round(v, 2)} for k, v in top]
    neg = sorted(((k, v) for k, v in fam_sum.items() if v < 0), key=lambda kv: kv[1])[:1]
    text = [f"{WHY.get(k, k)} ({round(100 * v / total)}% of what raises the forecast)" for k, v in top]
    if neg:
        text.append(f"pulling the forecast down: {neg[0][0].lower()} inputs")
    return drivers, text


# ------------------------------------------------------------------ field evidence by zone
def _field_by_zone() -> dict:
    idx = SV.field_index()
    s = store().sites.set_index("site_id")
    with tx() as c:
        habs = {r["code"]: (r["lat"], r["lon"]) for r in c.execute("SELECT code, lat, lon FROM habitats")}
    out: dict = defaultdict(lambda: {"larvae_confirmed": 0, "water_verified": 0, "authorised": 0, "demo_records": 0})
    for sid, rec in idx["by"].items():
        if sid in s.index:
            lat, lon = float(s.loc[sid].latitude), float(s.loc[sid].longitude)
        elif sid in habs:
            lat, lon = habs[sid]
        else:
            continue
        z = zone_of(lat, lon)
        t = SV.tier(rec)
        if t == "entomologically_confirmed":
            out[z]["larvae_confirmed"] += 1
        elif t == "field_verified":
            out[z]["water_verified"] += 1
        elif t == "treatment_authorised":
            out[z]["authorised"] += 1
        if any(o.get("demo") for o in rec["obs"]):
            out[z]["demo_records"] += 1
    return out


# ------------------------------------------------------------------ ranking
def ranking(u: User, h: int = 7, limit: int = 8, in_sector_only: bool = False, zone: str | None = None) -> dict:
    h = 14 if h == 14 else 7
    st = store()
    d, f = st.forecast(h, None)
    meta = R.forecast_meta(h, d)
    sa = G.site_areas()
    zones: dict = defaultdict(lambda: {"points": []})
    for r in f.itertuples():
        a = sa.get(r.site_id, {})
        if in_sector_only and not a.get("in_sector"):
            continue
        z = zone_of(float(r.latitude), float(r.longitude))
        cat = R.category(r.conformal_decision, r.probability)
        zones[z]["points"].append({"id": r.site_id, "p": float(r.probability), "category": cat, "in_sector": bool(a.get("in_sector")),
                                   "water_freq": None if r.water_freq != r.water_freq else float(r.water_freq),
                                   "lat": float(r.latitude), "lon": float(r.longitude)})
    g = SV.map_grid20(u)
    places = defaultdict(list)
    if g.get("available"):
        for ft in g["candidates"]["features"]:
            p = ft["properties"]
            if in_sector_only and not p.get("in_sector"):
                continue
            places[zone_of(p["lat"], p["lon"])].append(p)
    field = _field_by_zone()
    rows = []
    for z, v in zones.items():
        pts = sorted(v["points"], key=lambda x: -x["p"])
        top = pts[:TOP_POINTS]
        pl = sorted(places.get(z, []), key=lambda p: -p["p_max"])
        fz = field.get(z) or {}
        high = [x for x in pts if x["category"] == "high"]
        unclassified = [x for x in pts if x["category"] == "insufficient"]
        facts = []
        if high:
            facts.append(f"{len(high)} of its {len(pts)} dry monitoring points {'shows' if len(high) == 1 else 'show'} a new-water signal (highest {round(100 * high[0]['p'])}%).")
        else:
            facts.append(f"None of its {len(pts)} dry monitoring points reaches the alert line; the highest is {round(100 * pts[0]['p'])}%.")
        wf = [x["water_freq"] for x in pts if x["water_freq"] is not None]
        if wf:
            facts.append(f"Its points were wet on {round(100 * sum(wf) / len(wf))}% of past radar passes on average.")
        if pl:
            inland = sum(1 for p in pl if p["zone"] != "lake shore")
            facts.append(f"The daily outlook issued {g['issue_date']} has {len(pl)} place(s) here ({inland} inland), "
                         f"up to {round(100 * pl[0]['p_max'])}% chance, peak around {pl[0]['peak_date']}.")
        if fz.get("larvae_confirmed"):
            facts.append(f"Anopheles larvae were confirmed by dipping at {fz['larvae_confirmed']} habitat(s) in this zone"
                         + (" (includes demonstration records)." if fz.get("demo_records") else "."))
        elif fz.get("water_verified"):
            facts.append(f"Field teams verified water at {fz['water_verified']} place(s) here, without confirmed larvae.")
        tp = (high or pts)[:3] if high else pts[:2]
        where = [f"{x['id']} ({_spot(x['lat'], x['lon'])})" for x in tp]
        action = (f"Send a team to {'; '.join(where)} before {meta['target_date']}: check for standing water and dip for larvae where water is found."
                  if high else f"No alert here. Include {'; '.join(where)} in routine rounds.")
        if pl and any(p["zone"] != "lake shore" for p in pl[:3]):
            action += " Inland outlook places are leads to check on foot (satellite water inland is unconfirmed)."
        rows.append({
            "zone": z, "kind": zone_kind(), "centre": zone_centre(z), "where": _zone_where(z, pts),
            "expected_new_water_points": round(sum(x["p"] for x in pts), 2), "points": len(pts), "points_with_signal": len(high),
            "points_unclassified": len(unclassified), "top_points": [{"id": x["id"], "probability": round(x["p"], 3), "category": x["category"], **P.describe(x["lat"], x["lon"], x["id"])} for x in top],
            "outlook_top_places": [{"id": p["id"], "chance_max": round(p["p_max"], 3), "peak_date": p["peak_date"], "area_m2": p["area_m2"],
                                    "zone": p["zone"], **P.describe(p["lat"], p["lon"], p["id"])} for p in pl[:3]],
            "outlook_places": len(pl), "outlook_max_chance": round(pl[0]["p_max"], 3) if pl else None,
            "outlook_area_ha": round(sum(p["area_m2"] for p in pl) / 1e4, 2) if pl else 0,
            "field": dict(fz) if fz else None, "why_model": [], "drivers": [], "facts": facts, "action": action,
            "link": _zone_link(z, h, d, pts),
            "outlook_link": f"#/map?layers=grid&highlight={','.join(p['id'] for p in pl[:25])}" if pl else None,
        })
    rows.sort(key=lambda r: (-r["expected_new_water_points"], -r["outlook_places"]))
    for i, r in enumerate(rows):
        r["rank"] = i + 1
    total = len(rows)
    if zone:
        q = zone.strip().lower()
        exact = [r for r in rows if r["zone"].lower() == q]
        rows = exact or [r for r in rows if r["zone"].lower().startswith(q) or (r.get("where") or "").lower().startswith(q)]
    lim = max(1, min(int(limit or 8), 30))
    rows = rows[:lim]
    # reasons only for the zones returned: the ranking itself does not need them
    contrib = _contributions(h, d, [str(x["id"]) for r in rows for x in r["top_points"]])
    for r in rows:
        fam: dict = defaultdict(float)
        for x in r["top_points"]:
            for k, c in (contrib.get(str(x["id"])) or {}).items():
                fam[k] += c
        r["drivers"], r["why_model"] = _reasons(fam)
    return {
        "horizon_days": h, "issue_date": d, "target_date": meta["target_date"], "age_days": meta["age_days"],
        "state": "Forecast stale" if meta["status"] == "stale" else "Research-only forecast",
        "scope": ("monitoring points and outlook places inside Gikomero Sector only" if in_sector_only else
                  "the whole monitoring area, inside and around Gikomero Sector"),
        "zone_kind": zone_kind(), "zones_total": total if not zone else None,
        "how_ranked": "Zones are ranked by expected new-water points: the sum of the site-forecast probabilities of the zone's monitoring points, "
                      "that is how many of them the model expects to turn wet by the target date. Reasons come from the model's own per-input "
                      "contributions at the zone's highest points; outlook places and field findings are listed as facts and do not change the rank.",
        "zone_note": ("Zones are administrative cells, named 'Cell (Sector)'. Outlines are GADM 4.1, not official NISR boundaries." if _mode() == "cells" else
                      "Zones are administrative cells." if _mode() == "config" else
                      f"Cell boundaries are not loaded, so zones are {ZONE_KM:g} km squares of the monitoring area: letter = column from the west, "
                      "number = row from the north (A1 is the north-west corner)."),
        "points_note": "Only monitoring points that were dry on the issue date are forecast; points already holding water are not counted.",
        "zones": rows,
        "caution": "A high-risk zone is a place to inspect first. New water is not breeding: larvae must be found by dipping, and treatment needs "
                   "a suitability assessment and a supervisor's authorisation.",
    }


def _spot(lat: float, lon: float) -> str:
    d = P.describe(lat, lon)
    return ", ".join(x for x in (d.get("cell") and f"{d['cell']} cell", d["coordinates"], d.get("near")) if x)


def _zone_where(z: str, pts: list[dict]) -> str | None:
    if _mode() == "cells" and pts:
        return P.describe(pts[0]["lat"], pts[0]["lon"]).get("where")
    return None


def _zone_link(z: str, h: int, d: str, pts: list[dict]) -> str:
    """Opens the map on the zone: the cell outline with its points ringed, or (squares) the points themselves."""
    if _mode() == "cells" and pts:
        c = P.cell_at(pts[0]["lat"], pts[0]["lon"])
        if c:
            return P.cell_link(c, highlight=[x["id"] for x in pts[:10]]) + f"&h={h}&date={d}"
    return SV_link(h, d, [x["id"] for x in pts[:10]], pts[0]["id"] if pts else None)


def SV_link(h: int, d: str, ids: list[str], focus: str | None) -> str:
    from assistant import map_link
    return map_link("forecast", h=h, date=d, focus=focus, highlight=",".join(ids[:40]) or None)


@router.get("/zones/risk")
def zone_risk(h: int = Query(7), limit: int = Query(8, ge=1, le=30), in_sector_only: bool = False, zone: str | None = None,
              u: User = Depends(require("read:forecast"))):
    return ranking(u, h, limit, in_sector_only, zone)
