# 13 Dec 2026: Ask RINDA, risk zones with reasons, Update forecast

## What changed

**Ask RINDA** (was "Ask the map") is now on every page: a floating "Ask RINDA" button opens the panel beside the page;
on the map it is still the pane over the map's right edge. One conversation is shared across pages.
New tools (server/assistant.py):

| Tool | Answers |
|---|---|
| `zone_risk` | Which zones face the highest risk and why: ranked zones, the model's reasons, facts from records, a local action |
| `explain_location` | Why one monitoring point (G0000-G0599) has its forecast: the inputs pushing it up or down |
| `forecast_status` | Whether the forecast is current, whether an update is running, how to update |

General questions (malaria, Anopheles ecology, larval source management, the methods) are answered briefly and are
marked "General knowledge, not from RINDA's records". Facts about the area still come only from the tools.
The service stays off unless `RINDA_ASSISTANT=on`, and it uses the free providers only.

**Risk zones** (server/zones.py, `GET /api/v1/zones/risk?h=7&limit=8&in_sector_only=false&zone=D1`). A zone is an
administrative cell when NISR cell files are in config/geo. Otherwise it is a 2 km square of the monitoring area
(`RINDA_ZONE_KM`): the letter is the column from the west, the number is the row from the north, and A1 is the north-west corner.
- Rank = expected new-water points = the sum of the site-forecast probabilities of the zone's dry monitoring points.
- Why = the per-input contributions (TreeSHAP, log-odds) of the zone's three highest points, summed by feature family
  and written as sentences, with each family's share of the upward push.
- Daily-outlook places and field findings are listed as facts. They do not change the rank.
- Every answer states how zones are ranked, what a zone is and which area is covered (`scope`).
The Overview has a new card, "Highest-risk zones, next 7 days".

**Update forecast** (server/refresh.py, `GET|POST /api/v1/forecast/refresh`, new permission `run:forecast` for analyst,
supervisor and admin). The button runs habitat-forecast/scripts/run_g20_daily.ps1, the same job as the 06:00 task, in the
background (about 15 minutes) and shows the step it is on. When the job finishes, the new forecast is loaded into the
running server. Before this change a running server showed the forecast it had loaded at start-up until it was restarted.
A finished 06:00 run is now also picked up automatically. Rules:
- one job at a time;
- refused while the 06:00 run is going;
- a failed job is reported and not loaded;
- unavailable where the pipeline is not installed (the hosted copy).
The button appears on the Overview and at the top of the Ask RINDA panel.

## Checked
- 94 tests pass (9 new in tests/test_zones_refresh.py, plus the new tools in test_assistant.py). The forecast job is
  replaced by a small PowerShell script in tests. The real reload is exercised.
- Browser preview: Overview card, button, floating panel, map pane. One live question was answered with the user's Groq
  key; it ranked D1, C1 and B3 with reasons and links. This found and fixed two problems:
  - the zone answer was over the 6,000-character tool limit;
  - the model narrowed the ranking to inside the sector without saying so. Answers now state `scope`.
- The real 15-minute job was not started from the button during testing.

## Known limits
- The model tends to set `in_sector_only` by itself even for general questions. It now says so, but the ranking it gives
  can differ from the Overview card, which covers the whole area.
- Reasons are similar across the top zones: the model is dominated by recent same-orbit water history. This is a property
  of the model, not of the explanation.
- A new forecast needs a new Sentinel-1 pass (about every 6 days here). Updating on a day with no pass re-issues the same forecast.

## Later on 13 Dec: real places, admin notices, sign-in fix

- **Place names** (server/places.py): every location in answers, on the zone card and in actions now gives the cell,
  sector and district, the coordinates, and the nearest named landmark within 3 km if there is one. Example: "G0268
  (Gasagara cell, -1.84703, 30.23487)". Zones become named cells, such as "Gasagara (Gikomero)", across the 24 cells of
  Gikomero and its neighbours. New Ask RINDA tool: `place`, for questions about a named cell, sector or landmark.
  - Cell outlines are GADM 4.1, read from the user's data folder (`RINDA_GADM_FILE`). They are never committed:
    GADM forbids redistribution and the repository is public. Without the file (hosted copy, CI), zones stay 2 km squares.
  - Landmarks come from OpenStreetMap (config/geo/osm_places.json, ODbL, from scripts/fetch_osm_places.py). Only 36
    named places exist here, so village names are rarely available. NISR village boundaries are needed for those.
- **The scientific-audit banner was removed from operational pages** (forecast pages, Overview, dossiers). It is now an
  administrator notice and is still shown on Data and models.
