// TWIG Exchange UI. Mounted by app.js, which passes its helpers in: one DOM
// builder (textContent only, never innerHTML), one API client, and the single
// voice stack (one recogniser, one speak()). Every value from the server,
// and above all every field of someone else's capsule, is rendered as text.
import { worldMap, ticker, tickerSet } from './viz.js';
import { valueOf } from './motion.js';

let X; // { $, h, api, state, flash, speak, lang, toggleVoice, voiceState, openRun, nav, calm, live }
const LADDER = ['IMPORTED', 'INSPECTED', 'COMPATIBILITY_CHECKED', 'REPRODUCED', 'LOCALLY_VALIDATED'];
const LADDER_LABEL = ['Imported', 'Inspected', 'Compatible', 'Reproduced', 'Validated here'];
const UI = {
  'en-IN': { listen: 'Listening… speak now', idle: 'Tap to talk', heard: 'Heard', confirm: 'Confirm', cancel: 'Cancel', send: 'Ask',
    ask: 'Ask the Exchange assistant', head: ['Ask the Exchange ', 'why.'], thinking: 'Thinking…', waiting: 'Waiting for your yes',
    placeholder: 'share my last experiment · find kalman · can I run this? · reproduce it',
    flow: ['Ask', 'Preview', 'Confirm', 'Approve', 'Target decides'] },
  'hi-IN': { listen: 'सुन रहा हूँ… बोलिए', idle: 'बोलने के लिए दबाएँ', heard: 'सुना', confirm: 'पुष्टि करें', cancel: 'रद्द करें', send: 'पूछें',
    ask: 'Exchange सहायक से पूछें', head: ['Exchange से पूछिए, ', 'क्यों।'], thinking: 'सोच रहा हूँ…', waiting: 'आपकी हाँ का इंतज़ार',
    placeholder: 'मेरा पिछला प्रयोग साझा करो · kalman प्रयोग खोजो · इसे दोहराओ',
    flow: ['पूछें', 'पूर्वावलोकन', 'पुष्टि', 'मंज़ूरी', 'टारगेट तय करे'] },
  'ta-IN': { listen: 'கேட்கிறேன்… பேசுங்கள்', idle: 'பேச அழுத்தவும்', heard: 'கேட்டது', confirm: 'உறுதிசெய்', cancel: 'ரத்து', send: 'கேள்',
    ask: 'Exchange உதவியாளரிடம் கேளுங்கள்', head: ['Exchange-இடம் ', 'ஏன் என்று கேளுங்கள்.'], thinking: 'யோசிக்கிறேன்…', waiting: 'உங்கள் ஒப்புதலுக்காக',
    placeholder: 'என் கடைசி சோதனையைப் பகிர் · kalman தேடு · மீண்டும் இயக்கு',
    flow: ['கேள்', 'முன்னோட்டம்', 'உறுதி', 'ஒப்புதல்', 'இலக்கு முடிவு'] },
};
const u = (k) => (UI[X.lang()] || UI['en-IN'])[k];
const can = (p) => X.state.me.perms.includes(p);
const ex = { focus: null, summary: null, devices: [], pending: null, lastCapsule: null, base: 'idle', stage: 'ask', timer: 0, geo: null };

export function mountExchange(helpers) {
  X = helpers;
  X.$('#show-exchange').addEventListener('click', () => openExchange());
  X.$('#lang').addEventListener('change', relabel);
}
const put = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false && k !== ''));
// Navigating clears the previous view's message; a new one is set after.
const view = (...cards) => { X.state.run = null; X.state.voiceRoute = 'exchange'; X.nav('show-exchange'); if (cards[0] && !cards[0].classList.contains('muted')) X.flash(''); put(X.$('#view'), ...cards); };
const card = (title, ...kids) => X.h('section', { class: 'card', 'aria-label': title }, X.h('h2', {}, title), ...kids);
const err = (e) => X.h('p', { class: 'err', role: 'alert' }, e.message || String(e));
const fmt = (v) => (v === null || v === undefined ? '—' : typeof v === 'number' ? (Math.abs(v) < 0.01 && v !== 0 ? v.toExponential(2) : +v.toFixed(3)) : String(v));
const table = (cols, rows) => X.h('table', {}, X.h('thead', {}, X.h('tr', {}, ...cols.map((c) => X.h('th', { scope: 'col' }, c)))),
  X.h('tbody', {}, ...rows.map((r) => X.h('tr', {}, ...r.map((c) => X.h('td', {}, c instanceof Node ? c : fmt(c)))))));
