// Twig console. Every value from the server is treated as untrusted text:
// the DOM is built with textContent only (no innerHTML).
import { mountExchange, exchangeUtterance, exchangeVoiceState, openCapsule } from './exchange.js';
import { mountPalette } from './palette.js';
import { mountCast, openCast } from './cast.js';
import { field, ticker, tickerSet } from './viz.js';
import { startMotion, calm, live, valueOf } from './motion.js';
import { $, h } from './dom.js';
import { token, forget, whoIs, toLogin, contrast, setContrast, initContrast } from './session.js';
import { mountNav } from './shell.js';
const state = { token: token(), me: null, run: null, es: null, pendingConfirm: null };
const L = { // spoken / shown phrases, per language
  'en-IN': { succeeded: 'Done.', failed: 'It failed.', waiting_approval: 'Waiting for your approval.', running: 'Working on it.',
    confirm: (s) => `Say confirm to approve ${s}.`, approved: 'Approved.', heard: 'Heard', none: 'Nothing to approve.' },
  'hi-IN': { succeeded: 'काम पूरा हुआ।', failed: 'काम विफल रहा।', waiting_approval: 'आपकी मंज़ूरी का इंतज़ार है।', running: 'काम जारी है।',
    confirm: (s) => `${s} को मंज़ूरी देने के लिए "पुष्टि" कहें।`, approved: 'मंज़ूरी दे दी।', heard: 'सुना', none: 'मंज़ूरी के लिए कुछ नहीं।' },
  'ta-IN': { succeeded: 'முடிந்தது.', failed: 'தோல்வியடைந்தது.', waiting_approval: 'உங்கள் ஒப்புதலுக்காக காத்திருக்கிறது.', running: 'நடைபெறுகிறது.',
    confirm: (s) => `${s} ஒப்புதல் அளிக்க "உறுதி" என்று சொல்லுங்கள்.`, approved: 'ஒப்புதல் அளிக்கப்பட்டது.', heard: 'கேட்டது', none: 'ஒப்புதலுக்கு எதுவும் இல்லை.' },
};
const APPROVE_WORDS = /\b(approve|yes approve)\b|मंज़ूर|मंजूर|ஒப்புதல்/i;
const CONFIRM_WORDS = /\b(confirm|yes)\b|पुष्टि|हाँ|உறுதி|ஆம்/i;
const lang = () => $('#lang').value;
const t = (k, ...a) => { const v = (L[lang()] || L['en-IN'])[k]; return typeof v === 'function' ? v(...a) : v; };

async function api(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${state.token}`, ...(opts.headers || {}) } });
  const body = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
  if (r.status === 401) { forget(); toLogin(here(), 'expired'); }
  if (!r.ok) { const e = new Error(body.error || `HTTP ${r.status}`); e.status = r.status; throw e; }
  return body;
}
const flash = (msg) => { $('#flash').textContent = msg || ''; };

// ---------------------------------------------------------------- session ---
// Health drives the header pill and the status bar. Values only, as reported.
async function refreshHealth() {
  const hz = await fetch('/api/health').then((r) => r.json()).catch(() => null);
  state.health = hz;
  const led = $('#foot-led');
  if (!hz) { led.className = 'led'; led.textContent = 'server unreachable'; $('#health').textContent = 'offline'; return null; }
  const n = hz.targets;
  led.className = `led ${hz.kill_switch ? '' : 'on'}`;
  led.textContent = hz.kill_switch ? 'KILL SWITCH ON: every experiment is stopped' : `${n} target${n === 1 ? '' : 's'} attached · kill switch off`;
  $('#foot-schema').textContent = `store schema ${hz.schema}`;
  $('#health').classList.toggle('alarm', !!hz.kill_switch);
  if (hz.kill_switch) $('#health').textContent = 'KILL SWITCH ON';
  else if (!state.es || state.es.readyState !== 1) $('#health').textContent = `${n} target${n === 1 ? '' : 's'}`;
  return hz;
}
// ----------------------------------------------------------------- routes ---
// Each view has an address (#/cast, #/run/ID), so a refresh, a bookmark or the
// sign-in page's "next" brings a person back to the same place. Moving between
// views adds a history entry; the first address on arrival replaces the bare one.
const ROUTES = { home: 'show-home', exchange: 'show-exchange', cast: 'show-cast', graph: 'show-graph', metrics: 'show-metrics' };
const here = () => `/console${location.hash}`;
function address(hash) {
  if (location.hash === hash) return;
  if (location.hash && location.hash !== '#') history.pushState(null, '', hash); else history.replaceState(null, '', hash);
}
function route() {
  const m = /^#\/(?:run\/([\w-]{1,64})|(\w+))$/.exec(location.hash);
  if (m && m[1]) return openRun(m[1]);
  const b = m && ROUTES[m[2]] && $(`#${ROUTES[m[2]]}`);
  if (b && !b.hidden) return b.click();
  history.replaceState(null, '', '#/home');      // an unknown or hidden view: replace it, so Back never returns to it
  return home();
}
addEventListener('popstate', () => { if (state.me) route(); });
// The top navigation marks the current view, and the address follows it.
function nav(id) {
  document.querySelectorAll('#topnav button').forEach((b) => b.setAttribute('aria-current', b.id === id ? 'page' : 'false'));
  const r = Object.keys(ROUTES).find((k) => ROUTES[k] === id);
  if (r) address(`#/${r}`);
}

