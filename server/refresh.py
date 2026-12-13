"""Update forecast: run the daily forecast job now, on request, then reload the new forecast into the running server.

The job is the same one the Windows task "RINDA daily outlook" runs at 06:00 (habitat-forecast/scripts/run_g20_daily.ps1):
it downloads new Sentinel-1/Sentinel-2 passes and weather, issues the 20 m daily outlook and the site forecast, and writes
them into study/. It takes about 15 minutes. Before 13 Dec 2026 a running server kept showing the forecast it loaded at
start-up until restarted; now each finished job (button or 06:00 task) is reloaded.

Only one job runs at a time, and not while the 06:00 task is still running (its log has a start and no end). The job can
only run where the satellite pipeline is installed (this computer); elsewhere, such as the hosted copy, the button
explains why it is unavailable. Set RINDA_REFRESH_SCRIPT to point at another copy of the script.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException

import ops
from engine import ROOT, VAR
from security import User, require

router = APIRouter(tags=["forecast"])
STATE_FILE = VAR / "forecast_refresh.json"
_LOCK = threading.Lock()
_PROC: dict = {}
PHASES = [  # (marker in the job's log, what staff see)
    ("=== start", "Downloading new radar passes and issuing the daily 20 m outlook"),
    ("=== g20 exit", "Daily outlook issued"),
    ("--- extract s1", "Extending the radar series of the 600 monitoring points"),
    ("--- extract s2", "Extending the Sentinel-2 series"),
    ("--- extract weather", "Extending the weather series"),
    ("--- site forecast issue", "Scoring the new passes with the site forecast model"),
    ("=== end", "Finished; loading the new forecast"),
]


def script() -> Path:
    p = os.environ.get("RINDA_REFRESH_SCRIPT", "").strip()
    return Path(p) if p else ROOT.parent / "habitat-forecast" / "scripts" / "run_g20_daily.ps1"


def _log_dir() -> Path:
    return script().parent.parent / "outputs" / "g20" / "logs"


def available() -> tuple[bool, str | None]:
    if os.name != "nt":
        return False, "Forecast updates run on the RINDA computer that holds the satellite pipeline. This copy is updated when that computer publishes a new forecast."
    if not script().exists():
        return False, f"The forecast job was not found at {script().name}. Set RINDA_REFRESH_SCRIPT to its path."
    return True, None


def _read_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "idle"}


def _write_state(s: dict) -> None:
    STATE_FILE.write_text(json.dumps(s, indent=1), encoding="utf-8")


def _today_log() -> Path:
    return _log_dir() / f"g20_daily_{datetime.now():%Y-%m-%d}.log"


def _log_lines(p: Path | None) -> list[str]:
    if not p or not p.exists():
        return []
    return p.read_text(encoding="utf-8-sig", errors="replace").splitlines()


def scheduled_running() -> bool:
    """The 06:00 task's latest run has started and not ended, and wrote within the last 40 minutes."""
    lines = _log_lines(_today_log())
    starts = [i for i, ln in enumerate(lines) if ln.startswith("=== start")]
    if not starts:
        return False
    after = lines[starts[-1]:]
    recent = time.time() - _today_log().stat().st_mtime < 2400
    return recent and not any(ln.startswith("=== end") for ln in after)


def _phase(lines: list[str]) -> tuple[int, str]:
    starts = [i for i, ln in enumerate(lines) if ln.startswith("=== start")]
    run = lines[starts[-1]:] if starts else []
    k = -1
    for i, (marker, _) in enumerate(PHASES):
        if any(ln.startswith(marker) for ln in run):
            k = i
    return k, PHASES[k][1] if k >= 0 else "Starting"


def reload_forecast() -> dict:
    """Load the files the job wrote into the running server."""
    import data
    import rules as R
    import surveillance as SV
    import zones
    from engine import ENGINE, V3, V3_CARD
    t0 = time.time()
    card = V3 / "model_card.json"
    if V3_CARD is not None and card.exists():          # in place, so every module that imported it sees the new card
        new = json.loads(card.read_text())
        V3_CARD.clear()
        V3_CARD.update(new)
    data.STORE = data.Store()
    ENGINE.load()
    for fn in (R.model_status, R._meteo_dates, R._s1_dates, SV._s1_index):
        fn.cache_clear()
    zones.clear_cache()
    try:
        import main
        main._REPLAY.clear()
    except Exception:  # noqa: BLE001  (main not imported in some tests)
        pass
    _SEEN["mtime"] = _stamp()
    d7 = data.STORE.dates(7)[-1]
    return {"site_forecast_latest_issue": d7, "seconds": round(time.time() - t0, 1)}


