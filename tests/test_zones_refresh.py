"""Zone risk ranking with reasons, the Ask RINDA tools that read it, and the Update forecast job.
The forecast job is replaced by a small PowerShell script; the real satellite job is never started by the tests."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime

import pytest

import assistant as AS
import refresh
import zones
from conftest import W, client_as


def test_zone_ranking_is_ordered_explained_and_actionable(roles):
    r = roles["viewer"].get("/api/v1/zones/risk?h=7&limit=30")
    assert r.status_code == 200, r.text
    j = r.json()
    zs = j["zones"]
    assert zs and j["zones_total"] == len(zs) <= 30
    scores = [z["expected_new_water_points"] for z in zs]
    assert scores == sorted(scores, reverse=True)
    assert [z["rank"] for z in zs] == list(range(1, len(zs) + 1))
    assert "sum of the site-forecast probabilities" in j["how_ranked"]
    n = roles["viewer"].get("/api/v1/map/forecast?h=7").json()["n"]
    assert sum(z["points"] for z in zs) == n                          # every forecast point is in exactly one zone
    top = zs[0]
    assert top["why_model"] and top["facts"] and top["action"]
    assert top["link"].startswith("#/map?") and top["top_points"][0]["id"] in top["link"]
    assert "dip for larvae" in top["action"] or "routine" in top["action"]
    assert "breeding" in j["caution"]


def test_zone_filters(roles):
    allz = roles["viewer"].get("/api/v1/zones/risk?limit=30").json()
    ins = roles["viewer"].get("/api/v1/zones/risk?limit=30&in_sector_only=true").json()
    assert sum(z["points"] for z in ins["zones"]) < sum(z["points"] for z in allz["zones"])
    one = roles["viewer"].get(f"/api/v1/zones/risk?zone={allz['zones'][2]['zone'].lower()}").json()
    assert [z["zone"] for z in one["zones"]] == [allz["zones"][2]["zone"]] and one["zones"][0]["rank"] == 3
    assert roles["viewer"].get("/api/v1/zones/risk?h=14&limit=2").json()["horizon_days"] == 14


def test_zone_names_follow_the_map_grid(monkeypatch):
    monkeypatch.setenv("RINDA_ZONES", "squares")
    zones.clear_cache()
    g = zones._grid()
    assert zones.zone_of(g["lat0"] - 1e-6, g["lon0"] + 1e-6) == "A1"
    assert zones.zone_of(g["lat0"] - 1.5 * g["dlat"], g["lon0"] + 2.5 * g["dlon"]) == "C2"
    lat, lon = zones.zone_centre("C2")
    assert zones.zone_of(lat, lon) == "C2"


def test_zone_reasons_are_computed_only_for_the_zones_returned(roles, monkeypatch):
    m = zones.ENGINE.models[7]
    real, sizes = m.contributions, []
    monkeypatch.setattr(m, "contributions", lambda X: (sizes.append(len(X)), real(X))[1])
    zones.clear_cache()
    j = roles["viewer"].get("/api/v1/zones/risk?h=7&limit=2").json()
    assert len(j["zones"]) == 2 < j["zones_total"] and all(z["why_model"] and z["drivers"] for z in j["zones"])
    assert len(sizes) == 1 and sizes[0] <= 2 * zones.TOP_POINTS
    assert roles["viewer"].get("/api/v1/zones/risk?h=7&limit=2").json()["zones"] == j["zones"]
    assert len(sizes) == 1                                       # the second answer reuses the first


def test_assistant_tools_read_zones_and_status(roles):
    from security import User
    sup = User(id=1, email="s@example.org", name="S", role="supervisor")
    out, err = AS._run_tool("zone_risk", {"limit": 3}, sup)
    assert not err
    j = json.loads(out)
    assert len(j["zones"]) == 3 and "drivers" not in j["zones"][0] and j["zones"][0]["why_model"]
    out, err = AS._run_tool("forecast_status", {}, sup)
    s = json.loads(out)
    assert not err and s["site_forecast_latest_issue"] and "how_to_update" in s
    sid = j["zones"][0]["top_points"][0]["id"]
    out, err = AS._run_tool("explain_location", {"id": sid}, sup)
    e = json.loads(out)
    assert not err and e["id"] == sid and e["why_model"] and e["zone"] == j["zones"][0]["zone"]
    out, _ = AS._run_tool("explain_location", {"id": "G9999"}, sup)
    assert json.loads(out)["available"] is False
    assert {"zone_risk", "explain_location", "forecast_status"} <= {t["function"]["name"] for t in AS.TOOL_SPECS}


# ------------------------------------------------------------------ Update forecast
@pytest.fixture
def fake_job(tmp_path, monkeypatch):
    """A stand-in for run_g20_daily.ps1 that logs the same markers. exit code from the FAKE_EXIT file."""
    (tmp_path / "scripts").mkdir()
    logs = tmp_path / "outputs" / "g20" / "logs"
    ps = tmp_path / "scripts" / "run_g20_daily.ps1"
    ps.write_text(r'''$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$logs = Join-Path $root "outputs\g20\logs"; New-Item -ItemType Directory -Force $logs | Out-Null
$log = Join-Path $logs ("g20_daily_{0}.log" -f (Get-Date -Format "yyyy-MM-dd"))
"=== start $(Get-Date -Format s)" | Out-File -FilePath $log -Append -Encoding utf8
"=== g20 exit 0" | Out-File -FilePath $log -Append -Encoding utf8
"--- extract s1" | Out-File -FilePath $log -Append -Encoding utf8
$code = [int](Get-Content (Join-Path $root "FAKE_EXIT"))
"=== end $(Get-Date -Format s) exit $code" | Out-File -FilePath $log -Append -Encoding utf8
exit $code
''', encoding="utf-8")
    (tmp_path / "FAKE_EXIT").write_text("0")
    monkeypatch.setenv("RINDA_REFRESH_SCRIPT", str(ps))
    calls = []
    monkeypatch.setattr(refresh, "reload_forecast", lambda: calls.append(1) or {"site_forecast_latest_issue": "x", "seconds": 0.1})
    refresh.STATE_FILE.unlink(missing_ok=True)
    return {"dir": tmp_path, "logs": logs, "reloads": calls}


def _wait(c, until, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = c.get("/api/v1/forecast/refresh").json()
        if s["status"] in until:
            return s
        time.sleep(0.5)
    raise AssertionError(f"job did not finish: {s}")


@pytest.mark.skipif(os.name != "nt", reason="the forecast job is a Windows PowerShell script")
def test_update_forecast_runs_job_then_reloads(fake_job):
    viewer, sup = client_as("viewer"), client_as("supervisor")
    s = viewer.get("/api/v1/forecast/refresh").json()
    assert s["available"] is True and s["can_run"] is False and "log_tail" not in s
    assert viewer.post("/api/v1/forecast/refresh", headers=W).status_code == 403
    r = sup.post("/api/v1/forecast/refresh", headers=W)
    assert r.status_code == 200, r.text
    assert sup.post("/api/v1/forecast/refresh", headers=W).status_code in (200, 409)   # second press while running is refused
    s = _wait(sup, {"done", "failed"})
    assert s["status"] == "done" and s["by"] and fake_job["reloads"] == [1]


@pytest.mark.skipif(os.name != "nt", reason="the forecast job is a Windows PowerShell script")
def test_failed_job_is_reported_and_not_loaded(fake_job):
    (fake_job["dir"] / "FAKE_EXIT").write_text("3")
    sup = client_as("supervisor")
    assert sup.post("/api/v1/forecast/refresh", headers=W).status_code == 200
    s = _wait(sup, {"done", "failed"})
    assert s["status"] == "failed" and "exit code 3" in s["message"] and fake_job["reloads"] == []


def test_refused_while_scheduled_run_is_going(fake_job):
    fake_job["logs"].mkdir(parents=True)
    (fake_job["logs"] / f"g20_daily_{datetime.now():%Y-%m-%d}.log").write_text("=== start 2026-12-13T06:00:00\n--- extract s2 x\n", encoding="utf-8")
    assert refresh.scheduled_running() is True
    sup = client_as("supervisor")
    s = sup.get("/api/v1/forecast/refresh").json()
    if os.name == "nt":
        assert s["status"] == "scheduled_running" and s["step"] == 4
        r = sup.post("/api/v1/forecast/refresh", headers=W)
        assert r.status_code == 409 and "06:00" in r.json()["error"]["message"]


def test_unavailable_without_the_pipeline(monkeypatch, tmp_path):
    monkeypatch.setenv("RINDA_REFRESH_SCRIPT", str(tmp_path / "missing.ps1"))
    sup = client_as("supervisor")
    s = sup.get("/api/v1/forecast/refresh").json()
    assert s["available"] is False and s["reason"]
    assert sup.post("/api/v1/forecast/refresh", headers=W).status_code == 409


def test_reload_picks_up_a_new_forecast(app):
    """The real reload: rebuilds the store and models from study/ while the server runs, and answers still work."""
    out = refresh.reload_forecast()
    assert out["site_forecast_latest_issue"]
    assert app.get("/api/v1/zones/risk?limit=1").status_code == 200
    assert app.get("/api/v1/map/forecast?h=7").json()["available"] is True


def test_places_name_cells_and_coordinates(roles):
    import places
    d = places.describe(-1.84703, 30.23487)
    assert d["coordinates"] == "-1.84703, 30.23487"
    if not places.cells():
        pytest.skip("GADM cell file not on this machine (never bundled: licence)")
    assert d["where"] == "Gasagara cell, Gikomero sector, Gasabo district"
    j = roles["viewer"].get("/api/v1/zones/risk?limit=3").json()
    assert j["zone_kind"] == "cell" and "GADM" in j["zone_note"]
    z = j["zones"][0]
    assert z["where"].endswith("district") and z["top_points"][0]["coordinates"] and "cell," in z["action"]
    from security import User
    out, err = AS._run_tool("place", {"name": "kibara"}, User(1, "s@example.org", "S", "supervisor"))
    p = json.loads(out)
    assert not err and p["matches"][0]["where"].startswith("Kibara cell") and p["zone_risk"]["zone"] == "Kibara (Gikomero)"


def test_admin_notices_list_what_accuracy_needs(roles):
    assert roles["supervisor"].get("/api/v1/admin/notices").status_code == 403
    j = roles["admin"].get("/api/v1/admin/notices").json()
    keys = {n["key"] for n in j["notices"]}
    assert {"ground_truth", "model_audit", "hpc"} <= keys
    assert all(n["needed"] for n in j["notices"] if n["kind"] == "action")
    acts = roles["admin"].get("/api/v1/overview").json()["actions"]
    assert any(a["key"] == "notices" and a["route"] == "#/admin" for a in acts)
    assert not any(a["key"] == "notices" for a in roles["supervisor"].get("/api/v1/overview").json()["actions"])


def test_every_place_links_to_the_map(roles):
    import re
    import places
    d = places.describe(-1.84703, 30.23487, "G0268")
    assert d["map_link"] == "#/map?layers=forecast,grid&at=-1.84703,30.23487&label=G0268"
    j = roles["viewer"].get("/api/v1/zones/risk?limit=3").json()
    for z in j["zones"]:
        assert z["link"].startswith("#/map?") and all(p["map_link"].startswith("#/map?") and "&at=" in p["map_link"] for p in z["top_points"])
        assert not re.search(r"[\s()]", z["link"])                     # safe inside a Markdown link
    if not places.cells():
        pytest.skip("GADM cell file not on this machine")
    assert d["cell_link"] == "#/map?layers=forecast,grid&cell=Gasagara%20%28Gikomero%29"
    assert "&cell=" in j["zones"][0]["link"] and "&highlight=" in j["zones"][0]["link"]
    f = roles["viewer"].get("/api/v1/places/cell?name=Gasagara%20(Gikomero)").json()
    assert f["geometry"]["type"] in ("Polygon", "MultiPolygon") and f["properties"]["where"].startswith("Gasagara cell, Gikomero")
    assert roles["viewer"].get("/api/v1/places/cell?name=Nowhere").status_code == 404


def test_places_loads_when_the_app_sits_at_the_filesystem_root(monkeypatch):
    """In the Docker image the app is /app: there is no data folder above it, and start-up must not fail (5f70c91 did)."""
    import importlib
    from pathlib import PurePosixPath
    import engine
    import places
    monkeypatch.setattr(engine, "ROOT", PurePosixPath("/app"))
    monkeypatch.delenv("RINDA_GADM_FILE", raising=False)
    try:
        m = importlib.reload(places)
        assert m.DEFAULT_GADM is None and not m.gadm_file().exists()
    finally:
        monkeypatch.undo()
        importlib.reload(places)


def test_place_lookup_names_and_locates_a_position(roles, monkeypatch):
    import places
    c = roles["viewer"]
    d = c.get("/api/v1/places/at?lat=-1.84595&lon=30.23163").json()
    assert d["coordinates"] == "-1.84595, 30.23163" and d["dms"] == "1°50'45.4\"S 30°13'53.9\"E"
    if places.cells():
        assert d["where"].startswith("Gasagara cell, Gikomero sector")
    # the hosted copy has no GADM cells: the bundled sectors still name every point
    monkeypatch.setattr(places, "cells", lambda: [])
    d = c.get("/api/v1/places/at?lat=-1.84595&lon=30.23163").json()
    assert d["where"] == "Gikomero sector, Gasabo district" and "geoBoundaries" in d["source"] and "cell" not in d
    s = __import__("data").store().sites
    assert all(places.describe(a, b).get("sector") for a, b in zip(s.latitude, s.longitude))
    assert c.get("/api/v1/places/at?lat=10&lon=30.2").status_code == 422      # outside Rwanda