// The console renders only for a token the server accepts; anyone else goes
// to the sign-in page, which brings them back to this address afterwards.
async function boot() {
  if (!state.token) return toLogin(here());
  const [res] = await Promise.all([whoIs(state.token), refreshHealth()]);
  if (res.status === 401) { forget(); return toLogin(here(), 'expired'); }
  if (!res.me) {
    $('#app').hidden = false;
    $('#view').replaceChildren(h('div', { class: 'card' }, h('h2', {}, 'The server could not be reached'),
      h('p', { class: 'err' }, res.offline ? 'Check that the console is running, then reload.' : `It answered ${res.status}${res.error ? `: ${res.error}` : ''}.`),
      h('button', { type: 'button', onclick: () => location.reload() }, 'Reload')));
    return;
  }
  state.me = res.me;
  $('#app').hidden = false; $('#signout').hidden = false; $('#topnav').hidden = false; mountNav($('#topnav'), null, false); $('#palette-btn').hidden = false;
  $('#who').textContent = `${state.me.name} · ${state.me.roles.join(', ')}`;
  $('#mic').hidden = !state.me.capabilities['ui.voice'];
  $('#show-graph').hidden = !state.me.capabilities['ui.graph'];
  if (!state.me.perms.includes('intent')) { $('#q').disabled = true; $('#go').disabled = true; $('#q').placeholder = 'Your role can view but not start work.'; }
  await Promise.all([loadRuns(), loadApprovals(), loadPresence()]);
  stream();
  setInterval(() => { loadPresence(); refreshHealth(); }, 15000);
  route();
}
$('#signout').addEventListener('click', () => { forget(); location.replace('/login?why=signed_out'); });

async function loadRuns() {
  const ul = $('#runs');
  try {
    const runs = await api('/api/runs');
    ul.replaceChildren(...(runs.length ? runs.map((r) => h('li', {}, h('button', { 'aria-current': state.run === r.id ? 'true' : 'false', onclick: () => openRun(r.id) },
      h('span', { class: `state ${r.state}` }, r.state), ' ', r.intent.slice(0, 60), h('small', {}, `${r.kind} · ${r.channel}${r.lang ? ' · ' + r.lang : ''} · ${r.created_by.replace('user:', '')}`))))
      : [h('li', { class: 'muted' }, 'No runs yet.')]));
  } catch (e) { ul.replaceChildren(h('li', { class: 'err' }, e.message)); }
}
async function loadApprovals() {
  try { const a = await api('/api/approvals'); $('#ap-count').textContent = a.length; return a; } catch { return []; }
}
async function loadPresence() {
  try { const p = await api('/api/presence'); $('#presence').replaceChildren(...p.map((n) => h('li', {}, n))); } catch { /* shown via health */ }
}

// ------------------------------------------------------------------ stream ---
// The bearer token never goes in a URL: fetch a single-use ticket first. A
// ticket cannot be reused, so on error we close and reconnect with a new one.
let retry = 0;
async function stream() {
  if (state.es) state.es.close();
  let ticket;
  try { ticket = (await api('/api/stream-ticket', { method: 'POST', body: '{}' })).ticket; } catch (e) {
    $('#health').textContent = 'reconnecting…'; retry = Math.min(retry + 1, 6);
    return setTimeout(stream, 500 * 2 ** retry);
  }
  state.es = new EventSource(`/api/stream?ticket=${encodeURIComponent(ticket)}`);
  state.es.onmessage = (m) => {
    const e = JSON.parse(m.data);
    const li = h('li', {}, h('time', {}, new Date(e.t / 1e6).toLocaleTimeString()), `${e.ev}${e.subject ? ' · ' + e.subject : ''}${e.actor ? ' · ' + e.actor : ''}${e.error ? ' · ' + e.error : ''}`);
    $('#feed').prepend(li); while ($('#feed').children.length > 120) $('#feed').lastChild.remove();
    dispatchEvent(new CustomEvent('twig:event', { detail: e }));   // the Cast view listens
    if (e.run && e.run === state.run) refreshSoon();
    if (['intent', 'run_state', 'approval_requested', 'approval_decided'].includes(e.ev)) { loadRuns(); loadApprovals(); }
    if (e.ev === 'run_state' && e.run === state.run) speak(t(e.subject) || e.subject);
    if (e.ev === 'approval_requested' && e.run === state.run) speak(t('waiting_approval'));
  };
  state.es.onerror = () => {
    $('#health').textContent = 'reconnecting…'; $('#health').classList.remove('live'); state.es.close(); retry = Math.min(retry + 1, 6);
    setTimeout(stream, 500 * 2 ** retry);
  };
  state.es.onopen = () => { retry = 0; $('#health').classList.add('live'); if (!(state.health && state.health.kill_switch)) $('#health').textContent = 'live'; };
}
let pending = null;
const refreshSoon = () => { clearTimeout(pending); pending = setTimeout(() => state.run && openRun(state.run, true), 250); };