const badge = (src, simulated) => X.h('span', { class: `src ${simulated ? 'sim' : 'qnx'}` }, simulated ? (src === 'declared_only' ? 'REPORT ONLY — unverifiable' : src === 'host_test_double' ? 'TEST DOUBLE' : 'SIMULATION — not QNX') : 'QNX target (per ledger)');
const busy = (btn, p) => { btn.disabled = true; return p.finally(() => { btn.disabled = false; }); };
const kicker = (...parts) => X.h('span', { class: 'kicker' }, X.h('span', {}, '//'), ...parts.flatMap((p, i) => { const el = p instanceof Node ? p : X.h('span', {}, p); return i ? [X.h('span', {}, '·'), el] : [el]; }), X.h('span', { class: 'plus', 'aria-hidden': 'true' }, '+'));
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + 's'}`;
const scrollTo = (label) => { const el = X.$(`section[aria-label="${label}"]`); if (el) { el.scrollIntoView({ behavior: 'smooth', block: 'start' }); const f = el.querySelector('input,button,textarea'); if (f) f.focus({ preventScroll: true }); } };

function download(filename, text) {
  const a = X.h('a', { href: URL.createObjectURL(new Blob([text], { type: 'application/json' })), download: filename });
  document.body.append(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

// ------------------------------------------------------------- dashboard --
export async function openExchange(note) {
  view(X.h('div', { class: 'card muted' }, 'Loading Exchange…'));
  try {
    const [s, devs, geo] = await Promise.all([X.api('/api/exchange/summary'), X.api('/api/exchange/devices'), X.api('/api/geo?land=1')]);
    ex.summary = s; ex.devices = devs; ex.geo = geo;
    const c = s.counts;
    const net = mapPanel(geo);
    let tk = ticker(X.h, exItems(s, devs), 'Exchange status');
    const tiles = X.h('div', { class: 'tiles', style: 'margin:-2px 0 14px' }, ...exTiles(c)
      .map(([l, v, k]) => X.h('div', { class: `tile ${k || ''}`, 'data-k': l }, X.h('div', { class: 'v' }, String(v)), X.h('div', { class: 'l' }, l))));
    view(
      X.h('section', { class: 'card hero frame', 'aria-label': 'TWIG Exchange' },
        X.h('div', { class: 'copy' },
          kicker(X.h('b', {}, 'TWIG Exchange'), 'evidence', 'trust'),
          X.h('h1', { class: 'display' }, 'Evidence travels.', X.h('br'), 'Authority ', X.h('em', {}, 'stays local.')),
          X.h('p', { class: 'lede' }, 'Share an experiment as one sealed file that carries its own on-target evidence. The recipient recomputes the verdict and reads where it ran from the ledger itself, never runs it automatically, and reproduces it under their own approver and guardrail.'),
          X.h('div', { class: 'cta' },
            X.h('button', { onclick: () => scrollTo('Share an experiment') }, 'Share an experiment'),
            X.h('button', { class: 'ghost', onclick: () => scrollTo('Import a capsule') }, 'Import a capsule'),
            X.h('button', { class: 'ghost', onclick: () => { const i = X.$('#x-say'); if (i) { i.scrollIntoView({ behavior: 'smooth', block: 'center' }); i.focus({ preventScroll: true }); } } }, 'Ask why')),
          X.h('div', { class: 'legend', style: 'margin-top:18px', 'aria-label': 'Map legend' },
            X.h('span', {}, X.h('i', { class: 'site-hq' }), 'QNX HQ'),
            X.h('span', {}, X.h('i', { class: 'site-office' }), 'QNX office'),
            X.h('span', {}, X.h('i', { class: 'site-lab' }), 'lab'),
            X.h('span', {}, X.h('i', { class: 'site-eng' }), 'engineering centre'),
            X.h('span', {}, X.h('i', { class: 'here' }), 'this installation'),
            X.h('span', {}, X.h('i', { class: 'line', style: 'border-color:var(--shared,#f4ebe1)' }), 'received, not yet reproduced'),
            X.h('span', {}, X.h('i', { class: 'line dash', style: 'border-color:var(--shared,#f4ebe1)' }), 'simulation / unverifiable'),
            X.h('span', {}, X.h('i', { class: 'line', style: 'border-color:var(--qnx-coral,#ff443a)' }), 'validated here'),
            X.h('span', {}, X.h('i', { class: 'line', style: 'border-color:var(--bad,#8c62ff)' }), 'reproduction disagrees'))),
        net.stage,
        tk),
      tiles,
      note ? X.h('p', { class: 'ok', role: 'status' }, note) : null,
      net.panel,
      assistantCard(),
      shareCard(s),
      importCard(),
      listCard('My capsules', s.mine, 'Capsules you created from your own measurements.'),
      listCard('Received', s.received, 'Other people’s claims. None of these is local evidence until you reproduce it.'),
      searchCard());
    net.start();
    // the counts are re-read every 15 s while this view is open and change in place
    X.live(tiles, 15000, async () => {
      const [s2, d2] = await Promise.all([X.api('/api/exchange/summary'), X.api('/api/exchange/devices')]);
      if (!tiles.isConnected) return;
      ex.summary = s2; ex.devices = d2;
      for (const [l, v] of exTiles(s2.counts)) { const t = tiles.querySelector(`[data-k="${CSS.escape(l)}"] .v`); if (t && valueOf(t) !== String(v)) t.textContent = String(v); }
      const items = exItems(s2, d2);
      X.calm(() => { if (!tickerSet(tk, items)) { const nt = ticker(X.h, items, 'Exchange status'); tk.replaceWith(nt); tk = nt; } });
    });
  } catch (e) { view(card('TWIG Exchange', err(e))); }
}
const exTiles = (c) => [['My capsules', c.mine, 'good'], ['Received', c.received, 'x'], ['Need reproduction', c.needs_reproduction],
  ['Validated locally', c.validated_locally, 'good'], ['From QNX ledgers', c.qnx], ['Simulated / unverifiable', c.simulated, 'sim']];
const exItems = (s, devs) => { const c = s.counts; return [
  { k: 'Capsules here', v: c.mine, cls: 'good' }, { k: 'Received', v: c.received }, { k: 'Need reproduction', v: c.needs_reproduction },
  { k: 'Validated locally', v: c.validated_locally, cls: 'good' }, { k: 'From QNX ledgers', v: c.qnx },
  { k: 'Simulated / unverifiable', v: c.simulated, cls: 'sim' }, { k: 'Shareable experiments', v: s.shareable.length },
  { k: 'Targets attached', v: devs.length }, { k: 'Gist publishing', v: s.providers['github-gist'].can_publish ? 'configured' : 'not configured' },
]; };

// The map. Real coastlines, the public QNX sites (each with its source), this
// installation where an approver placed it, and one arc per received capsule
// whose publisher declared a location. A capsule without a declared location
// is listed beside the map, never drawn at an invented place. The view polls
// /api/geo while it is on screen, so new capsules, reproductions and a moved
// site appear without a reload.
function mapPanel(geo) {
  const canvas = X.h('canvas', {});
  const labels = X.h('div', { class: 'globe-labels' });
  const readout = X.h('div', { class: 'readout', style: 'left:12px;top:12px;white-space:pre-line;text-transform:none;line-height:1.45', hidden: true, 'aria-live': 'polite' });
  const saved = localStorage.getItem('twig.map.mode') === 'flat' ? 'flat' : 'globe';
  const modeBtn = (m, text) => X.h('button', { type: 'button', class: 'ghost', 'aria-pressed': String(saved === m), 'data-mode': m,
    onclick: (e) => { localStorage.setItem('twig.map.mode', m); tools.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(b === e.currentTarget))); map && map.setMode(m); } }, text);
  const tools = X.h('div', { class: 'map-tools', role: 'group', 'aria-label': 'Map view', style: 'position:absolute;right:12px;top:12px;z-index:2' }, modeBtn('globe', 'Globe'), modeBtn('flat', 'Flat'));
  const summary = X.h('div', { role: 'img' });
  const empty = X.h('p', { class: 'net-empty' });
  const caption = X.h('p', { class: 'caption' });
  const stage = X.h('div', { class: 'stage map' }, summary, canvas, labels, readout, tools, empty, caption);
  const tray = X.h('div', {}), here = X.h('div', {}), sites = X.h('div', {});
  const panel = card('On the map', X.h('div', { class: 'map-panel' }, here, tray, sites));
  let map = null, timer = 0, sig = '', hereSig = null, asked = 0, applied = 0;

  const fillHere = (g) => {
    // where this installation is
    const hereText = g.here ? `${g.here.label} (${g.here.lat}, ${g.here.lon})${g.here.site_name ? ` · ${g.here.site_name}` : ''}` : 'not set';
    if (can('approve')) {
      const sel = X.h('select', { 'aria-label': 'Place this installation at' }, X.h('option', { value: '' }, 'a QNX site…'),
        ...g.sites.map((x) => X.h('option', { value: x.id, selected: g.here && g.here.site === x.id ? true : null }, `${x.city}, ${x.country} — ${x.name}`)),
        X.h('option', { value: '_custom' }, 'another city…'));
      const lab = X.h('input', { placeholder: 'city', maxlength: 60, 'aria-label': 'City' });
      const lat = X.h('input', { placeholder: 'lat', inputmode: 'decimal', size: 6, 'aria-label': 'Latitude' });
      const lon = X.h('input', { placeholder: 'lon', inputmode: 'decimal', size: 6, 'aria-label': 'Longitude' });
      const custom = X.h('span', { class: 'row', hidden: true }, lab, lat, lon);
      sel.addEventListener('change', () => { custom.hidden = sel.value !== '_custom'; });
      const msg = X.h('span', { class: 'muted', role: 'status' });
      const send = (body) => X.api('/api/geo/here', { method: 'POST', body: JSON.stringify(body) })
        .then(() => refresh(true)).catch((e) => { msg.textContent = e.message; });
      put(here, X.h('h3', {}, 'Where is this installation?'),
        X.h('p', { class: 'muted' }, `Now: ${hereText}. You can set this because you are an approver. It is shown to everyone signed in here and is offered (opt-in) as the location when someone shares a capsule. City precision only; recorded in the journal.`),
        X.h('div', { class: 'row' }, sel, custom,
          X.h('button', { type: 'button', onclick: (ev) => busy(ev.currentTarget, sel.value === '_custom' ? ([lab, lat, lon].every((i) => i.value.trim()) ? send({ label: lab.value, lat: lat.value, lon: lon.value }) : Promise.resolve(msg.textContent = 'type the city, its latitude and its longitude')) : sel.value ? send({ site: sel.value }) : Promise.resolve(msg.textContent = 'choose a site or a city')) }, 'Set'),
          g.here ? X.h('button', { type: 'button', class: 'ghost', onclick: (ev) => busy(ev.currentTarget, send({ clear: true })) }, 'Clear') : null, msg));
    } else {
      put(here, X.h('h3', {}, 'Where is this installation?'), X.h('p', { class: 'muted' }, `${hereText}. An approver sets this.`));
    }
  };
  const fill = (g) => {
    const recv = g.capsules.filter((c) => c.origin === 'imported'), placed = recv.filter((c) => c.location), unplaced = recv.filter((c) => !c.location);
    const cities = new Set(g.sites.map((x) => `${x.city}|${x.country}`)).size;
    summary.setAttribute('aria-label', `World map. ${plural(g.sites.length, 'public QNX site')} in ${plural(cities, 'city', 'cities')}. ` +
      `This installation: ${g.here ? g.here.label : 'not set'}. ${plural(placed.length, 'received capsule')} with a declared location${g.here ? ', each drawn as an arc to here' : ''}; ${unplaced.length} without one.`);
    empty.textContent = !recv.length ? 'No capsule received yet' : placed.length && !g.here ? 'Set where this installation is to draw arcs' : '';
    empty.hidden = !empty.textContent;
    caption.textContent = `Land: Natural Earth · ${g.sites.length} QNX sites from public pages, as of ${g.sites_as_of} · capsule origins are declared by publishers, never verified`;
    // where this installation is: rebuilt only when it changed, so a poll
    // never clears what an approver is typing
    const hs = JSON.stringify(g.here);
    if (hs !== hereSig) { hereSig = hs; fillHere(g); }
    // capsules that cannot be placed
    put(tray, X.h('h3', {}, 'Received without a location'),
      unplaced.length ? X.h('div', { class: 'tray' }, ...unplaced.map((c) => X.h('button', { type: 'button', class: 'chip', onclick: () => openCapsule(c.id) },
        `${c.publisher} · ${c.app || c.title}`, X.h('span', { class: 'mono' }, ` ${c.id.slice(0, 12)}`))))
        : X.h('p', { class: 'muted' }, recv.length ? 'Every received capsule declares a location.' : 'Nothing received yet.'),
      X.h('p', { class: 'notice' }, 'A publisher may leave the location out. Such capsules are not drawn on the map: TWIG never guesses a place.'));
    // the sourced sites
    put(sites, X.h('details', {}, X.h('summary', {}, `Public QNX sites (${g.sites.length}) — sources`),
      X.h('ul', { class: 'site-list' }, ...g.sites.map((x) => X.h('li', {},
        X.h('button', { type: 'button', class: 'linkish', onclick: () => { map && map.focus(x.lat, x.lon); stage.scrollIntoView({ behavior: 'smooth', block: 'center' }); } }, `${x.name}`),
        X.h('span', { class: 'muted' }, ` ${x.city}, ${x.country} · ${x.kind}${x.note ? ` · ${x.note}` : ''} · `),
        X.h('a', { href: x.source, target: '_blank', rel: 'noopener noreferrer' }, new URL(x.source).host)))),
      X.h('p', { class: 'notice' }, g.sites_about)));
  };
  const key = (g) => JSON.stringify([g.here, g.capsules.map((c) => [c.id, c.state, c.location, (c.published || []).length])]);
  const refresh = async (force) => {
    const mine = ++asked;
    try {
      const g = await X.api('/api/geo');
      if (mine < applied) return;                 // a newer response was already applied
      applied = mine;
      const k = key(g);
      if (!force && k === sig) return;
      sig = k; ex.geo = { ...g, land: geo.land };
      fill(g); if (map) map.update(g);
    } catch { /* the next poll retries; the map keeps its last good data */ }
  };
  fill(geo); sig = key(geo);
  return {
    stage, panel,
    start: () => {
      map = worldMap(canvas, labels, geo, { h: X.h, readout, mode: saved, onOpen: (id) => openCapsule(id) });
      clearInterval(ex.mapTimer);
      ex.mapTimer = timer = setInterval(() => { if (!canvas.isConnected) { clearInterval(timer); return; } if (!document.hidden) refresh(false); }, 15000);
    },
  };
}

function listCard(title, rows, help) {
  return card(title, X.h('p', { class: 'muted' }, help), rows.length ? capsuleList(rows) : X.h('p', { class: 'muted' }, 'None yet.'));
}
function capsuleList(rows) {
  return X.h('ul', { class: 'caps' }, ...rows.map((r) => {
    const local = r.origin === 'local', idx = LADDER.indexOf(r.state), bad = r.state === 'REPRODUCTION_DISAGREES';
    return X.h('li', {},
      X.h('span', { class: `dot ${local ? 'local' : bad ? 'disagrees' : ''}`, 'aria-hidden': 'true' }),
      X.h('div', {}, X.h('button', { class: 'link', onclick: () => openCapsule(r.id) }, r.title),
        X.h('div', { class: 'meta' }, [r.app, r.flag && r.control ? `${r.flag}: ${r.control} → ${r.treatment}` : null, r.pairs ? `${r.pairs} pairs` : null].filter(Boolean).join(' · '))),
      badge(r.source, r.simulated),
      X.h('div', {}, X.h('span', { class: `verdict ${r.verdict}` }, (r.verdict || '—').replaceAll('_', ' ')),
        X.h('div', { class: 'meta' }, local ? 'local evidence' : X.h('span', { class: 'minil', title: r.state.replaceAll('_', ' ').toLowerCase(), 'aria-label': `trust here: ${r.state.replaceAll('_', ' ').toLowerCase()}` },
          ...LADDER.map((_, i) => X.h('i', { class: bad ? (i < 4 ? 'on' : 'bad') : i <= idx ? 'on' : '' }))), ' ', local ? '' : r.state.replaceAll('_', ' ').toLowerCase())),
      X.h('span', { class: 'who' }, r.publisher, X.h('br'), local ? 'yours' : 'received'));
  }));
}

function searchCard() {
  const q = X.h('input', { placeholder: 'app, flag, variant, verdict…', 'aria-label': 'Search capsules' });
  const src = X.h('select', { 'aria-label': 'Where it ran' }, ...[['', 'any source'], ['qnx_target', 'QNX ledger'], ['linux_sim', 'linux-sim'], ['host_test_double', 'test double'], ['declared_only', 'report only']].map(([v, l]) => X.h('option', { value: v }, l)));
  const ver = X.h('select', { 'aria-label': 'Verdict' }, ...['', 'SHIP_TREATMENT', 'KEEP_CONTROL', 'REJECT_TREATMENT_GUARDRAIL', 'INCONCLUSIVE'].map((v) => X.h('option', { value: v }, v || 'any verdict')));
  const out = X.h('div', {});
  const go = async (e) => {
    e && e.preventDefault();
    const p = new URLSearchParams({ q: q.value }); if (src.value) p.set('source', src.value); if (ver.value) p.set('verdict', ver.value);
    try { const r = await X.api(`/api/exchange/capsules?${p}`); put(out, r.length ? capsuleList(r) : X.h('p', { class: 'muted' }, 'No capsule matches.')); } catch (e2) { put(out, err(e2)); }
  };
  return card('Search', X.h('form', { class: 'row', onsubmit: go }, q, src, ver, X.h('button', { type: 'submit' }, 'Search')), out);
}

// ----------------------------------------------------------------- share --
function shareCard(s) {
  const body = X.h('div', {});
  if (!can('intent')) body.append(X.h('p', { class: 'muted' }, 'Your role can read capsules but not create them.'));
  else if (!s.shareable.length) body.append(X.h('p', { class: 'muted' }, 'No measured experiment is stored yet. Run one, or create a capsule from an events file: python3 -m twig exchange create EVENTS --exp ID.'));
  else body.append(table(['Experiment', 'Flag', 'Arms', 'Verdict', ''], s.shareable.map((e) => [e.exp, e.flag, `${e.control} → ${e.treatment}`,
    X.h('span', { class: `verdict ${e.verdict}` }, e.verdict), X.h('button', { class: 'ghost', onclick: () => sharePreview(e) }, 'Prepare to share…')])));
  return card('Share an experiment', body);
}

async function sharePreview(e) {
  const pub = X.h('input', { value: X.state.me.name, maxlength: 40, 'aria-label': 'Pseudonym shown to recipients' });
  const title = X.h('input', { placeholder: 'title (optional)', maxlength: 120, 'aria-label': 'Title' });
  const desc = X.h('input', { placeholder: 'what were you testing? (optional; paths, hosts, IPs and secrets are removed)', maxlength: 300, 'aria-label': 'Description' });
  const env = X.h('select', { 'aria-label': 'Where you ran it' }, ...[['', 'environment: from the ledger'], ['qemu', 'QEMU'], ['board', 'board'], ['vm', 'VM'], ['linux-sim', 'linux-sim']].map(([v, l]) => X.h('option', { value: v }, l)));
  const raw = X.h('input', { type: 'checkbox', id: 'x-raw' });
  // Location is opt-in and off by default. "here" is the site an approver set;
  // a typed city is the publisher's own statement. Both are rounded to 0.1
  // degree by the server and shown to recipients as declared, never verified.
  const g = ex.geo || await X.api('/api/geo').catch(() => ({ here: null }));
  const where = X.h('select', { 'aria-label': 'Location to share' }, X.h('option', { value: '' }, 'location: not shared'),
    g.here ? X.h('option', { value: 'here' }, `this installation: ${g.here.label}`) : null, X.h('option', { value: '_custom' }, 'a city I type…'));
  const wl = X.h('input', { placeholder: 'city', maxlength: 60, 'aria-label': 'City to declare' });
  const wa = X.h('input', { placeholder: 'lat', inputmode: 'decimal', size: 6, 'aria-label': 'Latitude to declare' });
  const wo = X.h('input', { placeholder: 'lon', inputmode: 'decimal', size: 6, 'aria-label': 'Longitude to declare' });
  const wcustom = X.h('span', { class: 'row', hidden: true }, wl, wa, wo);
  where.addEventListener('change', () => { wcustom.hidden = where.value !== '_custom'; });
  const loc = () => (where.value === 'here' ? 'here' : where.value === '_custom' ? { label: wl.value, lat: wa.value, lon: wo.value } : undefined);
  const out = X.h('div', {});
  const opts = () => ({ dataset: e.dataset, exp: e.exp, publisher: pub.value, title: title.value || undefined, description: desc.value, environment: env.value || undefined, include_raw: raw.checked, location: loc() });
  // a typed city needs all three fields; say so here rather than send a request the server must refuse
  const incomplete = () => where.value === '_custom' && ![wl, wa, wo].every((i) => i.value.trim());
  const ask = () => { put(out, X.h('p', { class: 'warn', role: 'status' }, 'Type the city, its latitude and its longitude, or choose “location: not shared”.')); (wl.value.trim() ? wa.value.trim() ? wo : wa : wl).focus(); };
  const show = async () => {
    if (incomplete()) return ask();
    try {
      const p = await X.api('/api/exchange/preview', { method: 'POST', body: JSON.stringify(opts()) });
      put(out,
        X.h('p', {}, badge(p.execution.startsWith('SIMULATION') ? 'linux_sim' : 'qnx_target', !p.execution.startsWith('QNX')), ' ', p.execution),
        table(['Shared', 'Detail'], p.shared),
        X.h('p', { class: 'muted' }, `Removed from your text: ${p.removed.length ? p.removed.map((r) => `${r.kind} (${r.field})`).join(', ') : 'nothing'}. Ledger lines withheld for sensitive content: ${p.withheld_ledger_lines.length}. Never included: ${p.excluded.join('; ')}.`),
        X.h('p', { class: 'muted' }, `${(p.bytes / 1024).toFixed(1)} KiB. Nothing has been stored or sent.`),
        X.h('button', { onclick: (ev) => busy(ev.currentTarget, create()) }, 'Create capsule (stays on this machine)'));
    } catch (e2) { put(out, err(e2)); }
  };
  const create = async () => {
    if (incomplete()) return ask();
    try {
      const r = await X.api('/api/exchange/capsules', { method: 'POST', body: JSON.stringify(opts()) });
      ex.lastCapsule = r.capsule_id; openCapsule(r.capsule_id, `Capsule ${r.capsule_id} created. Download it to send by any channel, or publish a link.`);
    } catch (e2) { put(out, err(e2)); }
  };
  view(X.h('section', { class: 'card frame', 'aria-label': `Share ${e.exp}` }, kicker('Share', X.h('b', {}, e.exp)),
    X.h('h1', { class: 'xh' }, 'Preview exactly what leaves this machine.'),
    X.h('p', { class: 'muted' }, 'Raw per-window telemetry is off by default. Nothing is stored or sent until you create the capsule, and creating it sends nothing either.'),
    X.h('div', { class: 'form' }, X.h('label', {}, 'Pseudonym ', pub), X.h('label', {}, 'Title ', title), X.h('label', {}, 'Description ', desc), X.h('label', {}, 'Environment ', env),
      X.h('label', {}, 'Location ', where), wcustom,
      X.h('p', { class: 'notice' }, g.here ? 'Optional. Shared at city precision and labelled “declared, not verified” for recipients; it lets their map draw an arc from you.' : 'Optional. An approver can set where this installation is on the Exchange map; until then you can type a city. Shared at city precision, labelled “declared, not verified”.'),
      X.h('label', { for: 'x-raw', class: 'opt' }, raw, ' include raw per-window telemetry (larger, more revealing)')),
    X.h('div', { class: 'row' }, X.h('button', { class: 'ghost', onclick: show }, 'Preview again'), X.h('button', { class: 'ghost', onclick: () => openExchange() }, 'Back')), out));
  show();
}

// ---------------------------------------------------------------- import --
function importCard() {
  const out = X.h('div', {});
  if (!can('intent')) return card('Import a capsule', X.h('p', { class: 'muted' }, 'Your role can read capsules but not import them.'));
  const file = X.h('input', { type: 'file', accept: '.json,application/json', 'aria-label': 'Capsule file' });
  const paste = X.h('textarea', { placeholder: 'or paste the capsule JSON', 'aria-label': 'Capsule JSON', rows: 3 });
  const url = X.h('input', { placeholder: 'or a gist link: https://gist.github.com/USER/ID', 'aria-label': 'Gist link' });
  const send = async (body) => {
    try {
      const r = await X.api('/api/exchange/import', { method: 'POST', body: JSON.stringify(body) });
      openCapsule(r.capsule_id, r.duplicate ? 'You already had this capsule; the new source was recorded.' : `Imported. Integrity ${r.assessment.integrity}, chain ${r.assessment.chain}, statistics recomputed: ${r.assessment.rederived}. Nothing was run.`);
    } catch (e) { put(out, err(e), e.status === 422 ? X.h('p', { class: 'muted' }, 'The capsule was refused and nothing was stored.') : ''); }
  };
  const go = async (ev) => {
    ev.preventDefault();
    const f = file.files[0];
    if (f) {
      if (f.size > 2 * 1024 * 1024) { put(out, err(new Error('That file is larger than the 2 MiB capsule limit.'))); return; }
      if (!/\.json$/i.test(f.name)) { put(out, err(new Error('Only .json capsule files are imported.'))); return; }
      const text = await f.text(); return send({ text, name: f.name });
    }
    if (paste.value.trim()) return send({ text: paste.value });
    if (url.value.trim()) return send({ url: url.value.trim() });
    put(out, err(new Error('Choose a file, paste a capsule, or give a gist link.')));
  };
  return card('Import a capsule', X.h('p', { class: 'muted' }, 'Imported capsules are checked (digest, evidence chain, recomputed statistics, platform) and stored as someone else’s claim. They are never executed and never become local evidence.'),
    X.h('form', { class: 'form', onsubmit: go }, file, paste, url, X.h('button', { type: 'submit' }, 'Check and import')), out);
}

// ---------------------------------------------------------------- detail --
export async function openCapsule(id, note) {
  ex.focus = id;
  view(X.h('div', { class: 'card muted' }, 'Loading capsule…'));
  try {
    const d = await X.api(`/api/exchange/capsules/${id}`);
    const c = d.card, b = d.capsule, local = c.origin === 'local';
    const m = b.statistical_result.metric || {}, misses = b.measurements.deadline_misses, rb = (b.measurements.rollbacks || []).length;
    const out = X.h('div', {});
    const actions = X.h('div', { class: 'row' },
      X.h('button', { onclick: async () => { const x = await X.api(`/api/exchange/capsules/${id}/export`); download(x.filename, x.text); } }, 'Download capsule file'),
      !local ? X.h('button', { class: 'ghost', onclick: async () => { await X.api(`/api/exchange/capsules/${id}/inspect`, { method: 'POST', body: '{}' }); openCapsule(id, 'Marked as inspected.'); } }, 'Mark inspected') : null,
      !local ? X.h('button', { class: 'ghost', onclick: () => compat(id, out) }, 'Check compatibility') : null,
      local && can('intent') ? X.h('button', { class: 'ghost', onclick: () => publishForm(id, out) }, 'Publish a link…') : null,
      d.related.length ? X.h('button', { class: 'ghost', onclick: () => compareForm(id, d.related, out) }, 'Compare…') : null,
      X.h('button', { class: 'ghost', onclick: () => openExchange() }, 'Back'));
    const bad = c.state === 'REPRODUCTION_DISAGREES', idx = bad ? 4 : LADDER.indexOf(c.state);
    view(
      X.h('section', { class: 'card frame', 'aria-label': 'Capsule' },
        X.h('div', { class: 'row', style: 'margin:0' }, badge(c.source, c.simulated), X.h('span', { class: 'pill' }, local ? 'yours: local evidence' : 'received: someone else’s claim'),
          X.h('span', { class: `verdict ${b.statistical_result.verdict}` }, (b.statistical_result.verdict || '').replaceAll('_', ' '))),
        X.h('h1', { class: 'xh' }, c.title),
        X.h('p', { class: 'lede', style: 'max-width:80ch' }, b.summary),
        X.h('div', { class: 'readouts' },
          // coloured by the recomputed verdict, not by sign: lower is not always better
          X.h('div', { class: { SHIP_TREATMENT: 'good', REJECT_TREATMENT_GUARDRAIL: 'bad', KEEP_CONTROL: 'bad' }[b.statistical_result.verdict] || '' },
            X.h('b', {}, typeof m.delta_pct === 'number' ? `${m.delta_pct > 0 ? '+' : ''}${m.delta_pct.toFixed(1)} %` : '—'), X.h('span', {}, 'metric change')),
          X.h('div', {}, X.h('b', {}, fmt(m.p_always_valid)), X.h('span', {}, 'p, always valid')),
          X.h('div', {}, X.h('b', {}, fmt(b.statistical_result.pairs)), X.h('span', {}, 'paired blocks')),
          X.h('div', { class: misses ? 'bad' : 'good' }, X.h('b', {}, fmt(misses)), X.h('span', {}, 'deadline misses')),
          X.h('div', { class: rb ? 'bad' : '' }, X.h('b', {}, String(rb)), X.h('span', {}, 'rollbacks'))),
        X.h('p', { class: 'muted small mono' }, `${c.id} · publisher “${c.publisher}” (self-chosen) · format v${b.schema_version} · created ${b.created_at}`),
        note ? X.h('p', { class: 'ok', role: 'status' }, note) : null, actions, out),
      local ? null : card('Trust on this installation',
        X.h('ol', { class: 'steps green', 'aria-label': 'Trust ladder' }, ...LADDER.map((s, i) => X.h('li', {
          class: bad && i === 4 ? 'bad' : i < idx || (i === idx && !bad) ? 'done' : '', 'aria-current': !bad && s === c.state ? 'step' : null,
        }, bad && i === 4 ? 'Disagrees' : LADDER_LABEL[i]))),
        bad ? X.h('p', { class: 'err' }, 'Your local reproduction disagrees with this capsule.') : null,
        X.h('p', { class: 'muted' }, 'Trust is decided here, not by the capsule. A capsule that tries to carry trust is refused.')),
      card('Separate questions', table(['Question', 'Answer'], d.trust.map((q) => [q.q, X.h('span', { class: `lvl ${q.level}` }, q.a)]))),
      card('Result (publisher’s numbers, recomputed from the disclosed evidence)',
        table(['', 'Value'], [['flag', `${b.experiment.flag}: ${b.experiment.control} → ${b.experiment.treatment}`], ['verdict', b.statistical_result.verdict],
          ['pairs', b.statistical_result.pairs], ['metric Δ %', m.delta_pct], ['p (paired t)', m.p],
          ['p (always-valid)', m.p_always_valid], ['deadline misses', misses],
          ['rollbacks', rb], ['samples (cycles)', b.measurements.sample_count],
          ['workload', `${b.workload.application}: period ${fmt(b.workload.period_us)} µs, budget ${fmt(b.workload.budget_us)} µs, priority ${fmt(b.workload.priority)}`]])),
      card('Provenance',
        X.h('ol', { class: 'timeline' }, ...d.history.map((x) => X.h('li', { class: local ? 'local' : '' },
          X.h('b', {}, x.state.replaceAll('_', ' ')), X.h('span', { class: 'when' }, new Date(x.t * 1000).toLocaleString()),
          X.h('div', { class: 'muted small' }, [x.by, x.why].filter(Boolean).join(' — '))))),
        d.sources.length ? table(['Arrived via', 'Detail'], d.sources.map((s) => [s.kind, s.owner ? `GitHub account ${s.owner} (${s.url})` : (s.name || '')])) : null,
        X.h('p', { class: 'muted' }, `Ledger: ${d.assessment.disclosed ?? 0} of ${d.assessment.length ?? '?'} events disclosed, chain ${d.assessment.chain}. Digest ${d.assessment.digest}.`),
        (d.assessment.warnings || []).map((w) => X.h('p', { class: 'warn' }, w))));
  } catch (e) { view(card('Capsule', err(e))); }
}

async function compat(id, out) {
  const dev = X.h('select', { 'aria-label': 'Device' }, ...ex.devices.map((d) => X.h('option', { value: d }, d)));
  const res = X.h('div', {});
  const run = async () => {
    try {
      const r = await X.api(`/api/exchange/capsules/${id}/compat?device=${encodeURIComponent(dev.value)}`);
      put(res,
        table(['Dimension', 'Capsule', 'Here', 'Status', 'Why'], r.items.map((i) => [i.dimension, i.capsule, i.local, X.h('span', { class: `lvl ${i.status}` }, i.status), i.why])),
        X.h('p', {}, r.reproducible ? 'Reproducible here.' : `Not reproducible yet. Missing: ${r.missing.join('; ') || 'a reachable target'}.`),
        X.h('p', { class: 'muted' }, r.why_not_transferable),
        r.plan ? X.h('div', {}, X.h('h2', {}, 'Reproduction checklist'), X.h('ol', {}, ...r.plan.checklist.map((x) => X.h('li', {}, x))),
          can('intent') ? X.h('button', { onclick: () => confirmReproduce(id, dev.value, res) }, 'Reproduce on this device…') : X.h('p', { class: 'muted' }, 'Your role cannot start a reproduction.')) : null);
    } catch (e) { put(res, err(e)); }
  };
  put(out, X.h('div', { class: 'row' }, dev, X.h('button', { class: 'ghost', onclick: run }, 'Check')), res);
  run();
}

function confirmReproduce(id, device, out) {
  out.append(X.h('div', { class: 'card approval', role: 'alertdialog', 'aria-label': 'Confirm reproduction' },
    X.h('p', {}, `Create a reproduction run on ${device}? It will not start by itself: the start step waits in the approvals queue, and twigd's admission control and guardrail still decide on the target. Nothing is set, cleared or deployed by this button.`),
    X.h('div', { class: 'row' }, X.h('button', { onclick: async (ev) => {
      try { const r = await busy(ev.currentTarget, X.api(`/api/exchange/capsules/${id}/reproduce`, { method: 'POST', body: JSON.stringify({ device }) })); X.openRun(r.run); } catch (e) { out.append(err(e)); }
    } }, 'Create run (needs approval to start)'), X.h('button', { class: 'ghost', onclick: (ev) => ev.currentTarget.closest('.card').remove() }, 'Cancel'))));
}

