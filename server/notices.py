"""System notices for administrators: what limits accuracy now, and what is needed to improve it.

Each notice is computed from the installation's own state every time (model audit, missing forecast inputs, model age,
field records, place names, service settings), so a notice disappears when its cause is fixed. Shown on
Administration > Users and system and counted in the administrator's "Action required" list. The scientific audit of the
served model lives here rather than as a banner on every forecast page.

Kinds: "action" (someone must do something for accuracy), "warning" (a limitation users should know), "info".
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from fastapi import APIRouter, Depends

import places
import surveillance as SV
from db import tx
from engine import ENGINE, ROOT
from security import User, require

router = APIRouter(tags=["admin"])
INPUT_NAMES = {"chirps": "CHIRPS satellite rainfall", "era5land": "ERA5-Land soil moisture and rain", "site_memory": "site water history",
               "sentinel2": "Sentinel-2 optical", "nwp_forecast": "numerical rain forecast", "sar_base": "Sentinel-1 radar"}


def _n(kind, key, title, text, need, link=None) -> dict:
    return {"kind": kind, "key": key, "title": title, "text": text, "needed": need, "link": link}


STATIC_REFIT_DAYS = 56             # a static model is retrained on new outcomes about every 8 weeks


def _chirps_advice(cur: dict, bad: dict) -> str:
    """CHIRPS publishes about a week late, so the newest pass often lacks it: that is a delay, not a fault."""
    if "chirps" not in bad:
        return ""
    last = (cur.get("inputs") or {}).get("chirps_last")
    try:
        age = (date.today() - date.fromisoformat(last)).days
    except (TypeError, ValueError):
        age = None
    m = ENGINE.models.get(7)
    lag = getattr(getattr(m, "om", None), "chirps_lag_days", None)
    if age is not None and age <= 14 and lag:
        return (f"CHIRPS rainfall is current to {last}. The 7-day model uses CHIRPS as known {lag} days before each pass, "
                "which matches its publication delay; inputs still missing mean days the download skipped, which the "
                "daily job retries. ")
    if age is not None and age <= 14:
        return (f"CHIRPS rainfall is current to {last}: it is published about a week late, so the newest pass lacks it "
                "and the gap fills on later runs; the daily job fetches it. The model was trained with same-day CHIRPS, which live "
                "use never has: at the next refit, train it on CHIRPS lagged by 8 days (or without CHIRPS) so training "
                "matches what is available. ")
    return (f"CHIRPS rainfall stops at {last or 'an unknown date'}: check the CHIRPS step in the daily job's log "
            "(scripts/10_extract_pc.py chirps). ")


def build() -> list[dict]:
    out = []
    today = date.today()
    # 1. ground truth: the main limit on accuracy
    with tx() as c:
        real = c.execute("SELECT COUNT(*) FROM observations WHERE demo=0 AND status='verified'").fetchone()[0]
        larvae = c.execute("SELECT COUNT(*) FROM observations WHERE demo=0 AND status='verified' AND larvae_present='yes'").fetchone()[0]
    g = json.loads((SV.G20 / "meta.json").read_text(encoding="utf-8")) if (SV.G20 / "meta.json").exists() else {}
    out.append(_n("action", "ground_truth", "Field checks are the main thing that would improve accuracy",
                  f"RINDA holds {real} verified field observations ({larvae} with larvae) from real, non-demonstration visits. "
                  "Away from Lake Muhazi, Sentinel-2 has not confirmed the radar water signal"
                  + ("" if g.get("inland_forecast_demonstrated") else ", so inland forecasts are unverified leads")
                  + ". More satellite data or more computing power cannot fix this: only records from the ground can.",
                  "Send field teams to the outlook places and high-signal points, inland as well as at the lake shore. At each one, record "
                  "water present or absent and dip for larvae, including where nothing is found. Each record makes the forecast checkable on "
                  "the ground, and enough of them let the model be retrained on ground truth instead of on radar alone.", "#/field"))
    # 2. the scientific audit of the served model (formerly a banner on every forecast page)
    a = SV.AUDIT
    if a:                                   # the lake-shore limitation stays visible after the label correction
        out.append(_n("warning", "model_audit", a.get("title", "Model audit"), a.get("summary", ""),
                      a.get("required_before_upgrade", ""), "#/models"))
    # 3. forecast inputs that are missing
    cur = SV.current_issue() or {}
    miss = (cur.get("horizons", {}).get("7", {}) or {}).get("missing_input_share_latest", {}) or {}
    bad = {k: v for k, v in miss.items() if v and v >= 0.05}
    if bad:
        parts = [f"{INPUT_NAMES.get(k, k)} {round(100 * v)}% missing" for k, v in sorted(bad.items(), key=lambda kv: -kv[1])]
        out.append(_n("action", "missing_inputs", "Some forecast inputs are missing in the latest issue",
                      "In the latest 7-day issue: " + "; ".join(parts) + ". The model fills gaps, which lowers accuracy.",
                      _chirps_advice(cur, bad) + "Check the extraction logs of the daily job (habitat-forecast/outputs/g20/logs) for the inputs listed."))
    # 4. model age against its refit schedule
    for h in (7, 14):
        m = ENGINE.models.get(h)
        trained = (cur.get("horizons", {}).get(str(h), {}) or {}).get("model_trained_to")
        every = getattr(m, "refit_every_days", None)
        if trained and not every:           # static model (E1 selection): retrain once enough new outcomes exist
            every = STATIC_REFIT_DAYS
        if trained and every:
            due = date.fromisoformat(trained) + timedelta(days=int(every))
            if today > due:
                out.append(_n("action", f"refit_h{h}", f"The {h}-day model is overdue for its scheduled refit",
                              f"It was trained on outcomes up to {trained} and is meant to be refitted every {every} days, so the refit was due "
                              f"on {due.isoformat()} ({(today - due).days} days ago). Newer outcomes are not yet in the model.",
                              "In habitat-forecast: rebuild the corrected tables to today (scripts/v2_study.py tables --s1file "
                              "s1_e1_full.csv --suffix _e1live --end <today>), then scripts/e1_live.py evaluate, report and final, "
                              "then scripts/v3_export_rinda.py. About 15 minutes on this computer's processor; the HPC is not needed. "
                              "final replaces the models only if the comparison passes."))
    # 5. forecast freshness
    for h in (7,):
        d = SV.store().dates(h)[-1]
        age = (today - date.fromisoformat(d)).days
        if age > 7:
            out.append(_n("action", "stale", "The site forecast is out of date",
                          f"The latest site forecast was issued {d}, {age} days ago.",
                          "Press Update forecast on the Overview, or check that the 06:00 task 'RINDA daily outlook' is running.", "#/overview"))
    # 6. place names
    av = places.available()
    if not av["cells"]:
        out.append(_n("action", "cells", "Answers cannot name cells on this installation",
                      "No cell outlines are loaded, so zones are map squares and places are given by coordinates.",
                      "Add official NISR cell boundaries to config/geo (cell_<name>.geojson), or the GADM file on this computer "
                      f"(RINDA_GADM_FILE, looked for at {places.gadm_file()})."))
    else:
        out.append(_n("info", "villages", "Village names are not available yet",
                      f"Answers name the cell and sector (GADM 4.1 outlines, {av['cells']} cells, not official NISR boundaries) and give "
                      f"coordinates. OpenStreetMap has only {av['villages']} named landmarks here, so village (umudugudu) names are rarely given.",
                      "Request NISR village and cell boundaries (shapefiles) for Gikomero and the neighbouring sectors, and put them in config/geo."))
    # 7. computing power
    out.append(_n("info", "hpc", "The HPC is not needed for the forecast",
                  "The water forecast is gradient-boosted trees: refits and daily issues run on this computer's processor. "
                  "The HPC's GPUs matter for the larva-recognition models (Paper 2), not for forecast accuracy.",
                  "Nothing for the forecast. Once the HPC larva benchmark results are back, the chosen detector can be hosted here to "
                  "replace the off-by-default third-party option for larva counts on field photographs."))
    # 8. services
    import assistant as AS
    st = AS.settings()
    if not st["enabled"]:
        out.append(_n("info", "assistant", "Ask RINDA is switched off", st["reason"],
                      "Remove RINDA_ASSISTANT=off from the server's settings to switch it back on."))
    elif st["mode"] == "records":
        out.append(_n("info", "assistant", "Ask RINDA answers from records only",
                      "No chat-model key is configured, so Ask RINDA gives short answers read straight from the records.",
                      "For full answers, set RINDA_LLM_API_KEY to a free Groq key (console.groq.com/keys) in the server's environment "
                      "(Render: Environment tab) or save it in ~/.rinda/llm_api_key. A RINDA_GEMINI_API_KEY adds a backup provider."))
    return out


def count_for(u: User) -> int:
    if not u.can("admin:system"):
        return 0
    return sum(1 for n in build() if n["kind"] in ("action", "warning"))


@router.get("/admin/notices")
def notices(u: User = Depends(require("admin:system"))):
    items = build()
    return {"notices": items, "counts": {k: sum(1 for n in items if n["kind"] == k) for k in ("action", "warning", "info")}}
