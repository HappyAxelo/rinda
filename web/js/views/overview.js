// National situation overview. Every number is a count of records; a count with
// no records behind it reads "No data available".
import { api, card, icon, esc, fmt, stat, pill, empty, makeMap, css, opStatus, chart } from '../ui.js';
import { mountRefresh } from '../assistant.js';
import { setHorizon } from '../app.js';

let map;
export function destroy() { map?.remove(); map = null; }

const F = { start: '', end: '', province: '', district: '', sector: '', cell: '', source: '', evidence: '' };
const PROVINCES = ['Kigali City', 'Eastern', 'Northern', 'Southern', 'Western'];

// Highest-risk zones: ranked by expected new-water points, each with the model's reasons, facts and a local action.
function zonesHTML(z, h, loading = false) {
  const tools = `<div class="seg" role="group" aria-label="Forecast period" id="ovH">${[7, 14].map((d) => `<button type="button" data-h="${d}" aria-pressed="${d === h}">${d}-day forecast</button>`).join('')}</div>`;
  if (loading) return card(`Highest-risk zones, next ${h} days`, '<p class="hint" role="status" style="margin:0;padding:16px">Loading the zone ranking…</p>', { flush: true, tools });
  if (!z?.zones?.length) return card(`Highest-risk zones, next ${h} days`, empty('No data available', `The ${h}-day zone ranking could not be loaded.`), { flush: true, tools });
  const rows = z.zones.map((r) => `<div class="zone-row">
    <span class="zr">${r.rank}</span>
    <div><a class="zn" href="${r.link}" title="Open this ${esc(r.kind)} on the map">${r.where ? esc(r.where) : `Zone ${esc(r.zone)}`}</a> <span class="hint">${r.points_with_signal ? `${r.points_with_signal} point${r.points_with_signal > 1 ? 's' : ''} with a signal` : 'no point at the alert line'}${r.outlook_places ? ` · ${r.outlook_places} outlook place${r.outlook_places > 1 ? 's' : ''}` : ''}</span>
      <ul>${r.why_model.slice(0, 3).map((w) => `<li>${esc(w)}</li>`).join('')}</ul></div>
    <div class="zs"><b style="font-size:15px;color:var(--ink)">${r.expected_new_water_points}</b><br>expected of ${r.points}<br><a href="${r.link}">Map ${icon('arrow')}</a></div>
    <div class="za">${esc(r.action)}${r.top_points?.length ? `<div class="zp">${r.top_points.slice(0, 3).map((x) => `<a href="${x.map_link}" title="Open this point on the map">${icon('pin')}${esc(x.id)} · ${esc(x.coordinates)}</a>`).join('')}</div>` : ''}</div></div>`).join('');
  return card(`Highest-risk zones, next ${z.horizon_days} days`, rows, { flush: true, tools,
    sub: `Site forecast issued ${esc(fmt.date(z.issue_date))}, check by ${esc(fmt.date(z.target_date))} · ${esc(z.zone_kind)}s`,
    foot: `<span>${esc(z.how_ranked)} ${esc(z.zone_note)}</span>` });
}

// One line for the folded site forecast: when it was issued, whether it is current, and what it found.
function siteSummary(ol) {
  const h = ol?.horizons?.[0];
  if (!h) return 'Site forecast at the monitoring points';
  const state = h.state === 'Forecast stale' ? `stale, ${h.age_days} days old` : 'current';
  return `Site forecast at ${h.locations} monitoring points · issued ${esc(fmt.date(h.issue_date))} (${state}) · ${h.potential_signal} with a 7-day new-water signal`;
}