// ------------------------------------------------------------------ intent ---
$('#intent').addEventListener('submit', (e) => { e.preventDefault(); submit($('#q').value, 'text'); });
async function submit(text, channel) {
  text = (text || '').trim(); if (!text) return flash('Type or say what you want to do.');
  flash(''); $('#go').disabled = true; $('#view').replaceChildren(h('div', { class: 'card muted' }, 'Planning…'));
  try {
    const r = await api('/api/intent', { method: 'POST', body: JSON.stringify({ text, channel, lang: lang().slice(0, 2) === 'en' ? null : { 'hi-IN': 'Hindi', 'ta-IN': 'Tamil' }[lang()] }) });
    state.run = r.run.id; render(r.view); loadRuns(); $('#q').value = '';
  } catch (err) { $('#view').replaceChildren(errorCard(err)); }
  finally { $('#go').disabled = !state.me.perms.includes('intent'); }
}
async function openRun(id, quiet) {
  state.run = id; state.voiceRoute = null; nav(null); address(`#/run/${id}`); if (!quiet) $('#view').replaceChildren(h('div', { class: 'card muted' }, 'Loading…'));
  try { const r = await api(`/api/runs/${id}`); if (quiet) calm(() => render(r.view, r.run)); else render(r.view, r.run); } catch (err) { $('#view').replaceChildren(errorCard(err)); }
}
const errorCard = (err) => h('div', { class: 'card' }, h('h2', {}, err.status === 403 ? 'Not allowed' : 'Something went wrong'), h('p', { class: 'err' }, err.message));

