// Ask RINDA: a question panel that answers from RINDA's live records and links each answer to a map view.
// It is on every page: a floating button opens it beside the page; on the map it opens as a pane over the map's
// right edge. Both share one conversation, which survives page changes and map re-renders, so its state lives here.
// Only links into RINDA (#/...) are rendered as links. Server: server/assistant.py. The "Update forecast" control
// (server/refresh.py) sits in the panel header and on the Overview.
import { api, esc, icon, toast } from './ui.js';

const S = { open: false, cid: null, items: [], busy: false, status: null, settings: null, draft: '' };
const SUGGEST = ['Which zones face the highest risk this week, and why?', 'What should field teams inspect this week?',
  'Is the forecast up to date?', 'How reliable are these forecasts?'];

// minimal, safe Markdown: escape everything, then allow **bold**, lists, line breaks and internal links only
function md(text) {
  let h = esc(text);
  const links = [];
  const keep = (label, url) => { links.push(`<a href="${url.replace(/"/g, '%22')}" class="ask-link">${label}</a>`); return `\u0000${links.length - 1}\u0000`; };
  h = h.replace(/\[([^\]]{1,120})\]\(\s*-?\s*(#\/[^)\s]{1,600})\)/g, (_, t, u) => keep(t, u));   // tolerates "(-#/..." from the model
  // a bare address the model wrote as text, with or without brackets, still opens the map
  h = h.replace(/\[?(#\/(?:map|dossier|research|assurance)\?[^\s<\]]{1,600}|#\/(?:research|assurance|overview))\]?/g, (_, u) => keep(u.startsWith('#/map') ? 'Open on the map' : 'Open', u));
  h = h.replace(/\u0000(\d+)\u0000/g, (_, i) => links[+i]);
  h = h.replace(/\*\*([^*]{1,200})\*\*/g, '<b>$1</b>');
  const lines = h.split('\n');
  let out = '', inList = false, table = [];
  const flushTable = () => {           // a Markdown table, if the model writes one anyway
    if (!table.length) return;
    const rows = table.filter((r) => !/^\|?\s*:?-{2,}/.test(r)).map((r) => r.replace(/^\||\|$/g, '').split('|').map((c) => c.trim()));
    out += `<div class="ask-tbl"><table>${rows.map((r, i) => `<tr>${r.map((c) => (i ? `<td>${c}</td>` : `<th>${c}</th>`)).join('')}</tr>`).join('')}</table></div>`;
    table = [];
  };
  for (const ln of lines) {
    if (/^\s*\|.*\|\s*$/.test(ln)) { if (inList) { out += '</ul>'; inList = false; } table.push(ln.trim()); continue; }
    flushTable();
    const m = ln.match(/^\s*(?:[-*]|\d+\.)\s+(.*)$/);
    if (m) { if (!inList) { out += '<ul>'; inList = true; } out += `<li>${m[1]}</li>`; continue; }
    if (inList) { out += '</ul>'; inList = false; }
    out += ln.trim() ? `<p>${ln}</p>` : '';
  }
  flushTable();
  return out + (inList ? '</ul>' : '');
}

const panes = () => [...document.querySelectorAll('.askpane')];

function paintPane(root) {
  const log = root.querySelector('.ask-log');
  if (!log) return;
  log.innerHTML = S.items.length ? S.items.map((m) => m.role === 'user'
    ? `<div class="ask-q">${esc(m.text)}</div>`
    : `<div class="ask-a">${md(m.text)}${m.error ? `<p class="ask-err">${esc(m.error)}</p>` : ''}</div>`).join('')
    : `<div class="ask-empty"><p>Ask which zones face the highest risk and why, what teams should inspect, how current the data is, or about any location. Answers come from RINDA's own records and link to the map.</p>
       <div class="ask-sugg">${SUGGEST.map((q) => `<button class="btn sm ghost" data-q="${esc(q)}">${esc(q)}</button>`).join('')}</div></div>`;
  if (S.status) log.insertAdjacentHTML('beforeend', `<div class="ask-status">${esc(S.status)}…</div>`);
  log.scrollTop = log.scrollHeight;
  log.querySelectorAll('[data-q]').forEach((b) => b.addEventListener('click', () => ask(b.dataset.q)));
  const send = root.querySelector('.ask-send');
  if (send) send.disabled = S.busy || !S.settings?.enabled || !S.settings?.signed_in;
}
const paint = () => panes().forEach(paintPane);

async function ask(q) {
  q = (q || '').trim();
  if (!q || S.busy) return;
  S.busy = true; S.status = 'Thinking'; S.draft = '';
  S.items.push({ role: 'user', text: q });
  const a = { role: 'assistant', text: '' };
  S.items.push(a);
  panes().forEach((p) => { const i = p.querySelector('.ask-in'); if (i) i.value = ''; });
  paint();
  try {
    const r = await fetch('/api/v1/assistant/ask', { method: 'POST', credentials: 'same-origin',
      headers: { 'X-RINDA': '1', 'content-type': 'application/json' }, body: JSON.stringify({ question: q, conversation_id: S.cid }) });
    if (!r.ok) { let m = `Request failed (${r.status})`; try { const j = await r.json(); m = j.error?.message || j.detail || m; } catch { /* not JSON */ } throw new Error(m); }
    const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf('\n\n')) >= 0) {
        const line = buf.slice(0, i); buf = buf.slice(i + 2);
        if (!line.startsWith('data: ')) continue;
        const ev = JSON.parse(line.slice(6));
        if (ev.type === 'start') S.cid = ev.conversation_id;
        else if (ev.type === 'status') S.status = ev.text;
        else if (ev.type === 'text') { a.text += ev.text; S.status = null; }
        else if (ev.type === 'error') a.error = ev.message;
        else if (ev.type === 'done') { S.cid = ev.turns_left > 0 ? ev.conversation_id : null; }
        paint();
      }
    }
    if (!a.text && !a.error) a.error = 'No answer was returned.';
  } catch (e) { a.error = e.message; S.cid = null; }
  S.busy = false; S.status = null;
  paint();
}

// ------------------------------------------------------------------ Update forecast
const RF = { s: null, timer: null, wasRunning: false };

function refreshHTML(s, compact) {
  if (!s) return '';
  const running = s.status === 'running' || s.status === 'scheduled_running';
  const dates = `Site forecast issued ${esc(s.site_forecast_latest_issue || '–')}${s.daily_outlook_issue ? ` · daily outlook ${esc(s.daily_outlook_issue)} (radar pass ${esc(s.daily_outlook_radar_pass)})` : ''}`;
  let line = dates;
  if (running) line = `${s.status === 'scheduled_running' ? 'The 06:00 update is running' : 'Updating'}: ${esc(s.phase || 'starting')}${s.step ? ` (step ${s.step} of ${s.steps})` : ''}. About ${s.typical_minutes} minutes in all; you can keep working.`;
  else if (s.status === 'done' && RF.wasRunning) line = `Forecast updated. ${dates}. <a href="" class="rf-reload">Show the new forecast</a>`;
  else if (s.status === 'failed') line = `<span class="ask-err">${esc(s.message || 'The last update failed.')}</span> ${dates}`;
  const btn = s.can_run ? `<button class="btn sm ${compact ? 'ghost' : 'primary'} rf-run" ${running || !s.available ? 'disabled' : ''} title="${esc(s.available ? 'Download new satellite passes and weather, then issue a new forecast' : s.reason)}">${icon('replay')}${running ? 'Updating…' : 'Update forecast'}</button>` : '';
  return `<div class="rf ${running ? 'running' : ''}">${btn}<span class="rf-line">${line}</span>${!s.available && s.can_run ? `<span class="hint">${esc(s.reason)}</span>` : ''}</div>`;
}

function paintRefresh() {
  document.querySelectorAll('[data-refresh]').forEach((el) => {
    el.innerHTML = refreshHTML(RF.s, el.dataset.refresh === 'compact');
    el.querySelector('.rf-run')?.addEventListener('click', runRefresh);
    el.querySelector('.rf-reload')?.addEventListener('click', (e) => { e.preventDefault(); location.reload(); });
  });
}

async function pollRefresh() {
  clearTimeout(RF.timer);
  try { RF.s = await api.get('/api/forecast/refresh'); } catch (e) { return; }
  const running = RF.s.status === 'running' || RF.s.status === 'scheduled_running';
  if (running) RF.wasRunning = true;
  if (!running && RF.wasRunning && RF.s.status === 'done') toast('Forecast updated. Reload to see the new issue.');
  paintRefresh();
  if (running) RF.timer = setTimeout(pollRefresh, 10000);
}

async function runRefresh() {
  try { RF.s = await api.post('/api/forecast/refresh'); RF.wasRunning = true; toast('Forecast update started. It takes about 15 minutes.'); }
  catch (e) { toast(e.message, true); }
  paintRefresh();
  RF.timer = setTimeout(pollRefresh, 5000);
}

// A host element for the control on any page: <div data-refresh></div> (or data-refresh="compact").
export function mountRefresh(el, compact = false) {
  el.dataset.refresh = compact ? 'compact' : 'full';
  paintRefresh();
  pollRefresh();         // always re-read: who may press the button changes with sign-in
}

// After sign-in or sign-out: what the panel and the button may do depends on the account.
export function onAuthChanged() {
  RF.s = null; RF.wasRunning = false;
  paintRefresh();
  loadSettings();
  pollRefresh();
}

// ------------------------------------------------------------------ panes
function paneHTML(id, floating) {
  return `<aside class="askpane${floating ? ' floating' : ''}" id="${id}" ${S.open ? '' : 'hidden'} aria-label="Ask RINDA">
    <header><div><h3>Ask RINDA</h3><span class="hint ask-note"></span></div>
      <div style="display:flex;gap:4px"><button class="icon-btn ask-new" title="New conversation" aria-label="New conversation">${icon('reset')}</button>
      <button class="icon-btn ask-close" aria-label="Close">${icon('x')}</button></div></header>
    <div class="ask-refresh" data-refresh="compact"></div>
    <div class="ask-log" aria-live="polite"></div>
    <form class="ask-form"><textarea class="ask-in" rows="2" maxlength="1000" placeholder="Ask anything about the risk, the data or a place…" aria-label="Your question"></textarea>
      <button class="btn primary ask-send" type="submit">Ask</button></form></aside>`;
}

function wire(pane, setOpen) {
  pane.querySelector('.ask-close').addEventListener('click', () => setOpen(false));
  pane.querySelector('.ask-new').addEventListener('click', () => { if (!S.busy) { S.items = []; S.cid = null; paint(); } });
  pane.querySelector('.ask-form').addEventListener('submit', (e) => { e.preventDefault(); ask(pane.querySelector('.ask-in').value); });
  const input = pane.querySelector('.ask-in');
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask(e.target.value); } });
  input.addEventListener('input', (e) => { S.draft = e.target.value; });
  input.value = S.draft;
  paintPane(pane);
  noteSettings(pane);
  paintRefresh();
}