def _watch(proc: subprocess.Popen, log: Path, who: str) -> None:
    code = proc.wait()
    s = _read_state()
    s.update(finished_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), exit_code=code)
    if code == 0:
        try:
            s["reloaded"] = reload_forecast()
            s["status"] = "done"
        except Exception as e:  # noqa: BLE001
            s["status"], s["message"] = "failed", f"The job finished but the new forecast could not be loaded ({type(e).__name__}: {str(e)[:200]})."
    else:
        tail = [ln for ln in _log_lines(log)[-40:] if ln.strip()]
        s["status"], s["message"] = "failed", f"The forecast job stopped with exit code {code}." + (f" Last log line: {tail[-1][:200]}" if tail else "")
    _write_state(s)
    ops.audit(who, "forecast.refresh." + s["status"], s.get("message") or json.dumps(s.get("reloaded")))
    _PROC.clear()


def start(u: User) -> dict:
    ok, why = available()
    if not ok:
        raise HTTPException(409, why)
    with _LOCK:
        if _PROC.get("p") and _PROC["p"].poll() is None:
            raise HTTPException(409, "A forecast update is already running.")
        if scheduled_running():
            raise HTTPException(409, "The scheduled 06:00 forecast update is still running. Its forecast is loaded when it finishes.")
        log = _today_log()
        log.parent.mkdir(parents=True, exist_ok=True)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script())],
                                cwd=str(script().parent.parent), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        _PROC["p"] = proc
        s = {"status": "running", "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "by": u.name, "log": str(log), "pid": proc.pid}
        _write_state(s)
    ops.audit(u.email, "forecast.refresh.start", f"pid {proc.pid}")
    threading.Thread(target=_watch, args=(proc, log, u.email), daemon=True).start()
    return status(u)


def _issues() -> dict:
    import data
    import surveillance as SV
    out = {"site_forecast_latest_issue": data.store().dates(7)[-1]}
    g = Path(SV.G20) / "meta.json"
    if g.exists():
        m = json.loads(g.read_text(encoding="utf-8"))
        out |= {"daily_outlook_issue": m.get("issue_date"), "daily_outlook_radar_pass": m.get("last_pass")}
    return out


def _stamp() -> float | None:
    import engine
    import surveillance as SV
    files = (Path(SV.G20) / "meta.json", Path(engine.V3) / "current_issue.json")
    return max((p.stat().st_mtime for p in files if p.exists()), default=None)


_SEEN = {"mtime": None}


def mark_loaded() -> None:
    """Called at start-up, after the forecast is loaded: later job output is newer than this."""
    _SEEN["mtime"] = _stamp()


def follow_scheduled() -> None:
    """If the 06:00 task finished a run since this server loaded its forecast, load it (checked on status requests)."""
    stamp = _stamp()
    if _SEEN["mtime"] is None:
        _SEEN["mtime"] = stamp
        return
    if stamp and stamp > _SEEN["mtime"] and not (_PROC.get("p") and _PROC["p"].poll() is None) and not scheduled_running():
        _SEEN["mtime"] = stamp
        reload_forecast()


def status(u: User) -> dict:
    ok, why = available()
    s = _read_state()
    running = bool(_PROC.get("p") and _PROC["p"].poll() is None)
    if s.get("status") == "running" and not running:                 # the server restarted while a job ran
        s["status"] = "unknown"
        s["message"] = "The server restarted while an update was running. Check the forecast dates below."
    sched = scheduled_running() if ok else False
    lines = _log_lines(Path(s["log"])) if running and s.get("log") else (_log_lines(_today_log()) if sched else [])
    k, label = _phase(lines) if (running or sched) else (-1, None)
    out = {"available": ok, "reason": why, "can_run": u.can("run:forecast"), "status": "running" if running else ("scheduled_running" if sched else s.get("status", "idle")),
           "phase": label, "step": k + 1 if k >= 0 else None, "steps": len(PHASES), "started_utc": s.get("started_utc"), "finished_utc": s.get("finished_utc"),
           "by": s.get("by"), "message": s.get("message"), "reloaded": s.get("reloaded"), "typical_minutes": 15, **_issues()}
    if u.can("run:forecast") and lines:
        out["log_tail"] = [ln[:160] for ln in lines[-5:]]
    return out


@router.get("/forecast/refresh")
def get_status(u: User = Depends(require("read:forecast"))):
    try:
        follow_scheduled()
    except Exception:  # noqa: BLE001  (a failed reload must not break the status call)
        pass
    return status(u)


@router.post("/forecast/refresh")
def post_refresh(u: User = Depends(require("run:forecast"))):
    return start(u)