// -------------------------------------------------------------- components ---
const R = {
  header: (p, run) => h('div', { class: 'card' }, h('div', {}, h('span', { class: `state ${p.state}` }, p.state), ' ', h('span', { class: 'muted' }, p.subtitle)),
    h('h1', { style: 'font-size:20px;margin:6px 0' }, p.title),
    h('div', { class: 'row' },
      run && run.id ? h('button', { type: 'button', class: 'ghost', onclick: () => openCast({ replay: run.id }) }, 'Replay in Cast') : null,
      run && ['running', 'waiting_approval'].includes(p.state) && state.me.perms.includes('cancel') ? h('button', { class: 'reject', onclick: () => act(`/api/runs/${run.id}/cancel`, {}) }, 'Cancel run') : null)),
  approval: (p) => {
    const can = state.me.perms.includes('approve');
    const reason = h('input', { placeholder: 'reason (optional)', 'aria-label': 'Reason' });
    return h('div', { class: 'card approval', role: 'region', 'aria-label': 'Approval required' },
      h('h2', {}, p.role === 'review' ? 'Human review required' : 'Approval required'),
      h('p', {}, h('strong', {}, p.summary.skill || ''), ' by agent ', h('strong', {}, p.summary.agent || 'verifier'), ' — ', p.summary.purpose || p.summary.review || ''),
      h('pre', {}, JSON.stringify(p.summary.args || p.summary.result || {}, null, 1)),
      can ? h('div', { style: 'display:flex;gap:8px' }, reason,
        h('button', { onclick: () => act(`/api/approvals/${p.id}`, { decision: 'approve', reason: reason.value }) }, 'Approve'),
        h('button', { class: 'reject', onclick: () => act(`/api/approvals/${p.id}`, { decision: 'reject', reason: reason.value }) }, 'Reject'))
        : h('p', { class: 'muted' }, 'You can see this request but your role cannot approve it.'));
  },
  error: (p) => h('div', { class: 'card', role: 'alert' }, h('strong', { class: 'err' }, `Step ${p.step} failed`), h('pre', {}, p.message)),
  table: (p) => h('div', { class: 'card' }, h('h2', {}, p.title || ''), p.rows.length ? h('table', {}, h('thead', {}, h('tr', {}, ...p.columns.map((c) => h('th', { scope: 'col' }, c)))),
    h('tbody', {}, ...p.rows.map((r) => h('tr', {}, ...r.map((c) => h('td', {}, fmt(c))))))) : h('p', { class: 'muted' }, 'Nothing to show.')),
  metrics: (p) => h('div', { class: 'card' }, h('h2', {}, p.title || ''), h('div', { class: 'tiles' }, ...p.items.map((i) => h('div', { class: 'tile' }, h('div', { class: 'v' }, fmt(i.value)), h('div', { class: 'l' }, i.label))))),
  verdicts: (p) => h('div', { class: 'card' }, h('h2', {}, 'Comparison (paired switchback blocks on the target)'), h('table', {},
    h('thead', {}, h('tr', {}, ...['experiment', 'flag', 'control → treatment', 'pairs', 'Δ metric', 'p', 'p (always valid)', 'trips', 'verdict'].map((c) => h('th', { scope: 'col' }, c)))),
    h('tbody', {}, ...p.rows.map((r) => h('tr', {}, h('td', {}, r.id), h('td', {}, r.key), h('td', {}, `${r.control} → ${r.treatment}`), h('td', {}, r.pairs), h('td', {}, fmt(r.delta)),
      h('td', {}, fmtP(r.p)), h('td', {}, fmtP(r.p_always_valid)), h('td', {}, r.trips), h('td', { class: `verdict ${r.verdict}` }, r.verdict.replaceAll('_', ' '))))))),
  quality: (p) => h('div', { class: 'card' }, h('h2', {}, 'Data quality'), h('p', {}, `dataset ${p.dataset} · score ${p.quality.toFixed(2)}`),
    h('div', { class: 'meter', role: 'meter', 'aria-valuemin': 0, 'aria-valuemax': 1, 'aria-valuenow': p.quality, 'aria-label': 'quality' }, h('span', { style: `width:${Math.round(p.quality * 100)}%` })),
    p.review ? h('p', { class: 'err' }, p.review) : null,
    p.issues.length ? h('ul', {}, ...p.issues.map((i) => h('li', {}, `${i.kind}${i.line ? ' @L' + i.line : ''}${i.detail ? ': ' + i.detail : ''}`))) : h('p', { class: 'muted' }, 'No issues: hash chain verified, schema known, complete.')),
  incidents: (p) => h('div', { class: 'card' }, h('h2', {}, `Incidents (${p.items.length})`), p.items.length ? h('ul', {}, ...p.items.map((i) =>
    h('li', { style: 'margin-bottom:8px' }, h('span', { class: `sev ${i.severity}` }, `${i.severity === 'critical' ? '⛔' : i.severity === 'major' ? '⚠' : 'ℹ'} ${i.severity}`), ' ', h('strong', {}, i.title),
      h('div', {}, i.cause), h('div', { class: 'muted' }, `evidence lines ${i.lines.join(', ')} · next: ${i.actions.join('; ')}`))))
    : h('p', { class: 'muted' }, 'No incidents in this log.')),
  answer: (p) => h('div', { class: 'card' }, h('h2', {}, 'Answer'), h('p', { style: 'white-space:pre-wrap' }, p.text),
    p.sources.length ? h('p', { class: 'muted' }, 'Sources: ', ...p.sources.map((s) => `[${s.id}] ${s.title}  `)) : null,
    p.invalid.length ? h('p', { class: 'err' }, `Unverified citations: ${p.invalid.join(', ')}`) : null),
  steps: (p) => h('div', { class: 'card' }, h('h2', {}, 'Execution'), h('table', {}, h('thead', {}, h('tr', {}, ...['step', 'agent', 'skill', 'state', 'tries', 'error'].map((c) => h('th', { scope: 'col' }, c)))),
    h('tbody', {}, ...p.steps.map((s) => h('tr', {}, h('td', {}, s.id), h('td', {}, s.agent), h('td', {}, h('code', {}, s.skill)), h('td', {}, h('span', { class: `state ${s.state}` }, s.state)), h('td', {}, s.attempts), h('td', { class: 'err' }, s.error || '')))))),
  graph: (p) => graphCard(p),
  timeline: (p) => h('div', { class: 'card' }, h('h2', {}, 'Timeline'), h('ol', {}, ...p.events.map((e) => h('li', {}, JSON.stringify(e))))),
};
// p-values are never shown as 0 (the analyser floors them at 1e-300)
const fmtP = (p) => typeof p !== 'number' ? '–' : p <= 1e-300 ? '< 1e-300' : p < 1e-4 ? p.toExponential(1) : p.toPrecision(3);
const fmt = (v) => v === null || v === undefined ? '–' : typeof v === 'number' ? (Math.abs(v) > 0 && (Math.abs(v) < 1e-3 || Math.abs(v) >= 1e6) ? v.toExponential(2) : Number.isInteger(v) ? v : v.toFixed(3)) : typeof v === 'object' ? JSON.stringify(v) : String(v);