async function publishForm(id, out) {
  const prov = (ex.summary && ex.summary.providers) || (await X.api('/api/exchange/providers'));
  const g = prov['github-gist'];
  const vis = (v, label, help) => X.h('label', { class: 'opt' }, X.h('input', { type: 'radio', name: 'x-vis', value: v }), ' ', X.h('strong', {}, label), ' — ', help);
  const res = X.h('div', {});
  const go = async (ev) => {
    ev.preventDefault();
    const v = (out.querySelector('input[name=x-vis]:checked') || {}).value;
    if (!v) { put(res, err(new Error('Choose unlisted or public. There is no default.'))); return; }
    try {
      const r = await busy(ev.submitter || ev.target, X.api(`/api/exchange/capsules/${id}/publish`, { method: 'POST', body: JSON.stringify({ visibility: v, confirm: true }) }));
      put(res, X.h('p', { class: 'ok' }, `Published (${r.visibility}) and read back from GitHub: `, X.h('a', { href: r.url, rel: 'noopener noreferrer', target: '_blank' }, r.url)),
        X.h('p', { class: 'warn' }, r.warning), X.h('button', { type: 'button', onclick: () => navigator.clipboard.writeText(r.url).then(() => X.flash('Link copied.')) }, 'Copy link'));
    } catch (e) { put(res, err(e), X.h('p', { class: 'muted' }, 'Nothing was published.')); }
  };
  put(out, X.h('form', { class: 'card', onsubmit: go },
    X.h('h2', {}, 'Publish a link (GitHub Gist)'),
    g.can_publish ? null : X.h('p', { class: 'warn' }, 'Publishing is not configured on this server: set TWIG_GITHUB_TOKEN (gist scope) where twig runs. Until then, download the capsule file and send it yourself.'),
    vis('unlisted', 'Unlisted', 'a GitHub secret gist. Not listed or searchable, but NOT private: anyone with the link can read it.'),
    vis('public', 'Public', 'listed on your GitHub profile and searchable by anyone.'),
    X.h('button', { type: 'submit', disabled: !g.can_publish }, 'Publish'), res));
}