- **System notices for administrators** (server/notices.py, `GET /api/v1/admin/notices`, card on Administration > Users
  and system, counted in the admin's Action required list). Each notice is computed from the installation's state and
  says what is needed: field ground truth (the main limit), the model audit, missing inputs (CHIRPS 100% missing), the
  overdue refits of both models, place names, and that the HPC is not needed for the forecast.
- **Update forecast button after sign-in**: the panel and button now re-check permissions on sign-in and sign-out.
  Before, they kept the signed-out state until a reload.
- Tests: 96 pass with the GADM file; 95 pass and 1 is skipped without it, as on CI.

## Later on 13 Dec: places link to the map; container fix

- Every place opens the map where it is. A point links to `#/map?at=lat,lon&label=ID`, which drops a labelled pin and
  zooms to it. A cell links to `#/map?cell=Name (Sector)`, which draws the cell outline from the new
  `GET /api/v1/places/cell` (GADM, local only) and zooms to it. Ask RINDA writes these links into its answers. The
  Overview zone card links each cell name and its top three points.
- The tool result cap went from 6,000 to 7,500 characters so the links fit. Zone reasons are cut to three and facts to two.
- **Fix:** 5f70c91 failed the Docker check because `places.py` looked two folders above `/app` for the data folder, which
  does not exist in the container. It now has no default there. A test covers this case.

## Later on 13 Dec: CHIRPS in the daily job; daily results published to GitHub

- **CHIRPS rainfall** was never part of the daily job (habitat-forecast/scripts/run_g20_daily.ps1), so it stopped at
  5 Nov and the forecast ran with it 100% missing. The job now fetches it with the other inputs. The 38 missing days were
  filled once by hand (data now to 5 Dec; CHIRPS publishes about a week late). The admin notice now tells this normal
  delay apart from a broken feed.
- **Publishing** (scripts/publish_daily.py, run at the end of the daily job when it succeeds): commits only the forecast
  outputs in study/ and pushes main, so Render shows the same forecast as this computer. The outlook and site-forecast
  tables go every day. The large model-input files (about 40 MB) go only when the site forecast reaches a new satellite
  pass, roughly every 6 days. It will not push if other unpushed commits would go too, or if GitHub has commits this copy
  does not; the log says why. Turn it off with `RINDA_DAILY_PUSH=off`. Pushes use the SSH key in ~/.ssh with no prompt.
- tests/test_publish_daily.py runs it against a throwaway local repository.

## 14 Dec: 7-day model refit with CHIRPS lagged 8 days

- Why: CHIRPS v3 appears about a week after each day, but the 7-day model was trained on same-day CHIRPS, so live it
  always scored the newest pass with its 12 CHIRPS inputs missing. The 14-day model has no CHIRPS inputs.
- Experiment (habitat-forecast/scripts/v3_chirps_lag.py; results in habitat-forecast/outputs/v3/chirps_lag/report.json):
  the published rolling out-of-sample evaluation of the same candidate (R2_refit14_v2) was re-run with the CHIRPS inputs
  lagged 8 days, and without them. Scored on identical rows, Sep 2025 to Sep 2026:

  | 7-day model | PR-AUC | vs served (95% CI) | Precision / recall at the high-precision line |
  |---|---|---|---|
  | Served, same-day CHIRPS | 0.786 | | 0.747 / 0.634 |
  | CHIRPS lagged 8 days (now served) | 0.784 | -0.002 (-0.006 to +0.002) | 0.745 / 0.660 |
  | No CHIRPS | 0.789 | +0.003 (+0.001 to +0.005) | 0.745 / 0.659 |
  | B1, 30-day water frequency | 0.570 | | |

- Decision rule, written before the results: switch if within 0.01 of the served model, and prefer the lagged model
  when the two variants differ by under 0.005. They differ by 0.0049, so the lagged model was installed. Without
  CHIRPS is marginally better and a defensible alternative.
- Same training data as before (labels to 30 Sep 2026). Training on later passes still waits on the Sentinel-1C/1D
  label correction (E1). The old model is archived in habitat-forecast/outputs/v3/archive_2026-12-13_sameday_chirps.
- The daily issue and export apply the lag from the model itself (`chirps_lag_days`). The daily CHIRPS step now looks
  back 60 days, so days a run failed to download are retried, and the log reports days it could not get.

## 14 Dec: models retrained on Sentinel-1C/1D-corrected (E1) labels to December, and served

- The E1 correction (13 Nov) had only been evaluated offline to 30 Sep 2026. Now the frozen offsets are applied to the
  whole radar record every day (`e1_correct_s1c.py apply`, called by `v3_issue_current.py` when the served model says
  `labels = "e1"`), labels and inputs are rebuilt to the newest pass, and both models are retrained on every corrected
  label: the 7-day model to 5 Dec, the 14-day model to 29 Nov 2026. Protocol written first:
  habitat-forecast/outputs/v3_e1/LIVE_PROTOCOL.md; script scripts/e1_live.py; results outputs/v3_e1/live/report.json.
- Checks: labels to 30 Sep identical to the 13 Nov tables (0 differences); platforms inferred after the catalogue ends
  match the Planetary Computer catalogue for all 14 passes from 5 Nov to 11 Dec; Sentinel-1A rows unchanged.
- Oct-Dec 2026 adds 206 new 7-day events at 46 sites, 202 of them at the lake shore.

  | Corrected labels | 7-day PR-AUC | Recent-water rule | 14-day PR-AUC | Recent-water rule |
  |---|---|---|---|---|
  | Sep 2025 - Sep 2026 | 0.598 | 0.534 | 0.570 | 0.486 |
  | Oct - Dec 2026 (never used before) | 0.627 | 0.549 | 0.618 | 0.539 |
  | Over 500 m from the lake | 0.062 | 0.157 | 0.054 | 0.032 |

  On identical rows the previously served models score 0.387 (7 days) and 0.459 (14 days) on the corrected labels
  (corrected minus served: +0.187, 95% CI +0.079 to +0.268; +0.078, +0.019 to +0.142). Both pass the switch rule.
- RINDA: the audit notice is now "Lake-shore forecast only: no demonstrated skill in the marshland" and still travels
  with every forecast; model promotion stays blocked (`upgrades_blocked`). Headline figures fall from the published
  0.786 / 0.663, which were inflated by the Sentinel-1C artefact. The models are static (E1 selection), so the refit
  notice now asks for a retrain on new outcomes every 8 weeks. Previous models archived in
  habitat-forecast/outputs/v3/archive_2026-12-14_published_labels.
- Not changed: the 20 m daily outlook (study/g20) uses its own model trained on 2024 data, and its live passes are
  uncorrected Sentinel-1C/1D.