export async function render(el, st) {
  const areas = await api.get('/api/geo/areas');
  const cells = areas.filter((a) => a.level === 'cell');
  const qs = () => Object.entries(F).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('&');
  el.innerHTML = `
  <div class="page-head">
    <div><h1>National situation overview</h1><p>Surveillance coverage, evidence held and work outstanding.</p></div>
    <div class="actions"><a class="btn primary" href="#/map">${icon('map')}Open surveillance map</a></div>
  </div>
  <div class="note" id="ovRefresh" style="margin-bottom:14px"></div>
  <form class="filterbar" id="ovF" aria-label="Filters">
    <div class="field"><label for="fS">From</label><input type="date" id="fS" value="${F.start}"></div>
    <div class="field"><label for="fE">To</label><input type="date" id="fE" value="${F.end}"></div>
    <div class="field"><label for="fP">Province</label><select id="fP"><option value="">All of Rwanda</option>${PROVINCES.map((p) => `<option ${F.province === p ? 'selected' : ''}>${p}</option>`).join('')}</select></div>
    <div class="field"><label for="fD">District</label><select id="fD"><option value="">All districts</option><option ${F.district === 'Gasabo' ? 'selected' : ''}>Gasabo</option></select></div>
    <div class="field"><label for="fSe">Sector</label><select id="fSe"><option value="">All sectors</option><option ${F.sector === 'Gikomero' ? 'selected' : ''}>Gikomero</option></select></div>
    <div class="field"><label for="fC">Cell</label><select id="fC" ${cells.length ? '' : 'disabled title="Cell boundaries are not loaded yet"'}><option value="">${cells.length ? 'All cells' : 'Not available'}</option>${cells.map((c) => `<option ${F.cell === c.name ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select></div>
    <div class="field"><label for="fSo">Data source</label><select id="fSo"><option value="">All sources</option>${[['earth_observation', 'Earth observation'], ['iot', 'IoT nodes'], ['meteorology', 'Meteorology'], ['entomology', 'Entomology'], ['drone', 'Drone records']].map(([k, l]) => `<option value="${k}" ${F.source === k ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
    <div class="field"><label for="fEv">Evidence status</label><select id="fEv"><option value="">Any status</option>${Object.entries(st.boot.status_labels).map(([k, l]) => `<option value="${k}" ${F.evidence === k ? 'selected' : ''}>${l}</option>`).join('')}</select></div>
    <button type="button" class="btn ghost" id="fReset">${icon('reset')}Reset</button>
  </form>
  <div id="ovBody"></div>`;
  mountRefresh(el.querySelector('#ovRefresh'));
  const read = () => { F.start = v('fS'); F.end = v('fE'); F.province = v('fP'); F.district = v('fD'); F.sector = v('fSe'); F.cell = v('fC'); F.source = v('fSo'); F.evidence = v('fEv'); };
  const v = (id) => document.getElementById(id).value;
  el.querySelector('#ovF').addEventListener('change', () => { read(); load(); });
  el.querySelector('#fReset').addEventListener('click', () => { Object.keys(F).forEach((k) => { F[k] = ''; }); render(el, st); });

  // The 7/14-day buttons redraw only the zone card, so filters, map and scroll position stay put.
  const getZones = (h) => api.get(`/api/zones/risk?h=${h}&limit=5`).catch(() => null);
  function paintZones(z, h, loading = false) {
    const host = document.getElementById('ovZones');
    if (!host) return;
    host.innerHTML = zonesHTML(z, h, loading);
    host.querySelectorAll('#ovH button').forEach((b) => b.addEventListener('click', () => pickHorizon(+b.dataset.h)));
  }
  async function pickHorizon(h) {
    if (h === st.h) return;
    setHorizon(h);
    const host = document.getElementById('ovZones');
    host.setAttribute('aria-busy', 'true');
    host.querySelectorAll('#ovH button').forEach((b) => b.setAttribute('aria-pressed', String(+b.dataset.h === h)));
    const z = await getZones(h);
    if (st.h !== h || !host.isConnected) return;   // a later click or another page took over
    host.removeAttribute('aria-busy');
    paintZones(z, h);
    host.querySelector(`#ovH [data-h="${h}"]`)?.focus({ preventScroll: true });
  }

  async function load() {
    const body = document.getElementById('ovBody');
    const [o, ol, g20] = await Promise.all([api.get(`/api/overview?${qs()}`), api.get('/api/outlook'), api.get('/api/map/grid20').catch(() => null)]);
    const c = o.counts, cov = o.coverage;
    const where = cov.onboarded ? '' : `<div class="note warn" style="margin-bottom:18px">${icon('info')} <b>${esc(cov.area)} is not onboarded.</b> ${esc(cov.note)}</div>`;
    body.innerHTML = `${where}${dailyHTML(g20)}<div id="ovZones" style="margin-bottom:18px"></div>${g20?.available ? `<details style="margin:-6px 0 18px"><summary class="hint" style="cursor:pointer">${siteSummary(ol)}</summary>${outlookHTML(ol)}</details>` : outlookHTML(ol)}
    <div class="stats">
      ${stat('Geographic coverage', cov.onboarded ? `${cov.operational_sectors} sector` : null, cov.onboarded ? 'Gikomero, Gasabo District. Pilot only.' : '', 'map')}
      ${stat('Registered monitoring locations', c.registered_locations, cov.onboarded && !F.cell ? `${cov.sites_in_sector} inside the sector, ${cov.sites_outside_sector} around it` : '', 'pin')}
      ${stat('Environmental observations held', c.environmental_observations, 'Radar passes, station days and sensor readings', 'layers', 'blue')}
      ${stat('Inspections pending', c.inspections_pending, '', 'cliplist', 'amber')}
      ${stat('Verified water habitats', c.verified_water, 'Water confirmed by a reviewed field visit', 'droplet', 'blue')}
      ${stat('Confirmed positive habitats', c.confirmed_positive, 'Anopheles larvae found by dipping', 'alert', 'terra')}
      ${stat('Interventions authorised', c.interventions_authorised, '', 'shield')}
      ${stat('Treatments completed', c.treatments_completed, '', 'check')}
      ${stat('Follow-up due', c.follow_up_due, 'Treated, with no follow-up scheduled', 'replay', 'amber')}
    </div>
    <p class="hint" style="margin:10px 2px 18px">${esc(o.scope)}. Counts are taken from records. Where none exist the figure reads "${esc(o.no_data_label)}".</p>
    <div class="grid g-main">
      ${card('Surveillance area', '<div class="map-host"><div class="map mid" id="ovMap" role="region" aria-label="Map preview of the surveillance area"></div></div>', { flush: true, sub: 'Gikomero Sector boundary and monitoring locations', foot: `<span>Sector boundary: geoBoundaries, from NISR 2012. Cell boundaries are not loaded.</span><a href="#/map">Open full map ${icon('arrow')}</a>` })}
      <div class="grid" style="align-content:start">
        ${card('Action required', o.actions.length ? o.actions.map((a) => `<a class="action-row ${a.tone}" href="${a.route}"><span class="n">${a.n}</span><span class="t">${esc(a.label)}</span>${icon('chevR')}</a>`).join('') : empty('Nothing needs attention', st.user.authenticated ? 'No task, review or approval is waiting for your role.' : 'Sign in to see tasks for your role.', 'check'), { flush: true })}
        ${card('Data freshness', o.freshness.map((f) => `<div class="fresh-row"><span class="nm">${esc(f.name)}</span>${pill(f.label)}<span class="d">${f.last_observation ? `Latest record ${fmt.date(f.last_observation.slice(0, 10))}` : 'No records received'} · ${f.mode === 'historical' ? 'historical archive, no live connection' : 'recorded in RINDA'}</span></div>`).join('') || empty('No source selected'), { flush: true, sub: 'Each source has its own status', foot: '<span>RINDA is not real-time. Historical means a stored archive.</span>' })}
      </div>
    </div>
    <div class="grid g-2" style="margin-top:18px">
      ${card('Evidence status of inspected locations', Object.keys(o.status_counts).length ? `<div class="list">${Object.entries(o.status_counts).map(([k, n]) => `<div><span>${opStatus(k, o.status_labels[k])}</span><b>${n}</b></div>`).join('')}</div>` : empty('No field activity recorded', 'Statuses appear once inspections are assigned and observations recorded.'), { flush: true })}
      ${card('Forecast status', `<p style="margin:0;color:var(--ink-2)">Forecasts are shown as research-only leads on the surveillance map. They are not counted above and never authorise treatment.</p>`)}
    </div>`;
    // the ranking can take a while on a server that has just started, so the rest of the page does not wait for it
    const h = st.h, zh = document.getElementById('ovZones');
    paintZones(null, h, true);
    getZones(h).then((z) => { if (st.h === h && zh.isConnected) paintZones(z, h); });
    drawMap(st, o, cells);
    drawOutlook(ol);
  }

  async function drawMap(st2, o, cellList) {
    map?.remove();
    map = makeMap('ovMap', { zoom: 12 });
    const b = await api.get('/api/geo/boundaries');
    const sector = L.geoJSON(b.sector, { style: { color: css('--brand'), weight: 2.5, fillColor: css('--brand'), fillOpacity: 0.04 }, interactive: false }).addTo(map);
    L.geoJSON({ type: 'FeatureCollection', features: b.cells }, {
      style: (f) => ({ color: css('--sage'), weight: 1.5, dashArray: '4 4', fillColor: css('--sage'), fillOpacity: F.cell === f.properties.name ? 0.28 : 0.05 }),
      onEachFeature: (f, l) => {
        const info = cellList.find((c) => c.name === f.properties.name);
        l.bindTooltip(`<b>${esc(f.properties.name)} Cell</b><br>${info?.n_sites ?? 0} monitoring locations`, { sticky: true });
        l.on('click', () => { F.cell = F.cell === f.properties.name ? '' : f.properties.name; document.getElementById('fC').value = F.cell; load(); });
      },
    }).addTo(map);
    st2.boot.sites.forEach((s) => L.circleMarker([s.latitude, s.longitude], { radius: 2.2, weight: 0, fillColor: css('--ink-3'), fillOpacity: 0.55, interactive: false }).addTo(map));
    if (o.coverage.onboarded) map.fitBounds(sector.getBounds(), { padding: [16, 16] });
    else map.setView([-1.94, 29.87], 8);
  }

  await load();
}

// ------------------------------------------------------------------ daily 20 m outlook
function dailyHTML(g) {
  if (!g) return '';
  const day = (iso) => new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
  if (!g.available) return `<section class="card" style="margin-bottom:18px;padding:16px 18px"><b>Daily new-water outlook</b><p class="nodata" style="margin:6px 0 0">${esc(g.message)}</p></section>`;
  const f = g.candidates.features.map((x) => x.properties);
  const inland = f.filter((p) => p.zone === 'inland').length;
  return `<section class="card" style="margin-bottom:18px;padding:16px 18px;display:grid;gap:8px">
    <div style="display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;align-items:baseline">
      <b>Daily new-water outlook · ${day(g.days[0].date)} to ${day(g.days[g.days.length - 1].date)}</b>
      ${pill(g.state === 'Forecast stale' ? 'Stale' : 'Current').replace(/>[^<]+</, `>Issued ${esc(day(g.issue_date))}<`)}</div>
    <div style="display:flex;gap:18px;flex-wrap:wrap;align-items:baseline"><span style="font-family:var(--serif);font-size:30px;font-weight:600">${f.length}</span>
      <span>place${f.length === 1 ? '' : 's'} where new water may form in the next 7 to 14 days${inland ? `, ${inland} of them inland (check on foot)` : ''}.</span></div>
    <div style="display:flex;gap:4px;flex-wrap:wrap">${g.days.map((d) => `<span class="pill Historical" title="${d.candidate_cells} candidate 20 m cells">${esc(day(d.date))}: ${d.candidate_cells} cells</span>`).join('')}</div>
    <p class="hint" style="margin:0">Predicted from the radar pass of ${esc(day(g.last_pass))}. Places to inspect, not confirmed breeding sites. <a href="#/map">Open the map ${icon('arrow')}</a></p>
  </section>`;
}

// ------------------------------------------------------------------ outlook
const long = (s) => new Date(s + 'T00:00:00').toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
function outlookHTML(ol) {
  const hz = (x) => `<div class="ol-h"><div class="ol-k">Next ${x.horizon} days · to ${fmt.date(x.target_date)}</div>
    <div class="ol-n">${x.potential_signal}<small> of ${fmt.n(x.locations)} locations with a potential new-water signal</small></div>
    <p>${esc(x.text)}</p>
    <div class="ol-tags">${pill(x.state === 'Forecast stale' ? 'Stale' : 'Current')}<span class="hint">${x.evidence_insufficient} cannot be classified · ${x.potential_signal_in_sector} of the signals are inside the sector${x.model_trained_to ? ` · model last refitted ${fmt.date(x.model_trained_to)}` : ''}</span></div>
    ${x.top.length ? `<details class="tech"><summary>Locations with a signal</summary><div>${x.top.map((t) => `<a href="#/dossier?id=${t.site_id}" class="badge" title="score ${t.probability}${t.in_sector ? '' : ' · outside the sector'}">${t.site_id}</a>`).join(' ')}</div></details>` : ''}</div>`;
  const w = ol.weather;
  const tone = { warn: 'warn', info: '' };
  return `<section class="card outlook" style="margin-bottom:22px">
    <div class="card-h"><h3>Outlook · ${long(ol.today)}</h3><span class="sub">Research forecast. Predicts radar-detected surface water, not mosquito breeding.</span></div>
    <div class="card-b"><div class="ol-grid">${ol.horizons.map(hz).join('')}
      <div class="ol-h"><div class="ol-k">Weather forecast</div>
        ${w ? `<div class="ol-n">${w.rain_7d_mm}<small> mm of rain forecast over 7 days · ${w.wet_days_7d} wet days</small></div>
          <div class="chart" id="olRain" style="height:112px"></div>
          <p class="hint" style="margin:6px 0 0">${w.rain_8_14d_mm != null ? `Days 8 to 14: ${w.rain_8_14d_mm} mm, ${w.wet_days_8_14d} wet days. ` : ''}${esc(w.source)}, retrieved ${esc((w.retrieved_utc || '').slice(0, 10))}. ${esc(w.note)}</p>`
    : `<p class="nodata" style="margin:8px 0 0">No data available. No weather forecast has been retrieved.</p>`}</div></div>
      <div class="ol-guide">${ol.guidance.map((g) => `<div class="ol-g ${tone[g.tone]}"><b>${esc(g.action)}</b><span class="n">${g.n}</span><span>${esc(g.text)}</span></div>`).join('')}</div>
      ${ol.note ? `<p class="hint" style="margin:12px 0 0">${esc(ol.note)}</p>` : ''}</div></section>`;
}
function drawOutlook(ol) {
  const w = ol.weather;
  if (!w || !document.getElementById('olRain')) return;
  chart('olRain', { grid: { left: 30, right: 6, top: 8, bottom: 20 }, xAxis: { type: 'category', data: w.days.map((d) => d.date.slice(8)), axisLabel: { fontSize: 10 } }, yAxis: { type: 'value', minInterval: 1, axisLabel: { fontSize: 10 } },
    tooltip: { trigger: 'axis', formatter: (p) => `${w.days[p[0].dataIndex].date}<br>${p[0].value} mm forecast` },
    series: [{ type: 'bar', barMaxWidth: 10, data: w.days.map((d) => d.rain_mm), itemStyle: { color: css('--s-2'), borderRadius: [2, 2, 0, 0] } }] });
}