function compareForm(id, related, out) {
  const sel = X.h('select', { 'aria-label': 'Compare with' }, ...related.map((r) => X.h('option', { value: r.id }, `${r.title} (${r.origin}, ${r.source})`)));
  const res = X.h('div', {});
  const run = async () => {
    try {
      const r = await X.api(`/api/exchange/compare?a=${id}&b=${sel.value}`);
      put(res, X.h('p', {}, X.h('strong', { class: `cmp ${r.overall}` }, r.overall.replaceAll('_', ' ')), ' — ', r.explanation),
        table(['Dimension', 'This', 'Other', 'Status', 'Why it matters'], r.rows.map((x) => [x.dimension, x.a, x.b, X.h('span', { class: `lvl ${x.status}` }, x.status), x.why])));
    } catch (e) { put(res, err(e)); }
  };
  put(out, X.h('div', { class: 'row' }, sel, X.h('button', { class: 'ghost', onclick: run }, 'Compare')), res);
  run();
}

// ------------------------------------------------------------- assistant --
// The device IS the microphone button of the console's single recogniser.
// Its screen shows the real state: idle, listening, thinking, waiting for
// your yes, done, refused. The stepper below it is the real safety flow:
// ask -> preview -> confirm (same person) -> approve (approver) -> the target decides.
function assistantCard() {
  const listening = X.voiceState().listening;
  ex.stage = 'ask'; ex.base = 'idle'; ex.pending = null;
  const device = X.h('button', { type: 'button', id: 'x-mic', class: 'device', 'data-mic': '', 'data-state': listening ? 'listening' : 'idle',
    'aria-pressed': listening ? 'true' : 'false', 'aria-label': listening ? u('listen') : u('idle'), 'aria-describedby': 'x-devcap', onclick: () => X.toggleVoice() },
  X.h('span', { class: 'body', 'aria-hidden': 'true' }, X.h('span', { class: 'screen' }, X.h('span', { class: 'glyph' }, X.h('i'), X.h('i'), X.h('i'), X.h('i'), X.h('i')))));
  const input = X.h('input', { id: 'x-say', placeholder: u('placeholder'), 'aria-label': u('ask'), autocomplete: 'off' });
  const form = X.h('form', { class: 'saybox', onsubmit: (e) => { e.preventDefault(); const t = input.value; input.value = ''; assistantSay(t, 'text'); } },
    input, X.h('button', { type: 'submit', id: 'x-send' }, u('send')));
  const langs = X.h('div', { class: 'langs', role: 'group', 'aria-label': 'Language' }, ...[['en-IN', 'EN'], ['hi-IN', 'हिन्दी'], ['ta-IN', 'தமிழ்']].map(([v, l]) =>
    X.h('button', { type: 'button', 'data-lang': v, 'aria-pressed': X.lang() === v ? 'true' : 'false', onclick: () => { const s = X.$('#lang'); s.value = v; s.dispatchEvent(new Event('change')); } }, l)));
  const [a, b] = u('head');
  return X.h('section', { class: 'card ask frame', 'aria-label': 'Ask the Exchange assistant' },
    X.h('div', { class: 'devwrap' }, device, X.h('div', { class: 'shadow', 'aria-hidden': 'true' }),
      X.h('p', { id: 'x-devcap', class: 'devcap', 'aria-live': 'polite' }, listening ? u('listen') : u('idle'))),
    X.h('div', {},
      X.h('div', { class: 'row', style: 'justify-content:space-between;margin:0' }, kicker('Exchange assistant', 'voice or typed'), langs),
      X.h('h2', { class: 'display', id: 'x-head', style: 'text-transform:none;letter-spacing:-.035em;color:var(--text)' }, a, X.h('em', {}, b)),
      form,
      X.h('p', { id: 'x-transcript', class: 'muted', 'aria-live': 'polite' }, X.voiceState().supported ? '' : 'Speech recognition is not available in this browser; typing works the same.'),
      X.h('div', { id: 'x-reply', 'aria-live': 'polite' }),
      X.h('ol', { class: 'steps flow', id: 'x-steps', 'aria-label': 'Safety flow' }, ...u('flow').map((s, i) => X.h('li', { 'aria-current': i === 0 ? 'step' : null }, s))),
      X.h('p', { id: 'x-stepnote', class: 'muted small' }, 'Voice runs in your browser and only while the device is on. Anything that changes something waits for your yes; reproductions also wait for an approver, and the target’s guardrail has the last word.')));
}