function render(view, run) {
  const out = view.components.map((c) => (R[c.type] ? R[c.type](c.props, run || { id: view.run }) : null)).filter(Boolean);
  if (run || view.run) out.push(commentsCard(run || { id: view.run, comments: [] }));
  $('#view').replaceChildren(...out);
}
async function act(path, body) {
  const rid = state.run;      // the run this decision was made on; the person may have moved on by the time it returns
  try { await api(path, { method: 'POST', body: JSON.stringify(body) }); flash(''); if (rid && state.run === rid) openRun(rid, true); loadApprovals(); }
  catch (e) { flash(e.status === 409 ? `Someone else decided first: ${e.message}` : e.message); }
}
function commentsCard(run) {
  const ta = h('textarea', { 'aria-label': 'Comment' });
  return h('div', { class: 'card comments' }, h('h2', {}, 'Discussion'),
    ...(run.comments || []).map((c) => h('p', {}, h('strong', {}, c.author.replace('user:', '')), h('span', { class: 'muted' }, ` · ${new Date(c.t * 1000).toLocaleTimeString()}`), h('br'), c.text)),
    state.me.perms.includes('comment') ? h('div', {}, ta, h('button', { onclick: () => ta.value.trim() && act(`/api/runs/${run.id}/comments`, { text: ta.value }) }, 'Comment')) : null);
}

// -------------------------------------------------------------- graph view ---
const TYPES = ['device', 'flag', 'variant', 'experiment', 'dataset', 'app', 'run', 'procedure'];
function graphCard(p) {
  const W = 760, H = 420, n = p.nodes.length;
  const pos = {}; const types = [...new Set(p.nodes.map((x) => x.type))].sort((a, b) => TYPES.indexOf(a) - TYPES.indexOf(b));
  types.forEach((ty, ti) => { const ring = p.nodes.filter((x) => x.type === ty);
    ring.forEach((x, i) => { const r = 60 + ti * 38, a = (2 * Math.PI * i) / ring.length + ti * 0.5; pos[x.id] = [W / 2 + r * Math.cos(a) * 1.6, H / 2 + r * Math.sin(a)]; }); });
  const color = (ty) => `var(--s${(TYPES.indexOf(ty) >= 0 ? TYPES.indexOf(ty) : 7) + 1})`;
  const tip = $('.tip') || document.body.appendChild(h('div', { class: 'tip', role: 'tooltip' }));
  const show = (ev, text) => { tip.textContent = text; tip.style.display = 'block'; tip.style.left = `${ev.clientX + 12}px`; tip.style.top = `${ev.clientY + 12}px`; };
  const hide = () => { tip.style.display = 'none'; };
  const xs = Object.values(pos).map((q) => q[0]), ys = Object.values(pos).map((q) => q[1]);
  const x0 = Math.min(...xs, W / 2) - 20, y0 = Math.min(...ys, H / 2) - 20;
  const vw = Math.max(...xs, W / 2) - x0 + 200, vh = Math.max(...ys, H / 2) - y0 + 20;
  const svg = h('svg', { viewBox: `${x0} ${y0} ${vw} ${vh}`, width: '100%', style: `max-height:${Math.max(220, vh * 1.2)}px`, role: 'img', 'aria-label': `Knowledge graph: ${n} entities, ${p.edges.length} facts` },
    ...p.edges.filter((e) => e.to && pos[e.from] && pos[e.to]).map((e) => h('line', { class: 'edge', x1: pos[e.from][0], y1: pos[e.from][1], x2: pos[e.to][0], y2: pos[e.to][1],
      onmousemove: (ev) => show(ev, `${e.from} —${e.rel}→ ${e.to}\nsource ${e.source} · confidence ${e.confidence}`), onmouseleave: hide })),
    ...p.nodes.map((x) => h('g', { tabindex: 0, onmousemove: (ev) => show(ev, `${x.type}: ${x.label}\n${p.edges.filter((e) => e.from === x.id && !e.to).map((e) => `${e.rel} = ${JSON.stringify(e.value)}`).join('\n')}`), onmouseleave: hide },
      h('circle', { cx: pos[x.id][0], cy: pos[x.id][1], r: x.id === p.focus ? 9 : 6, fill: color(x.type), stroke: 'var(--surface)', 'stroke-width': 2 }),
      h('text', { x: pos[x.id][0] + 10, y: pos[x.id][1] + 4 }, x.label.length > 28 ? x.label.slice(0, 27) + '…' : x.label))));
  return h('div', { class: 'card' }, h('h2', {}, 'Knowledge graph (currently valid facts)'),
    h('div', { class: 'legend' }, ...types.map((ty) => h('span', {}, h('i', { style: `background:${color(ty)}` }), ty))), svg,
    h('details', {}, h('summary', {}, `Facts as a table (${p.edges.length})`), h('table', {}, h('thead', {}, h('tr', {}, ...['subject', 'relation', 'object / value', 'memory', 'source', 'confidence'].map((c) => h('th', { scope: 'col' }, c)))),
      h('tbody', {}, ...p.edges.map((e) => h('tr', {}, h('td', {}, e.from), h('td', {}, e.rel), h('td', {}, e.to || JSON.stringify(e.value)), h('td', {}, e.memory), h('td', {}, e.source), h('td', {}, e.confidence)))))),
  );
}

