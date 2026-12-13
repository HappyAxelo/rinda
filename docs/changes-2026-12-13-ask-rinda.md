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