// stage: ask | answered | preview | confirmed | run | cancelled
function setStage(stage) {
  ex.stage = stage;
  const ol = X.$('#x-steps'); if (!ol) return;
  const cur = { ask: 0, answered: -1, preview: 2, confirmed: -1, run: 3, cancelled: -1 }[stage];
  const done = { ask: 0, answered: 1, preview: 2, confirmed: 3, run: 3, cancelled: 2 }[stage];
  [...ol.children].forEach((li, i) => {
    li.className = i < done ? 'done' : stage === 'cancelled' && i === 2 ? 'bad' : '';
    if (i === cur) li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current');
  });
  const note = X.$('#x-stepnote');
  if (note) note.textContent = {
    ask: note.textContent, answered: 'Read-only answer: nothing changed, so there is nothing to confirm.',
    preview: 'Nothing has happened yet. Say or press confirm to go ahead, or cancel.',
    confirmed: 'Done on this installation. Nothing was started on a target.',
    run: 'The reproduction run exists but has not started: its start step waits for an approver, then twigd’s admission control and guardrail decide on the target.',
    cancelled: 'Cancelled. Nothing was changed.',
  }[stage];
}
function setDevice(state, ms) {
  ex.base = state; clearTimeout(ex.timer);
  const d = X.$('#x-mic'); if (!d) return;
  if (!X.voiceState().listening) d.dataset.state = state;
  const cap = X.$('#x-devcap');
  if (cap && !X.voiceState().listening) cap.textContent = { idle: u('idle'), thinking: u('thinking'), confirm: u('waiting'), done: '✓', refused: '×' }[state] || u('idle');
  if (ms) ex.timer = setTimeout(() => setDevice(ex.pending ? 'confirm' : 'idle'), ms);
}
function relabel() {
  document.querySelectorAll('.langs button').forEach((b) => b.setAttribute('aria-pressed', b.dataset.lang === X.lang() ? 'true' : 'false'));
  const i = X.$('#x-say'); if (i) { i.placeholder = u('placeholder'); i.setAttribute('aria-label', u('ask')); }
  const s = X.$('#x-send'); if (s) s.textContent = u('send');
  const hd = X.$('#x-head'); if (hd) { const [a, b] = u('head'); put(hd, a, X.h('em', {}, b)); }
  const ol = X.$('#x-steps'); if (ol) [...ol.children].forEach((li, k) => { li.textContent = u('flow')[k]; });
  exchangeVoiceState(X.voiceState().listening);
}