async function loadSettings() {
  try { S.settings = await api.get('/api/assistant/status'); } catch (e) { toast(e.message, true); }
  panes().forEach(noteSettings);
  paint();
}

function noteSettings(pane) {
  const note = pane.querySelector('.ask-note');
  if (!note || !S.settings) return;
  note.textContent = !S.settings.enabled ? S.settings.reason : !S.settings.signed_in ? 'Sign in to ask questions.'
    : S.settings.mode === 'records' ? 'Short answers read straight from RINDA\'s records'
    : `Answers from RINDA's records · questions are sent to ${S.settings.sends_to}`;
}

// On the map: toggle button in the map tools and a pane over the map's right edge. Called on every map render.
export async function mountAssistant(ws, toolsEl) {
  document.getElementById('askPaneG')?.setAttribute('hidden', '');
  toolsEl.insertAdjacentHTML('afterbegin', `<button class="icon-btn ask-toggle" id="askToggle" aria-label="Ask RINDA" title="Ask RINDA" aria-expanded="${S.open}">${icon('search')}</button>`);
  ws.insertAdjacentHTML('beforeend', paneHTML('askPane', false));
  const pane = ws.querySelector('#askPane');
  const setOpen = (v) => { S.open = v; pane.hidden = !v; ws.querySelector('#askToggle').setAttribute('aria-expanded', String(v)); if (v) pane.querySelector('.ask-in').focus(); };
  ws.querySelector('#askToggle').addEventListener('click', () => setOpen(!S.open));
  wire(pane, setOpen);
  if (!S.settings) loadSettings();
  if (!RF.s) pollRefresh();
}

// Everywhere else: a floating "Ask RINDA" button and a panel beside the page. Called once at start-up.
export function mountGlobalAssistant() {
  if (document.getElementById('askPaneG')) return;
  document.body.insertAdjacentHTML('beforeend', `<button class="ask-fab" id="askFab" aria-label="Ask RINDA" aria-expanded="false">${icon('search')}<span>Ask RINDA</span></button>${paneHTML('askPaneG', true)}`);
  const fab = document.getElementById('askFab');
  const pane = document.getElementById('askPaneG');
  const onMap = () => (location.hash.replace(/^#\/?/, '').split('?')[0] || '') === 'map';
  const sync = () => {
    fab.hidden = onMap() || S.open;
    pane.hidden = onMap() || !S.open;
    fab.setAttribute('aria-expanded', String(S.open));
  };
  const setOpen = (v) => { S.open = v; sync(); if (v && !onMap()) pane.querySelector('.ask-in').focus(); };
  fab.addEventListener('click', () => setOpen(true));
  window.addEventListener('hashchange', () => { sync(); paint(); });
  wire(pane, setOpen);
  sync();
  loadSettings();
  pollRefresh();
}
