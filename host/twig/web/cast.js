// The Cast: the characters of this installation (people, the AI agents, the
// engine, the target, operator tooling) and the handoffs between them, read
// from the hash-chained journal (GET /api/cast). A line is a handoff the
// journal recorded; its weight is how many. A bright spark is a real event
// arriving now, or, in a replay, a recorded event played back in order.
// The faint dots drifting along the lines are decoration. Nothing is invented.
import { animate, palette } from './viz.js';

let X; // { $, h, api, state, nav, openRun, calm, live }
const cs = { onEvent: null };

export function mountCast(helpers) {
  X = helpers;
  X.$('#show-cast').addEventListener('click', () => openCast());
  addEventListener('twig:event', (e) => { if (cs.onEvent) cs.onEvent(e.detail); });
}

const KIND = { person: 'person', agent: 'AI agent', engine: 'engine', target: 'target', system: 'tooling' };
const BAL = [['ai', 'AI actions', 'every journal event by an AI agent'], ['people', 'People decided', 'intents, approvals, comments and shares by a person'],
  ['target', 'Reached the target', 'tool calls that went to the attached target'], ['judged', 'Statistics judged', 'data checks and paired-statistics verdicts by the verifier']];
const ago = (t) => { if (!t) return ''; const s = Math.max(0, Date.now() / 1000 - t / 1e9); return s < 60 ? `${Math.round(s)} s ago` : s < 3600 ? `${Math.round(s / 60)} min ago` : s < 86400 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`; };
const isTargetCall = (e) => e.ev === 'tool_call' && String(e.subject || '').startsWith('target.');

function colors() {
  const C = palette(), v = (k, d) => (getComputedStyle(document.documentElement).getPropertyValue(k) || '').trim() || d;
  return { ...C, cool: v('--s1', '#6fb2ff'), grey: v('--qnx-grey-2', '#8f8f8b'), ink: v('--bg', '#0d0f10'), text: v('--text', '#f1ece6') };
}
const colorOf = (C, kind) => ({ person: C.sand, agent: C.coral, engine: C.ember, target: C.cool, system: C.grey })[kind] || C.grey;

// Fixed stage positions. Wide: people on the left, the engine in the middle
// with the agents around it in workflow order, the target on the right,
// tooling bottom right. Narrow (phones): people and tooling along the top,
// the agents' orbit in the middle, the target at the bottom.
function layout(chars, W, H) {
  const pos = new Map(), by = (k) => chars.filter((c) => c.kind === k), narrow = W < 640;
  const cx = W * (narrow ? 0.5 : 0.52), cy = H * (narrow ? 0.5 : 0.5);
  const rx = narrow ? W * 0.36 : Math.min(W * 0.27, 400), ry = H * (narrow ? 0.28 : 0.36);
  pos.orbit = [cx, cy, rx, ry];
  const eng = by('engine')[0];
  if (eng) pos.set(eng.id, [cx, cy]);
  const ag = by('agent');
  ag.forEach((c, i) => { const th = (ag.length === 1 ? -90 : -150 + (i * 300) / (ag.length - 1)) * Math.PI / 180; pos.set(c.id, [cx + rx * Math.cos(th), cy + ry * Math.sin(th)]); });
  const row = (list, x0, x1, y) => list.forEach((c, i) => pos.set(c.id, [list.length === 1 ? (x0 + x1) / 2 : x0 + (i * (x1 - x0)) / (list.length - 1), y]));
  const col = (list, x, y0, y1) => list.forEach((c, i) => pos.set(c.id, [x, list.length === 1 ? (y0 + y1) / 2 : y0 + (i * (y1 - y0)) / (list.length - 1)]));
  const tg = by('target')[0];
  if (narrow) {
    // people first, then tooling, spread across the top; alternate heights so labels never touch
    const top = [...by('person'), ...by('system')];
    row(top, W * 0.13, W * 0.87, 0);
    top.forEach((c, i) => { pos.get(c.id)[1] = H * (i % 2 ? 0.14 : 0.06); });
    if (tg) pos.set(tg.id, [cx, H * 0.9]);
    return pos;
  }
  const left = Math.max(48, W * 0.08);
  col(by('person'), left, H * 0.16, H * 0.66);
  by('system').forEach((c, i) => pos.set(c.id, [W - left - i * Math.max(64, W * 0.07), H * 0.86]));   // tooling: a row, bottom right
  if (tg) pos.set(tg.id, [W - Math.max(56, W * 0.08), cy]);
  return pos;
}
const radius = (c) => 9 + Math.min(14, 3 * Math.log2(1 + c.events));
// a gentle curve, bowed to one side so A->B and B->A stay apart
function curve(a, b) {
  const mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2, dx = b[0] - a[0], dy = b[1] - a[1], k = 0.14;
  return [a, [mx - dy * k, my + dx * k], b];
}
const at = ([a, c, b], p) => { const q = 1 - p; return [q * q * a[0] + 2 * q * p * c[0] + p * p * b[0], q * q * a[1] + 2 * q * p * c[1] + p * p * b[1]]; };

export async function openCast(opts = {}) {
  const { h } = X;
  X.state.run = null; X.state.voiceRoute = null; X.nav('show-cast');
  X.$('#view').replaceChildren(h('div', { class: 'card muted' }, 'Loading the cast…'));
  let data;
  try { data = await X.api('/api/cast'); } catch (e) { X.$('#view').replaceChildren(h('div', { class: 'card' }, h('h2', {}, 'Cast'), h('p', { class: 'err' }, e.message))); return; }
  const runs = await X.api('/api/runs').catch(() => []);
  if (X.$('#show-cast').getAttribute('aria-current') !== 'page') return;      // the user moved on while this loaded

  // ------------------------------------------------------------ DOM ----
  const canvas = h('canvas', { 'aria-hidden': 'true' });
  const labels = h('div', { class: 'cast-labels' });
  const summary = h('div', { role: 'img' });
  const caption = h('p', { class: 'notice' }, 'Lines: handoffs recorded in the journal, thicker for more. A bright spark is a real event arriving now (or, in a replay, a recorded one). The faint drifting dots are decoration.');
  const empty = h('p', { class: 'net-empty' });
  const simNote = h('p', { class: 'notice warn-note' }, 'The target on this console is a SIMULATION (twig serve --sim): its decisions come from host/twig/sim.py, not from QNX, and are not evidence.');
  const stage = h('div', { class: 'stage cast' }, summary, canvas, labels, empty);
  const tiles = h('div', { class: 'tiles bal-tiles' }, ...BAL.map(([k, l, d]) => h('div', { class: `tile bal-${k}`, 'data-k': l, title: d }, h('div', { class: 'v' }, '0'), h('div', { class: 'l' }, l))));
  const bar = h('div', { class: 'balance-bar', role: 'img' }, ...BAL.map(([k]) => h('span', { class: `bal-${k}` })));
  const detail = h('div', { class: 'cast-detail' });
  const feed = h('ol', { class: 'cast-feed' });
  const line = h('p', { class: 'replay-line', 'aria-live': 'polite' });
  const pick = h('select', { 'aria-label': 'Run to replay' }, h('option', { value: '' }, 'a run…'),
    ...[...runs.slice(0, 40), ...runs.slice(40).filter((r) => r.id === opts.replay)]
      .map((r) => h('option', { value: r.id, selected: opts.replay === r.id ? true : null }, `${r.intent.slice(0, 60)} · ${r.state}`)));
  const play = h('button', { type: 'button', onclick: () => (replaying ? stopReplay('stopped') : startReplay()) }, 'Replay');

  X.$('#view').replaceChildren(
    h('section', { class: 'card hero frame cast-hero', 'aria-label': 'Cast' },
      h('div', { class: 'copy' },
        h('span', { class: 'kicker' }, '// ', h('b', {}, 'Cast'), ' · who did what · from the journal ', h('span', { class: 'plus', 'aria-hidden': 'true' }, '+')),
        h('h1', { class: 'display' }, 'Every character.', h('br'), 'Every ', h('em', {}, 'handoff.')),
        h('p', { class: 'lede' }, 'People ask and approve. AI agents propose and do the legwork. The target decides at a cycle boundary. The verifier’s statistics judge. Each line below is a handoff the journal recorded, weighted by how often it happened.'),
        h('h2', { style: 'margin-top:18px' }, 'The balance'), tiles, bar,
        h('p', { class: 'notice' }, 'Counts of journal events in the window shown. AI acting more often than people is expected: agents do the legwork, people make the decisions that matter.'))),
    h('section', { class: 'card', 'aria-label': 'The cast' }, h('h2', {}, 'The cast'),
      h('div', { class: 'row cast-tools' }, pick, play, line), stage, caption, simNote),
    h('div', { class: 'cast-grid' },
      h('section', { class: 'card', 'aria-label': 'Character' }, h('h2', {}, 'Character'), detail),
      h('section', { class: 'card', 'aria-label': 'Live handoffs' }, h('h2', {}, 'Live handoffs'), feed)));

  // --------------------------------------------------------- state ----
  let C = colors(), pos = new Map(), W = 0, H = 0, sel = null, replaying = null;
  const sparks = [], pulses = new Map(), lastByRun = new Map();
  const char = (id) => data.characters.find((c) => c.id === id);
  const simTarget = (c) => c.kind === 'target' && data.simulated;
  const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
  // a ring on a character; with no frames running (reduced motion) draw it, then draw it away
  const pulse = (id) => { pulses.set(id, performance.now()); view.kick(); if (still()) { view.redraw(); setTimeout(() => view.redraw(), 1500); } };
  const seedRuns = () => { lastByRun.clear(); for (const e of data.recent) { if (!e.run) continue; lastByRun.set(e.run, e.actor || 'system'); if (isTargetCall(e)) lastByRun.set(e.run, 'target'); } };

  const placeLabels = () => {
    const focus = document.activeElement && labels.contains(document.activeElement) ? document.activeElement.dataset.id : null;
    labels.replaceChildren(...data.characters.map((c) => {
      const p = pos.get(c.id); if (!p) return null;
      const b = h('button', { type: 'button', class: `cn ${c.kind}`, 'data-id': c.id, 'aria-pressed': String(sel === c.id),
        'aria-label': `${c.name}${simTarget(c) ? ' (a simulation, not QNX)' : ''}, ${KIND[c.kind]}: ${c.role}. ${c.events} journal events.`, style: `left:${p[0]}px;top:${p[1] + radius(c) + 6}px`,
        onclick: () => select(c.id) }, c.name, simTarget(c) ? h('small', { class: 'sim' }, 'SIM') : null, h('small', {}, String(c.events)));
      return b;
    }).filter(Boolean));
    if (focus) { const f = labels.querySelector(`[data-id="${CSS.escape(focus)}"]`); if (f) f.focus({ preventScroll: true }); }
  };
  const relayout = () => { pos = layout(data.characters, W, H); placeLabels(); };

  const paintSide = () => {
    const b = data.balance, tot = Math.max(1, b.ai + b.people + b.target + b.judged);
    X.calm(() => {
      for (const [k, l] of BAL) { const v = tiles.querySelector(`[data-k="${CSS.escape(l)}"] .v`); if (v.textContent !== String(b[k])) v.textContent = String(b[k]); }
    });
    BAL.forEach(([k], i) => { bar.children[i].style.width = `${(100 * b[k]) / tot}%`; });
    bar.setAttribute('aria-label', `Balance: ${BAL.map(([k, l]) => `${l} ${b[k]}`).join(', ')}.`);
    summary.setAttribute('aria-label', `Cast diagram: ${data.characters.length} characters and ${data.links.length} kinds of handoff in the last ${data.window.events} journal events. Use the character buttons to read each one.`);
    empty.textContent = data.characters.length ? '' : 'Nothing in the journal yet. Ask something to see the cast at work.';
    empty.hidden = !empty.textContent;
    simNote.hidden = !data.simulated;
  };
  const feedItem = (e) => h('li', {},
    h('time', {}, new Date((e.t || 0) / 1e6).toLocaleTimeString()), ' ',
    h('button', { type: 'button', class: 'linkish', onclick: () => select(e.actor) }, (e.actor || 'system').replace(/^\w+:/, '')), ' ',
    h('span', { class: 'mono' }, e.ev), e.subject ? h('span', { class: 'muted' }, ` · ${e.subject}`) : null);
  const paintFeed = () => { X.calm(() => feed.replaceChildren(...data.recent.slice(-30).reverse().map(feedItem))); };
  const select = (id) => {
    sel = id;
    labels.querySelectorAll('.cn').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.id === id)));
    const c = char(id);
    if (!c) { detail.replaceChildren(X.h('p', { class: 'muted' }, 'Choose a character on the stage.')); return; }
    const out = data.links.filter((l) => l.from === id).slice(0, 6), inn = data.links.filter((l) => l.to === id).slice(0, 6);
    const li = (l, other) => h('li', {}, h('button', { type: 'button', class: 'linkish', onclick: () => select(other) }, other.replace(/^\w+:/, '')), h('span', { class: 'muted' }, ` × ${l.n}`));
    detail.replaceChildren(
      h('h3', { class: 'xh' }, c.name), h('p', {}, h('span', { class: `src cast-${c.kind}` }, KIND[c.kind]), ' ', c.role, simTarget(c) ? h('b', {}, ' This target is a simulation, not QNX.') : null),
      h('div', { class: 'readouts' }, h('div', {}, h('span', {}, 'journal events'), h('b', {}, String(c.events))),
        h('div', {}, h('span', {}, 'hands work to'), h('b', {}, String(out.length))), h('div', {}, h('span', {}, 'receives from'), h('b', {}, String(inn.length)))),
      c.last ? h('p', { class: 'muted' }, `Last: ${c.last.ev}${c.last.subject ? ` · ${c.last.subject}` : ''} · ${ago(c.last.t)}`) : null,
      h('div', { class: 'cast-io' },
        h('div', {}, h('h3', {}, 'Hands work to'), out.length ? h('ul', {}, ...out.map((l) => li(l, l.to))) : h('p', { class: 'muted' }, 'nobody yet')),
        h('div', {}, h('h3', {}, 'Receives work from'), inn.length ? h('ul', {}, ...inn.map((l) => li(l, l.from))) : h('p', { class: 'muted' }, 'nobody yet'))));
    view.redraw();
  };

  // ------------------------------------------------------- drawing ----
  const spark = (from, to, label) => {
    if (!pos.get(from) || !pos.get(to)) { if (pos.get(to)) pulse(to); return; }
    sparks.push({ from, to, t0: performance.now(), label });
    if (sparks.length > 60) sparks.shift();
    view.kick();
    if (still()) pulse(to);
  };
  const view = animate(canvas, (ctx, w, hh, t) => {
    if (w !== W || hh !== H) { W = w; H = hh; relayout(); }
    const now = performance.now(), still = matchMedia('(prefers-reduced-motion: reduce)').matches;
    ctx.clearRect(0, 0, W, H);
    const g = ctx.createRadialGradient(W * 0.52, H * 0.5, 10, W * 0.52, H * 0.5, Math.max(W, H) * 0.6);
    const hc = document.documentElement.dataset.contrast === 'more';
    g.addColorStop(0, hc ? '#000' : '#1a1210'); g.addColorStop(1, hc ? '#000' : '#08090a'); ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
    // the agents' orbit, faint
    if (pos.orbit) { const [ox, oy, orx, ory] = pos.orbit; ctx.strokeStyle = '#ffffff0d'; ctx.setLineDash([2, 6]); ctx.beginPath(); ctx.ellipse(ox, oy, orx, ory, 0, 0, Math.PI * 2); ctx.stroke(); ctx.setLineDash([]); }
    const near = sel ? new Set([sel, ...data.links.filter((l) => l.from === sel || l.to === sel).flatMap((l) => [l.from, l.to])]) : null;
    // handoffs
    for (const l of data.links) {
      const a = pos.get(l.from), b = pos.get(l.to); if (!a || !b) continue;
      const cv = curve(a, b), fa = char(l.from), fb = char(l.to);
      const on = !near || (near.has(l.from) && near.has(l.to) && (l.from === sel || l.to === sel));
      const grad = ctx.createLinearGradient(a[0], a[1], b[0], b[1]);
      grad.addColorStop(0, colorOf(C, fa && fa.kind)); grad.addColorStop(1, colorOf(C, fb && fb.kind));
      ctx.globalAlpha = on ? 0.5 : 0.08; ctx.strokeStyle = grad; ctx.lineWidth = 0.7 + Math.log2(1 + l.n) * 0.9;
      ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.quadraticCurveTo(cv[1][0], cv[1][1], b[0], b[1]); ctx.stroke();
      // decoration: dots drifting from giver to receiver
      if (!still && on) {
        const k = Math.min(3, Math.ceil(Math.log2(l.n + 1)));
        for (let j = 0; j < k; j++) { const p = (t * (0.08 + 0.03 * k) + j / k) % 1, q = at(cv, p); ctx.globalAlpha = 0.55 * Math.sin(Math.PI * p); ctx.fillStyle = colorOf(C, fb && fb.kind); ctx.beginPath(); ctx.arc(q[0], q[1], 1.6, 0, 7); ctx.fill(); }
      }
    }
    ctx.globalAlpha = 1;
    // real events in flight
    for (let i = sparks.length - 1; i >= 0; i--) {
      const s = sparks[i], p = still ? 1 : Math.min(1, (now - s.t0) / 900);
      const a = pos.get(s.from), b = pos.get(s.to);
      if (!a || !b) { sparks.splice(i, 1); continue; }
      const cv = curve(a, b), e = 1 - (1 - p) ** 2;
      if (!still) for (let k = 6; k >= 0; k--) { const q = at(cv, Math.max(0, e - k * 0.035)); ctx.globalAlpha = (1 - k / 7) * 0.9; ctx.fillStyle = k ? C.ember : '#fff'; ctx.beginPath(); ctx.arc(q[0], q[1], k ? 3 - k * 0.3 : 4, 0, 7); ctx.fill(); }
      ctx.globalAlpha = 1;
      if (p >= 1) { pulses.set(s.to, now); sparks.splice(i, 1); }
    }
    // characters
    for (const c of data.characters) {
      const p = pos.get(c.id); if (!p) continue;
      const r = radius(c), col = colorOf(C, c.kind), dim = near && !near.has(c.id);
      ctx.globalAlpha = dim ? 0.3 : 1;
      const pt = pulses.get(c.id), age = pt ? (now - pt) / 1400 : 2;
      if (age < 1) { ctx.strokeStyle = col; ctx.globalAlpha = (1 - age) * (dim ? 0.3 : 0.9); ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(p[0], p[1], r + 4 + (still ? 6 : age * 18), 0, 7); ctx.stroke(); ctx.globalAlpha = dim ? 0.3 : 1; }
      const glow = ctx.createRadialGradient(p[0], p[1], r * 0.4, p[0], p[1], r * 2.4);
      glow.addColorStop(0, `${col}55`); glow.addColorStop(1, `${col}00`); ctx.fillStyle = glow; ctx.beginPath(); ctx.arc(p[0], p[1], r * 2.4, 0, 7); ctx.fill();
      ctx.fillStyle = C.ink; ctx.beginPath(); ctx.arc(p[0], p[1], r, 0, 7); ctx.fill();
      ctx.strokeStyle = col; ctx.lineWidth = c.kind === 'target' ? 3 : 2; ctx.beginPath(); ctx.arc(p[0], p[1], r, 0, 7); ctx.stroke();
      if (c.kind === 'target') { ctx.beginPath(); ctx.arc(p[0], p[1], r + 4, 0, 7); ctx.lineWidth = 1; ctx.stroke(); }
      if (sel === c.id) { ctx.setLineDash([3, 3]); ctx.beginPath(); ctx.arc(p[0], p[1], r + 8 + (still ? 0 : Math.sin(t * 3) * 1.5), 0, 7); ctx.stroke(); ctx.setLineDash([]); }
      ctx.fillStyle = col; ctx.font = `600 ${Math.round(r * 0.85)}px ui-monospace, monospace`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(c.kind === 'target' ? '◎' : c.name.slice(0, 2).toUpperCase(), p[0], p[1] + 0.5);
      ctx.globalAlpha = 1;
    }
  }, 60);

  // ------------------------------------------------------ live data ----
  let refetchT = 0;
  const refetch = async () => {
    const d = await X.api('/api/cast');
    if (!stage.isConnected) return;
    const grew = d.characters.map((c) => c.id).join() !== data.characters.map((c) => c.id).join();
    data = d; C = colors();
    if (grew) relayout(); else X.calm(placeLabels);
    paintSide(); if (!replaying) paintFeed();
    if (sel) select(sel);
    view.redraw();
  };
  cs.onEvent = (e) => {
    if (!stage.isConnected) { cs.onEvent = null; return; }
    if (!e || e.ev === 'ledger') return;
    const actor = e.actor || 'system';
    const show = !replaying;
    if (e.run) {
      const from = lastByRun.get(e.run);
      if (show) { if (from && from !== actor) spark(from, actor, e.subject); else pulse(actor); }
      lastByRun.set(e.run, actor);
      if (isTargetCall(e)) { if (show) setTimeout(() => spark(actor, 'target', e.subject), 450); lastByRun.set(e.run, 'target'); }
    } else if (show) pulse(actor);
    if (!replaying) { X.calm(() => feed.prepend(feedItem(e))); while (feed.children.length > 30) feed.lastElementChild.remove(); }
    clearTimeout(refetchT); refetchT = setTimeout(() => refetch().catch(() => {}), 1200);
  };
  X.live(stage, 20000, refetch);
  const recolor = () => { if (!stage.isConnected) return removeEventListener('twig:contrast', recolor); C = colors(); view.redraw(); };
  addEventListener('twig:contrast', recolor);

  // --------------------------------------------------------- replay ----
  let replayT = 0;
  function stopReplay(msg) {
    clearTimeout(replayT); replaying = null; play.textContent = 'Replay'; play.setAttribute('aria-pressed', 'false');
    if (msg) line.textContent = msg;
  }
  async function startReplay() {
    const rid = pick.value;
    if (!rid) { line.textContent = 'Choose a run to replay.'; return; }
    let st;
    try { st = await X.api(`/api/cast?run=${encodeURIComponent(rid)}`); } catch (e) { line.textContent = e.message; return; }
    if (!stage.isConnected) return;
    const story = st.story, token = {}, more = st.truncated ? ' (the first 2000 events)' : '';
    replaying = token; play.textContent = 'Stop'; play.setAttribute('aria-pressed', 'true');
    feed.replaceChildren();
    let i = 0;
    const step = () => {
      if (replaying !== token || !stage.isConnected) return;
      if (i >= story.length) { stopReplay(`Replay finished: ${story.length} recorded handoffs of this run${more}, in journal order.`); paintFeed(); return; }
      const s = story[i++];
      if (s.from) spark(s.from, s.to, s.subject); else pulse(s.to);
      line.textContent = `${i}/${story.length} · #${s.seq} ${s.ev}${s.subject ? ` · ${s.subject}` : ''} → ${String(s.to).replace(/^\w+:/, '')}`;
      X.calm(() => feed.prepend(feedItem({ t: s.t, actor: s.to, ev: s.ev, subject: s.subject })));
      replayT = setTimeout(step, s.to === 'target' ? 700 : 480);
    };
    step();
  }

  seedRuns(); paintSide(); paintFeed();
  select(opts.replay ? null : (data.characters.find((c) => c.kind === 'person') || data.characters[0] || {}).id);
  if (opts.replay) { pick.value = opts.replay; startReplay(); }
}