export function exchangeUtterance(text, final) {
  const tr = X.$('#x-transcript');
  if (tr) tr.textContent = final ? `${u('heard')}: “${text}”` : `… ${text}`;
  if (final) return assistantSay(text, 'voice');
}
export function exchangeVoiceState(on) {
  const m = X.$('#x-mic'); if (!m) return;
  m.setAttribute('aria-pressed', on ? 'true' : 'false'); m.setAttribute('aria-label', on ? u('listen') : u('idle'));
  m.dataset.state = on ? 'listening' : ex.base;
  const cap = X.$('#x-devcap');
  if (cap) { cap.classList.toggle('live', on); cap.textContent = on ? u('listen') : ex.base === 'confirm' ? u('waiting') : u('idle'); }
}

async function assistantSay(text, channel) {
  text = (text || '').trim(); if (!text) return;
  const box = X.$('#x-reply'); if (!box) return;
  const words = text.toLowerCase();
  // \b only knows ASCII word characters, so it never matched हाँ or ஆம்: end the word on any non-letter instead
  if (ex.pending && /^(yes|confirm|ok|हाँ|हां|पुष्टि|ஆம்|சரி|உறுதி)(?![\p{L}\p{M}])/u.test(words)) return decide('confirm');
  if (ex.pending && /^(no|cancel|stop|नहीं|रद्द|இல்லை|ரத்து)(?![\p{L}\p{M}])/u.test(words)) return decide('cancel');
  setStage('ask'); setDevice('thinking');
  try {
    const r = await X.api('/api/exchange/assistant', { method: 'POST', body: JSON.stringify({ text, lang: X.lang().slice(0, 2), focus: ex.focus, channel }) });
    showReply(r);
  } catch (e) { put(box, err(e)); setDevice('refused', 2500); }
}