$('#show-graph').addEventListener('click', async () => { state.run = null; state.voiceRoute = null; nav('show-graph'); try { render({ components: [{ type: 'graph', props: { ...(await api('/api/graph')), focus: null } }] }); } catch (e) { $('#view').replaceChildren(errorCard(e)); } });
// Metrics: from the journal, re-read every 15 s while the view is open; a
// changed figure counts to its new value, nothing else moves.
let stopMetrics = null, metricsGen = 0;
function metricsView(m) {
  const items = [['task completion', m.task_completion_rate], ['retries', m.retries], ['dead letters', m.dead_letters], ['policy denials', m.policy_denials],
    ['injection flags', m.injection_suspected], ['human decisions', m.human_interventions], ['approvals pending', m.approvals_pending], ['facts (current)', m.kg.facts_current], ['journal events', m.journal.n]]
    .map(([label, value]) => ({ label, value }));
  return { components: [{ type: 'metrics', props: { title: 'Observed behaviour (from the journal)', items } },
    { type: 'table', props: { title: 'Tools', columns: ['tool', 'calls', 'ok', 'avg ms'], rows: m.tools.map((x) => [x.tool, x.calls, x.ok, x.avg_ms]) } },
    { type: 'table', props: { title: 'Runs by state', columns: ['state', 'runs'], rows: Object.entries(m.runs) } },
    { type: 'table', props: { title: 'Recent datasets', columns: ['dataset', 'device', 'quality', 'events'], rows: m.datasets.map((d) => [d.id, d.device, d.quality, d.events]) } }] };
}
$('#show-metrics').addEventListener('click', async () => {
  state.run = null; state.voiceRoute = null; nav('show-metrics');
  const gen = ++metricsGen;
  if (stopMetrics) { stopMetrics(); stopMetrics = null; }
  try {
    let shown = JSON.stringify(metricsView(await api('/api/metrics')));
    if (gen !== metricsGen) return;                    // a newer click (or view) took over
    render(JSON.parse(shown));
    // the refresher stops as soon as the view shows anything it did not render
    let mine = $('#view').firstElementChild;
    const ours = () => gen === metricsGen && $('#view').firstElementChild === mine && $('#show-metrics').getAttribute('aria-current') === 'page';
    const stop = live($('#view'), 15000, async () => {
      if (!ours()) { stop(); return; }
      const next = JSON.stringify(metricsView(await api('/api/metrics')));
      if (next === shown || !ours()) return;
      shown = next; calm(() => render(JSON.parse(next))); mine = $('#view').firstElementChild;
    });
    stopMetrics = stop;
  } catch (e) { $('#view').replaceChildren(errorCard(e)); }
});
$('#show-approvals').addEventListener('click', async () => { const a = await loadApprovals(); if (a.length) openRun(a[0].run_id); else flash(t('none')); });

