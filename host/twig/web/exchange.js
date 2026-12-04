// TWIG Exchange UI. Mounted by app.js, which passes its helpers in: one DOM
// builder (textContent only, never innerHTML), one API client, and the single
// voice stack (one recogniser, one speak()). Every value from the server,
// and above all every field of someone else's capsule, is rendered as text.
let X; // { $, h, api, state, flash, speak, lang, toggleVoice, voiceState }
const LADDER = ['IMPORTED', 'INSPECTED', 'COMPATIBILITY_CHECKED', 'REPRODUCED', 'LOCALLY_VALIDATED'];
const UI = {
  'en-IN': { listen: 'Listening… speak now', idle: 'Microphone off', heard: 'Heard', confirm: 'Confirm', cancel: 'Cancel',
    ask: 'Ask the Exchange assistant', placeholder: 'e.g. share my last experiment · find kalman · can I run this? · reproduce it' },
  'hi-IN': { listen: 'सुन रहा हूँ… बोलिए', idle: 'माइक बंद', heard: 'सुना', confirm: 'पुष्टि करें', cancel: 'रद्द करें',
    ask: 'Exchange सहायक से पूछें', placeholder: 'जैसे: मेरा पिछला प्रयोग साझा करो · kalman प्रयोग खोजो · इसे दोहराओ' },
  'ta-IN': { listen: 'கேட்கிறேன்… பேசுங்கள்', idle: 'மைக் அணைக்கப்பட்டது', heard: 'கேட்டது', confirm: 'உறுதிசெய்', cancel: 'ரத்து',
    ask: 'Exchange உதவியாளரிடம் கேளுங்கள்', placeholder: 'எ.கா: என் கடைசி சோதனையைப் பகிர் · kalman தேடு · மீண்டும் இயக்கு' },
};
const u = (k) => (UI[X.lang()] || UI['en-IN'])[k];
const can = (p) => X.state.me.perms.includes(p);
const ex = { focus: null, summary: null, devices: [], pending: null, lastCapsule: null };

export function mountExchange(helpers) {
  X = helpers;
  X.$('#show-exchange').addEventListener('click', () => openExchange());
}
const put = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false && k !== ''));
const view = (...cards) => { X.state.run = null; X.state.voiceRoute = 'exchange'; put(X.$('#view'), ...cards); };
const card = (title, ...kids) => X.h('section', { class: 'card', 'aria-label': title }, X.h('h2', {}, title), ...kids);
const err = (e) => X.h('p', { class: 'err', role: 'alert' }, e.message || String(e));
const fmt = (v) => (v === null || v === undefined ? '—' : typeof v === 'number' ? (Math.abs(v) < 0.01 && v !== 0 ? v.toExponential(2) : +v.toFixed(3)) : String(v));
const table = (cols, rows) => X.h('table', {}, X.h('thead', {}, X.h('tr', {}, ...cols.map((c) => X.h('th', { scope: 'col' }, c)))),
  X.h('tbody', {}, ...rows.map((r) => X.h('tr', {}, ...r.map((c) => X.h('td', {}, c instanceof Node ? c : fmt(c)))))));
const badge = (src, simulated) => X.h('span', { class: `src ${simulated ? 'sim' : 'qnx'}` }, simulated ? (src === 'declared_only' ? 'REPORT ONLY — unverifiable' : src === 'host_test_double' ? 'TEST DOUBLE' : 'SIMULATION — not QNX') : 'QNX target (per ledger)');
const busy = (btn, p) => { btn.disabled = true; return p.finally(() => { btn.disabled = false; }); };