async function decide(what) {
  const p = ex.pending; ex.pending = null;
  setDevice('thinking');
  try {
    const r = await X.api(`/api/exchange/assistant/${what}`, { method: 'POST', body: JSON.stringify({ id: p && p.id, lang: X.lang().slice(0, 2) }) });
    showReply(r, what);
    if (r.run) X.flash(`Run ${r.run} is waiting for approval of its start step.`);
  } catch (e) { put(X.$('#x-reply'), err(e)); setDevice('refused', 2500); }
}

function showReply(r, decided) {
  const box = X.$('#x-reply'); if (!box) return;
  ex.pending = r.pending || null;
  if (r.capsule) ex.focus = r.capsule;
  X.speak(r.say);
  if (r.pending) { setStage('preview'); setDevice('confirm'); }
  else if (decided === 'cancel') { setStage('cancelled'); setDevice('idle'); }
  else if (r.run) { setStage('run'); setDevice('done', 2500); }
  else if (decided === 'confirm') { setStage('confirmed'); setDevice('done', 2500); }
  else { setStage('answered'); setDevice('idle'); }
  let left = r.pending ? r.pending.expires_in_s : 0;
  const exp = r.pending ? X.h('span', { class: 'expiry', 'aria-live': 'off' }, `expires in ${left}s`) : null;
  if (exp) {
    const tick = setInterval(() => {
      if (!exp.isConnected || ex.pending !== r.pending) return clearInterval(tick);
      left -= 1; exp.textContent = left > 0 ? `expires in ${left}s` : 'expired: ask again';
      if (left <= 0) { clearInterval(tick); ex.pending = null; setDevice('idle'); setStage('ask'); }
    }, 1000);
  }
  put(box,
    X.h('p', { class: 'reply' }, r.say),
    r.note ? X.h('p', { class: 'muted small' }, r.note) : null,
    r.pending ? X.h('div', { class: 'pending-bar' },
      X.h('button', { onclick: () => decide('confirm') }, u('confirm')), X.h('button', { class: 'reject', onclick: () => decide('cancel') }, u('cancel')), exp) : null,
    r.results && r.results.length ? capsuleList(r.results.slice(0, 8)) : null,
    r.capsule && !r.pending ? X.h('button', { class: 'link', onclick: () => openCapsule(r.capsule) }, `Open ${r.capsule}`) : null,
    r.run ? X.h('button', { class: 'link', onclick: () => X.openRun(r.run) }, `Open run ${r.run}`) : null,
    r.compare ? X.h('p', {}, X.h('strong', { class: `cmp ${r.compare.overall}` }, r.compare.overall.replaceAll('_', ' '))) : null);
}