// ------------------------------------------------------------------- voice ---
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
let rec = null;
function speak(text) {
  if (!('speechSynthesis' in window) || !text || !state.voiceOn) return;
  const u = new SpeechSynthesisUtterance(text); u.lang = lang();
  const v = speechSynthesis.getVoices().find((x) => x.lang === lang()); if (v) u.voice = v;
  speechSynthesis.cancel(); speechSynthesis.speak(u);
}
// One recogniser for the whole console. It listens only between a click on a
// microphone button and the next click (or the end of speech): no background
// listening. Audio stays in the browser; only the final text is sent.
const VOICE_ERRORS = {
  'not-allowed': 'Microphone permission was denied. Allow it in the browser’s site settings, or type instead.',
  'service-not-allowed': 'Speech recognition is blocked by the browser or its policy. Type instead.',
  'no-speech': 'No speech heard. Click the microphone and try again.',
  'audio-capture': 'No microphone was found. Type instead.',
  network: 'The browser’s speech service is unreachable. Type instead.',
};
const voiceState = () => ({ supported: !!SR, listening: !!rec });
function setListening(on) { $('#mic').setAttribute('aria-pressed', on ? 'true' : 'false'); exchangeVoiceState(on); }
function toggleVoice() {
  if (!SR) { flash('This browser has no speech recognition; use Chrome or Edge, or type.'); return; }
  if (rec) { rec.stop(); return; }
  rec = new SR(); rec.lang = lang(); rec.interimResults = true; rec.continuous = true; state.voiceOn = true;
  setListening(true);
  rec.onspeechstart = () => speechSynthesis.cancel(); // barge-in: the user talks over the assistant
  rec.onresult = async (ev) => {
    let interim = '';
    for (let i = ev.resultIndex; i < ev.results.length; i++) {
      const r = ev.results[i], text = r[0].transcript.trim();
      if (!r.isFinal) { interim += text; continue; }
      if (state.voiceRoute === 'exchange') { await exchangeUtterance(text, true); continue; }
      $('#voice-line').textContent = `${t('heard')}: “${text}”`;
      await onUtterance(text);
    }
    if (interim) { if (state.voiceRoute === 'exchange') exchangeUtterance(interim, false); else $('#voice-line').textContent = `… ${interim}`; }
  };
  rec.onerror = (e) => flash(VOICE_ERRORS[e.error] || `voice: ${e.error}`);
  rec.onend = () => { rec = null; setListening(false); };
  try { rec.start(); } catch (e) { rec = null; setListening(false); flash(`voice: ${e.message}`); }
}
$('#mic').addEventListener('click', toggleVoice);
async function onUtterance(text) {
  if (state.pendingConfirm && CONFIRM_WORDS.test(text)) {
    const id = state.pendingConfirm; state.pendingConfirm = null;
    await act(`/api/approvals/${id}`, { decision: 'approve', reason: 'confirmed by voice' }); speak(t('approved')); return;
  }
  if (APPROVE_WORDS.test(text)) {
    const a = (await loadApprovals()).filter((x) => !state.run || x.run_id === state.run);
    if (!a.length) { speak(t('none')); return; }
    if (!state.me.perms.includes('approve')) { speak('Your role cannot approve.'); return; }
    state.pendingConfirm = a[0].id; speak(t('confirm', a[0].step_id)); return;
  }
  $('#q').value = text; submit(text, 'voice');
}
$('#lang').addEventListener('change', () => { if (rec) { rec.stop(); } });
// ------------------------------------------------------------------- home ---
// The front door: what Twig is, what you can ask, and live numbers only.
const EXAMPLES = ['is kalman better than ema?', 'why was filter rolled back on car-17?', 'roll out filter=kalman'];
// Everything on it is fetched from the API and refreshed in place every 10 s
// while it is on screen; a value that changed counts to its new figure.
async function homeData() {
  const [hz, m, xs, cast] = await Promise.all([refreshHealth(), api('/api/metrics').catch(() => null), api('/api/exchange/summary').catch(() => null), api('/api/cast?n=1500').catch(() => null)]);
  const n = hz ? hz.targets : 0, runs = m ? Object.values(m.runs).reduce((a, b) => a + b, 0) : null, kill = !!(hz && hz.kill_switch);
  const waiting = m ? m.approvals_pending : null, rate = m && typeof m.task_completion_rate === 'number' ? `${Math.round(m.task_completion_rate * 100)} %` : '—';
  const items = [
    { k: 'Targets attached', v: n, cls: 'good' }, { k: 'Kill switch', v: kill ? 'ON' : 'off', cls: kill ? 'bad' : 'good' },
    m && { k: 'Runs', v: runs }, m && { k: 'Approvals pending', v: waiting, cls: waiting ? 'sim' : '' }, m && { k: 'Task completion', v: rate },
    m && { k: 'Policy denials', v: m.policy_denials }, m && { k: 'Injection flags', v: m.injection_suspected, cls: m.injection_suspected ? 'bad' : '' },
    m && { k: 'Facts (current)', v: m.kg.facts_current }, m && { k: 'Journal events', v: m.journal.n },
    xs && { k: 'Capsules here', v: xs.counts.mine }, xs && { k: 'Capsules received', v: xs.counts.received },
  ].filter(Boolean);
  const doors = {
    'show-exchange': [xs ? xs.counts.mine + xs.counts.received : '—', xs ? `${xs.counts.mine} here · ${xs.counts.received} received` : 'share an experiment with its evidence'],
    'show-cast': [cast ? cast.characters.length : '—', cast ? `characters · ${cast.links.reduce((a, l) => a + l.n, 0)} handoffs` : 'who did what, from the journal'],
    'show-approvals': [waiting ?? '—', 'waiting for a person'],
    'show-graph': [m ? m.kg.facts_current : '—', 'currently valid facts'],
    'show-metrics': [m ? m.journal.n : '—', 'journal events, from the record'],
  };
  return { m, n, kill, waiting, items, doors };
}
async function home() {
  state.run = null; state.voiceRoute = null; nav('show-home');
  const d = await homeData();
  const canRun = state.me.perms.includes('intent');
  const ro = (style, k, v, alarm) => h('div', { class: `readout${alarm ? ' alarm' : ''}`, style, 'data-k': k }, k, h('b', {}, String(v)));
  const stage = h('div', { class: 'stage' }, h('canvas', { 'aria-hidden': 'true' }),
    ro('right:14px;top:16px', 'Targets attached', d.n),
    ro('right:14px;top:50%', 'Kill switch', d.kill ? 'ON' : 'off', d.kill),
    d.m ? ro('left:14px;bottom:40px', 'Approvals pending', d.waiting, false) : null,
    h('p', { class: 'caption' }, 'The texture is decorative. The figures are live.'));
  const door = (id, k) => h('button', { class: 'door', 'data-door': id, onclick: () => $(`#${id}`).click() }, h('span', { class: 'k' }, k), h('span', { class: 'n' }, String(d.doors[id][0])), h('span', { class: 'd' }, d.doors[id][1]));
  let tk = ticker(h, d.items, 'Live status');
  // approvals come first: a person deciding is what lets anything reach a target
  const waitText = (n) => `${n} waiting for a person · review ${n === 1 ? 'it' : 'them'}`;
  const wait = h('button', { type: 'button', class: 'waiting', hidden: !d.waiting, onclick: () => $('#show-approvals').click() }, waitText(d.waiting || 0));
  const hero = h('section', { class: 'card hero frame', 'aria-label': 'Home' },
    h('div', { class: 'copy' },
      h('span', { class: 'kicker' }, '// ', h('b', {}, 'Console'), ` · ${state.me.name} · ${state.me.roles.join(', ')} `, h('span', { class: 'plus', 'aria-hidden': 'true' }, '+')),
      h('h1', { class: 'display' }, 'Ask the loop.', h('br'), h('em', {}, 'It answers with evidence.')),
      h('p', { class: 'lede' }, canRun ? 'Type or speak an intent above, or start from an example. Anything that touches a target waits for an approver.'
        : 'Your role can follow every run and read the evidence and the cast, but not start work.'),
      wait,
      h('div', { class: 'chips' }, ...EXAMPLES.map((x) => h('button', { class: 'chip', disabled: !canRun, onclick: () => { $('#q').value = x; submit(x, 'text'); } }, h('span', { class: 'mono' }, '›'), x)))),
    stage, tk);
  const doors = h('div', { class: 'doors' },
    door('show-exchange', 'TWIG Exchange'), door('show-cast', 'Cast'), door('show-approvals', 'Approvals'),
    ...(state.me.capabilities['ui.graph'] ? [door('show-graph', 'Knowledge graph')] : []),
    door('show-metrics', 'Metrics'));
  $('#view').replaceChildren(hero, doors);
  field(stage.querySelector('canvas'));
  live(hero, 10000, async () => {
    const f = await homeData();
    if (!hero.isConnected) return;
    const set = (el, v) => { if (el && valueOf(el) !== String(v)) el.textContent = String(v); };
    calm(() => {
      for (const r of stage.querySelectorAll('.readout[data-k]')) {
        const k = r.dataset.k, v = k === 'Targets attached' ? f.n : k === 'Kill switch' ? (f.kill ? 'ON' : 'off') : f.waiting;
        if (v !== null && v !== undefined) set(r.querySelector('b'), v);
        if (k === 'Kill switch') r.classList.toggle('alarm', f.kill);
      }
      if (!tickerSet(tk, f.items)) { const nt = ticker(h, f.items, 'Live status'); tk.replaceWith(nt); tk = nt; }
      wait.hidden = !f.waiting; if (f.waiting && wait.textContent !== waitText(f.waiting)) wait.textContent = waitText(f.waiting);
      for (const b of doors.querySelectorAll('[data-door]')) { const [n, txt] = f.doors[b.dataset.door]; set(b.querySelector('.n'), n); set(b.querySelector('.d'), txt); }
    });
  });
}
$('#show-home').addEventListener('click', home);
mountExchange({ $, h, api, state, flash, speak, lang, toggleVoice, voiceState, openRun, nav, calm, live });
mountCast({ $, h, api, state, nav, openRun, calm, live });
initContrast($('#contrast'));
mountPalette({ $, h, api, state, openRun, openCast, openCapsule, submit, setContrast: (v) => setContrast(v, $('#contrast')), contrast });
startMotion();
boot();