function download(filename, text) {
  const a = X.h('a', { href: URL.createObjectURL(new Blob([text], { type: 'application/json' })), download: filename });
  document.body.append(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

// ------------------------------------------------------------- dashboard --
export async function openExchange(note) {
  view(X.h('div', { class: 'card muted' }, 'Loading Exchange…'));
  try {
    const [s, devs] = await Promise.all([X.api('/api/exchange/summary'), X.api('/api/exchange/devices')]);
    ex.summary = s; ex.devices = devs;
    const c = s.counts;
    view(
      X.h('div', { class: 'card' },
        X.h('h1', { class: 'xh' }, 'TWIG Exchange'),
        X.h('p', { class: 'muted' }, 'Share an experiment as a sealed capsule that carries its own on-target evidence. Recipients re-check it, never run it automatically, and reproduce it under their own approvals and guardrail. Knowledge travels; safety authority stays local.'),
        X.h('ol', { class: 'strip', 'aria-label': 'Lifecycle' }, ...['Run', 'Measure', 'Share', 'Learn', 'Reproduce'].map((x) => X.h('li', {}, x))),
        X.h('div', { class: 'tiles' }, ...[['My capsules', c.mine], ['Received', c.received], ['Need reproduction', c.needs_reproduction],
          ['Validated locally', c.validated_locally], ['From QNX ledgers', c.qnx], ['Simulated / unverifiable', c.simulated]]
          .map(([l, v]) => X.h('div', { class: 'tile' }, X.h('div', { class: 'v' }, String(v)), X.h('div', { class: 'l' }, l)))),
        note ? X.h('p', { class: 'ok', role: 'status' }, note) : null),
      assistantCard(),
      shareCard(s),
      importCard(),
      listCard('My capsules', s.mine, 'Capsules you created from your own measurements.'),
      listCard('Received', s.received, 'Other people’s claims. None of these is local evidence until you reproduce it.'),
      searchCard());
  } catch (e) { view(card('TWIG Exchange', err(e))); }
}

function listCard(title, rows, help) {
  return card(title, X.h('p', { class: 'muted' }, help), rows.length ? capsuleTable(rows) : X.h('p', { class: 'muted' }, 'None yet.'));
}
function capsuleTable(rows) {
  return table(['Capsule', 'Where it ran', 'Verdict', 'Trust here', 'From'], rows.map((r) => [
    X.h('button', { class: 'link', onclick: () => openCapsule(r.id) }, r.title), badge(r.source, r.simulated),
    X.h('span', { class: `verdict ${r.verdict}` }, r.verdict || '—'), r.state.replaceAll('_', ' ').toLowerCase(), r.publisher]));
}

function searchCard() {
  const q = X.h('input', { placeholder: 'app, flag, variant, verdict…', 'aria-label': 'Search capsules' });
  const src = X.h('select', { 'aria-label': 'Where it ran' }, ...[['', 'any source'], ['qnx_target', 'QNX ledger'], ['linux_sim', 'linux-sim'], ['host_test_double', 'test double'], ['declared_only', 'report only']].map(([v, l]) => X.h('option', { value: v }, l)));
  const ver = X.h('select', { 'aria-label': 'Verdict' }, ...['', 'SHIP_TREATMENT', 'KEEP_CONTROL', 'REJECT_TREATMENT_GUARDRAIL', 'INCONCLUSIVE'].map((v) => X.h('option', { value: v }, v || 'any verdict')));
  const out = X.h('div', {});
  const go = async (e) => {
    e && e.preventDefault();
    const p = new URLSearchParams({ q: q.value }); if (src.value) p.set('source', src.value); if (ver.value) p.set('verdict', ver.value);
    try { const r = await X.api(`/api/exchange/capsules?${p}`); put(out, r.length ? capsuleTable(r) : X.h('p', { class: 'muted' }, 'No capsule matches.')); } catch (e2) { put(out, err(e2)); }
  };
  return card('Search', X.h('form', { class: 'row', onsubmit: go }, q, src, ver, X.h('button', { type: 'submit' }, 'Search')), out);
}

// ----------------------------------------------------------------- share --
function shareCard(s) {
  const body = X.h('div', {});
  if (!can('intent')) body.append(X.h('p', { class: 'muted' }, 'Your role can read capsules but not create them.'));
  else if (!s.shareable.length) body.append(X.h('p', { class: 'muted' }, 'No measured experiment is stored yet. Run one, or create a capsule from an events file: python3 -m twig exchange create EVENTS --exp ID.'));
  else body.append(table(['Experiment', 'Flag', 'Arms', 'Verdict', ''], s.shareable.map((e) => [e.exp, e.flag, `${e.control} → ${e.treatment}`,
    X.h('span', { class: `verdict ${e.verdict}` }, e.verdict), X.h('button', { onclick: () => sharePreview(e) }, 'Prepare to share…')])));
  return card('Share an experiment', body);
}

async function sharePreview(e) {
  const pub = X.h('input', { value: X.state.me.name, maxlength: 40, 'aria-label': 'Pseudonym shown to recipients' });
  const title = X.h('input', { placeholder: 'title (optional)', maxlength: 120, 'aria-label': 'Title' });
  const desc = X.h('input', { placeholder: 'what were you testing? (optional; paths, hosts, IPs and secrets are removed)', maxlength: 300, 'aria-label': 'Description' });
  const env = X.h('select', { 'aria-label': 'Where you ran it' }, ...[['', 'environment: from the ledger'], ['qemu', 'QEMU'], ['board', 'board'], ['vm', 'VM'], ['linux-sim', 'linux-sim']].map(([v, l]) => X.h('option', { value: v }, l)));
  const raw = X.h('input', { type: 'checkbox', id: 'x-raw' });
  const out = X.h('div', {});
  const opts = () => ({ dataset: e.dataset, exp: e.exp, publisher: pub.value, title: title.value || undefined, description: desc.value, environment: env.value || undefined, include_raw: raw.checked });
  const show = async () => {
    try {
      const p = await X.api('/api/exchange/preview', { method: 'POST', body: JSON.stringify(opts()) });
      put(out, 
        X.h('p', {}, badge(p.execution.startsWith('SIMULATION') ? 'linux_sim' : 'qnx_target', !p.execution.startsWith('QNX')), ' ', p.execution),
        table(['Shared', 'Detail'], p.shared),
        X.h('p', { class: 'muted' }, `Removed from your text: ${p.removed.length ? p.removed.map((r) => `${r.kind} (${r.field})`).join(', ') : 'nothing'}. Ledger lines withheld for sensitive content: ${p.withheld_ledger_lines.length}. Never included: ${p.excluded.join('; ')}.`),
        X.h('p', { class: 'muted' }, `${(p.bytes / 1024).toFixed(1)} KiB. Nothing has been stored or sent.`),
        X.h('button', { onclick: (ev) => busy(ev.target, create()) }, 'Create capsule (stays on this machine)'));
    } catch (e2) { put(out, err(e2)); }
  };
  const create = async () => {
    try {
      const r = await X.api('/api/exchange/capsules', { method: 'POST', body: JSON.stringify(opts()) });
      ex.lastCapsule = r.capsule_id; openCapsule(r.capsule_id, `Capsule ${r.capsule_id} created. Download it to send by any channel, or publish a link.`);
    } catch (e2) { put(out, err(e2)); }
  };
  view(card(`Share ${e.exp}`, X.h('p', { class: 'muted' }, 'Preview exactly what leaves this machine. Raw per-window telemetry is off by default.'),
    X.h('div', { class: 'form' }, X.h('label', {}, 'Pseudonym ', pub), X.h('label', {}, 'Title ', title), X.h('label', {}, 'Description ', desc), X.h('label', {}, 'Environment ', env),
      X.h('label', { for: 'x-raw' }, raw, ' include raw per-window telemetry (larger, more revealing)')),
    X.h('div', { class: 'row' }, X.h('button', { onclick: show }, 'Preview'), X.h('button', { class: 'ghost', onclick: () => openExchange() }, 'Back')), out));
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
    const idx = LADDER.indexOf(c.state);
    const out = X.h('div', {});
    const actions = X.h('div', { class: 'row' },
      X.h('button', { onclick: async () => { const x = await X.api(`/api/exchange/capsules/${id}/export`); download(x.filename, x.text); } }, 'Download capsule file'),
      !local ? X.h('button', { class: 'ghost', onclick: async () => { await X.api(`/api/exchange/capsules/${id}/inspect`, { method: 'POST', body: '{}' }); openCapsule(id, 'Marked as inspected.'); } }, 'Mark inspected') : null,
      !local ? X.h('button', { class: 'ghost', onclick: () => compat(id, out) }, 'Check compatibility') : null,
      local && can('intent') ? X.h('button', { class: 'ghost', onclick: () => publishForm(id, out) }, 'Publish a link…') : null,
      d.related.length ? X.h('button', { class: 'ghost', onclick: () => compareForm(id, d.related, out) }, 'Compare…') : null,
      X.h('button', { class: 'ghost', onclick: () => openExchange() }, 'Back'));
    view(
      X.h('div', { class: 'card' },
        X.h('div', {}, badge(c.source, c.simulated), ' ', X.h('span', { class: 'pill' }, local ? 'yours: local evidence' : 'received: someone else’s claim')),
        X.h('h1', { class: 'xh' }, c.title),
        X.h('p', {}, b.summary),
        X.h('p', { class: 'muted' }, `${c.id} · publisher “${c.publisher}” (self-chosen) · format v${b.schema_version} · created ${b.created_at}`),
        note ? X.h('p', { class: 'ok', role: 'status' }, note) : null, actions, out),
      local ? null : card('Trust on this installation',
        X.h('ol', { class: 'ladder' }, ...LADDER.map((s, i) => X.h('li', { class: i <= idx ? 'done' : '', 'aria-current': s === c.state ? 'step' : null }, s.replaceAll('_', ' ').toLowerCase()))),
        c.state === 'REPRODUCTION_DISAGREES' ? X.h('p', { class: 'err' }, 'Your local reproduction disagrees with this capsule.') : null,
        X.h('p', { class: 'muted' }, 'Trust is decided here, not by the capsule. A capsule that tries to carry trust is refused.')),
      card('Separate questions', table(['Question', 'Answer'], d.trust.map((q) => [q.q, X.h('span', { class: `lvl ${q.level}` }, q.a)]))),
      card('Result (publisher’s numbers, recomputed from the disclosed evidence)',
        table(['', 'Value'], [['flag', `${b.experiment.flag}: ${b.experiment.control} → ${b.experiment.treatment}`], ['verdict', b.statistical_result.verdict],
          ['pairs', b.statistical_result.pairs], ['metric Δ %', (b.statistical_result.metric || {}).delta_pct], ['p (paired t)', (b.statistical_result.metric || {}).p],
          ['p (always-valid)', (b.statistical_result.metric || {}).p_always_valid], ['deadline misses', b.measurements.deadline_misses],
          ['rollbacks', (b.measurements.rollbacks || []).length], ['samples (cycles)', b.measurements.sample_count],
          ['workload', `${b.workload.application}: period ${fmt(b.workload.period_us)} µs, budget ${fmt(b.workload.budget_us)} µs, priority ${fmt(b.workload.priority)}`]])),
      card('Provenance', table(['When', 'State', 'By', 'Why'], d.history.map((x) => [new Date(x.t * 1000).toLocaleString(), x.state, x.by, x.why])),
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
  put(out, X.h('div', { class: 'row' }, dev, X.h('button', { onclick: run }, 'Check')), res);
  run();
}

function confirmReproduce(id, device, out) {
  out.append(X.h('div', { class: 'card approval', role: 'alertdialog', 'aria-label': 'Confirm reproduction' },
    X.h('p', {}, `Create a reproduction run on ${device}? It will not start by itself: the start step waits in the approvals queue, and twigd's admission control and guardrail still decide on the target. Nothing is set, cleared or deployed by this button.`),
    X.h('div', { class: 'row' }, X.h('button', { onclick: async (ev) => {
      try { const r = await busy(ev.target, X.api(`/api/exchange/capsules/${id}/reproduce`, { method: 'POST', body: JSON.stringify({ device }) })); X.openRun(r.run); } catch (e) { out.append(err(e)); }
    } }, 'Create run (needs approval to start)'), X.h('button', { class: 'ghost', onclick: (ev) => ev.target.closest('.card').remove() }, 'Cancel'))));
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
  put(out, X.h('div', { class: 'row' }, sel, X.h('button', { onclick: run }, 'Compare')), res);
  run();
}

// ------------------------------------------------------------- assistant --
function assistantCard() {
  const input = X.h('input', { id: 'x-say', placeholder: u('placeholder'), 'aria-label': u('ask'), autocomplete: 'off' });
  const mic = X.h('button', { type: 'button', id: 'x-mic', 'data-mic': '', 'aria-pressed': X.voiceState().listening ? 'true' : 'false', onclick: () => X.toggleVoice() }, '🎤 ', X.voiceState().listening ? u('listen') : u('idle'));
  const form = X.h('form', { class: 'row', onsubmit: (e) => { e.preventDefault(); const t = input.value; input.value = ''; assistantSay(t, 'text'); } }, input, mic, X.h('button', { type: 'submit' }, '↵'));
  return card(u('ask'), form,
    X.h('p', { id: 'x-transcript', class: 'muted', 'aria-live': 'polite' }, X.voiceState().supported ? '' : 'Speech recognition is not available in this browser; typing works the same.'),
    X.h('div', { id: 'x-reply', 'aria-live': 'polite' }),
    X.h('p', { class: 'muted small' }, 'Voice runs in your browser and only while the microphone button is on. Anything that changes something waits for your confirmation; reproductions also wait for an approver.'));
}

export function exchangeUtterance(text, final) {
  const tr = X.$('#x-transcript');
  if (tr) tr.textContent = final ? `${u('heard')}: “${text}”` : `… ${text}`;
  if (final) return assistantSay(text, 'voice');
}
export function exchangeVoiceState(on) {
  const m = X.$('#x-mic'); if (!m) return;
  m.setAttribute('aria-pressed', on ? 'true' : 'false'); put(m, '🎤 ', on ? u('listen') : u('idle'));
}

async function assistantSay(text, channel) {
  text = (text || '').trim(); if (!text) return;
  const box = X.$('#x-reply'); if (!box) return;
  const words = text.toLowerCase();
  if (ex.pending && /^(yes|confirm|ok|हाँ|हां|पुष्टि|ஆம்|சரி|உறுதி)\b/.test(words)) return decide('confirm');
  if (ex.pending && /^(no|cancel|stop|नहीं|रद्द|இல்லை|ரத்து)\b/.test(words)) return decide('cancel');
  try {
    const r = await X.api('/api/exchange/assistant', { method: 'POST', body: JSON.stringify({ text, lang: X.lang().slice(0, 2), focus: ex.focus, channel }) });
    showReply(r);
  } catch (e) { put(box, err(e)); }
}

async function decide(what) {
  const p = ex.pending; ex.pending = null;
  try {
    const r = await X.api(`/api/exchange/assistant/${what}`, { method: 'POST', body: JSON.stringify({ id: p && p.id, lang: X.lang().slice(0, 2) }) });
    showReply(r);
    if (r.run) X.flash(`Run ${r.run} is waiting for approval of its start step.`);
  } catch (e) { put(X.$('#x-reply'), err(e)); }
}

function showReply(r) {
  const box = X.$('#x-reply'); if (!box) return;
  ex.pending = r.pending || null;
  if (r.capsule) ex.focus = r.capsule;
  X.speak(r.say);
  put(box, 
    X.h('p', { class: 'reply' }, r.say),
    r.note ? X.h('p', { class: 'muted small' }, r.note) : null,
    r.pending ? X.h('div', { class: 'row' },
      X.h('button', { onclick: () => decide('confirm') }, u('confirm')), X.h('button', { class: 'reject', onclick: () => decide('cancel') }, u('cancel')),
      X.h('span', { class: 'muted small' }, `expires in ${r.pending.expires_in_s}s`)) : null,
    r.results && r.results.length ? capsuleTable(r.results.slice(0, 8)) : null,
    r.capsule && !r.pending ? X.h('button', { class: 'link', onclick: () => openCapsule(r.capsule) }, `Open ${r.capsule}`) : null,
    r.run ? X.h('button', { class: 'link', onclick: () => X.openRun(r.run) }, `Open run ${r.run}`) : null,
    r.compare ? X.h('p', {}, X.h('strong', { class: `cmp ${r.compare.overall}` }, r.compare.overall.replaceAll('_', ' '))) : null);
}
