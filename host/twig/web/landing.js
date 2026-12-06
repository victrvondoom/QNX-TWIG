// The landing page: public, no token needed. Two things on it are live and
// both are read from this server, never invented: its health (/api/health)
// and the procedures its engine runs (/api/procedures), drawn as swimlanes so
// a visitor can see who holds control at every step.
import { $, h } from './dom.js';
import { token, whoIs, initContrast } from './session.js';
import { field } from './viz.js';
import { startMotion } from './motion.js';

initContrast($('#contrast'));
startMotion();
field($('#field'));

// ------------------------------------------------------------ sign-in CTA ---
// Someone already signed in (the server still accepts their token) goes
// straight to the console; anyone else is offered the sign-in page.
(async () => {
  if (!token()) return;
  const res = await whoIs(token());
  if (!res.me) return;
  for (const a of [$('#cta-top'), $('#cta-main'), ...document.querySelectorAll('[data-cta]')]) {
    a.href = '/console'; a.textContent = a.id === 'cta-top' ? 'Open console' : `Continue as ${res.me.name}`;
  }
})();

// --------------------------------------------------------------- pulse ---
async function pulse() {
  const el = $('#pulse'), txt = $('#pulse-text');
  const hz = await fetch('/api/health').then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (!hz) { el.className = 'pulse'; txt.textContent = 'This server did not answer just now.'; return; }
  const n = hz.targets;
  el.className = `pulse ${hz.kill_switch ? 'alarm' : 'on'}`;
  txt.textContent = hz.kill_switch
    ? `This server, now: reachable · KILL SWITCH ON, every experiment is stopped · ${n} target${n === 1 ? '' : 's'} attached`
    : `This server, now: reachable · ${n} target${n === 1 ? '' : 's'} attached · kill switch off · store schema ${hz.schema}`;
}
pulse(); setInterval(pulse, 15000);

// ------------------------------------------------------------- the loop ---
const LANES = [
  ['ai', 'AI proposes', 'an agent does the work'],
  ['person', 'A person approves', 'nothing moves until they do'],
  ['target', 'The target decides', 'the device answers, admits or refuses'],
  ['judge', 'Statistics judge', 'the verdict comes from the ledger'],
];
const AGENT = (s) => s.agent.replace(/^\w/, (c) => c.toUpperCase());

// One procedure becomes columns, each owned by one lane. A step that needs an
// approver gets a person's column first; a step that reaches a device sits in
// the target's lane; the verifier's statistics sit in the judges' lane.
function columns(proc) {
  const cols = [];
  for (const s of proc.steps) {
    if (s.approval) {
      cols.push({ lane: 'person', id: `approve ${s.id}`, title: 'A person approves', step: s,
        text: `An approver reads the plan and approves or rejects "${s.id}". Until then the ${s.agent} waits and the target is not touched.` });
    }
    const lane = s.judge ? 'judge' : s.changes_target || s.skill.startsWith('target.') ? 'target' : 'ai';
    const gate = s.gate ? s.gate.replace(/^\$/, '').replace('=', ' must be ') : '';
    cols.push({ lane, id: s.id, title: s.id, step: s,
      text: `${AGENT(s)} agent: ${s.role || 'part of the procedure'}. Skill ${s.skill}${s.deps.length ? `, after ${s.deps.join(', ')}` : ', first'}.`
        + (s.changes_target ? ' This step changes what the target runs; the target can still refuse it.' : s.target ? ' It reads from the target and changes nothing there.' : '')
        + (s.standby ? ' It stands by and runs only if a stage fails, to put the old value back without waiting for anyone.' : '')
        + (s.judge ? ' Its result is a statistical verdict, not an opinion.' : '')
        + (gate ? ` It stops the run unless ${gate}.` : '') });
  }
  return cols;
}

async function loop() {
  const root = $('#loop-app');
  let procs;
  try { procs = await fetch('/api/procedures').then((r) => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); }); } catch (e) {
    root.replaceChildren(h('p', { class: 'err' }, `Could not read the procedures from this server (${e.message}).`)); return;
  }
  let pi = 0, ci = 0, timer = 0, autoplayed = false;
  const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
  const tabs = h('div', { class: 'loop-tabs', role: 'tablist', 'aria-label': 'Procedure' });
  const lanes = h('div', { class: 'lanes', id: 'loop-panel', role: 'tabpanel', tabindex: '-1' });
  const detail = h('div', { class: 'loop-detail', 'aria-live': 'polite' });
  const tally = h('div', { class: 'tiles loop-tally' });
  const prev = h('button', { type: 'button', class: 'ghost', onclick: () => go(ci - 1) }, '← Back');
  const play = h('button', { type: 'button', 'aria-pressed': 'false', onclick: () => (timer ? stop() : start()) }, 'Play');
  const next = h('button', { type: 'button', class: 'ghost', onclick: () => go(ci + 1) }, 'Next →');
  const where = h('span', { class: 'mono muted' });
  root.replaceChildren(tabs, h('div', { class: 'row loop-ctl' }, prev, play, next, where), lanes, h('div', { class: 'loop-low' }, detail, tally));

  // the tab pattern: one tab in the Tab order, arrows move between them, the panel is labelled by the chosen one
  const choose = (i, focus) => { stop(); pi = (i + procs.length) % procs.length; ci = 0; build(); if (focus) tabEls[pi].focus(); };
  const tabEls = procs.map((p, i) => h('button', { type: 'button', role: 'tab', id: `loop-tab-${i}`, 'aria-controls': 'loop-panel', onclick: () => choose(i) }, p.title));
  tabs.replaceChildren(...tabEls);
  tabs.addEventListener('keydown', (e) => {
    const k = { ArrowRight: pi + 1, ArrowLeft: pi - 1, Home: 0, End: procs.length - 1 }[e.key];
    if (k !== undefined) { e.preventDefault(); choose(k, true); }
  });
  const paintTabs = () => tabEls.forEach((b, i) => { b.setAttribute('aria-selected', String(i === pi)); b.tabIndex = i === pi ? 0 : -1; b.classList.toggle('on', i === pi); });
  let cols = [], cells = [];
  const laneOf = (k) => LANES.findIndex(([x]) => x === k);
  // build the swimlanes once per procedure; moving between steps only marks cells
  function build() {
    paintTabs();
    lanes.setAttribute('aria-labelledby', `loop-tab-${pi}`);
    cols = columns(procs[pi]);
    lanes.style.setProperty('--n', cols.length);
    cells = cols.map((c, i) => h('button', { type: 'button', class: `cell ${c.lane}${c.step.standby && c.lane !== 'person' ? ' standby' : ''}`, style: `grid-column:${i + 2};grid-row:${laneOf(c.lane) + 2}`,
      'aria-label': `Step ${i + 1} of ${cols.length}: ${c.title}, ${LANES[laneOf(c.lane)][1]}`, onclick: () => { stop(); go(i); } },
    c.lane === 'person' ? 'approve' : c.title, h('small', {}, c.lane === 'person' ? c.step.id : c.step.standby ? 'standby' : c.step.agent)));
    lanes.replaceChildren(h('span', { class: 'lane-corner', 'aria-hidden': 'true' }),
      ...LANES.map(([k, name, sub], r) => h('div', { class: `lane-h ${k}`, style: `grid-row:${r + 2}` }, h('b', {}, name), h('small', {}, sub))),
      ...cols.map((c, i) => h('span', { class: 'col-n mono', style: `grid-column:${i + 2};grid-row:1`, 'aria-hidden': 'true' }, String(i + 1))),
      ...cells);
    const count = (k) => cols.filter((x) => x.lane === k).length;
    tally.replaceChildren(...LANES.map(([k, name]) => h('div', { class: `tile lane-${k}` }, h('div', { class: 'v' }, String(count(k))), h('div', { class: 'l' }, name))));
    mark();
  }
  function mark() {
    cells.forEach((el, i) => { el.classList.toggle('on', i === ci); el.classList.toggle('past', i < ci); if (i === ci) el.setAttribute('aria-current', 'step'); else el.removeAttribute('aria-current'); });
    const c = cols[ci];
    where.textContent = `${ci + 1} / ${cols.length}`;
    prev.disabled = ci === 0; next.disabled = ci === cols.length - 1;
    detail.replaceChildren(h('span', { class: `who ${c.lane}` }, LANES[laneOf(c.lane)][1]), h('h3', {}, c.title), h('p', {}, c.text));
    const on = cells[ci], head = 150;
    if (lanes.scrollWidth > lanes.clientWidth && (on.offsetLeft < lanes.scrollLeft + head || on.offsetLeft + on.offsetWidth > lanes.scrollLeft + lanes.clientWidth)) {
      lanes.scrollTo({ left: Math.max(0, on.offsetLeft - head - 12), behavior: still() ? 'auto' : 'smooth' });
    }
  }
  function go(i) { ci = Math.max(0, Math.min(cols.length - 1, i)); mark(); }
  function start() {
    play.textContent = 'Pause'; play.setAttribute('aria-pressed', 'true'); detail.setAttribute('aria-live', 'off');
    if (ci >= cols.length - 1) ci = -1;
    const tick = () => { if (ci >= cols.length - 1) return stop(); go(ci + 1); timer = setTimeout(tick, 1500); };
    tick();
  }
  function stop() { clearTimeout(timer); timer = 0; play.textContent = 'Play'; play.setAttribute('aria-pressed', 'false'); detail.setAttribute('aria-live', 'polite'); }
  lanes.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { e.preventDefault(); stop(); go(ci + (e.key === 'ArrowRight' ? 1 : -1)); cells[ci].focus(); }
  });
  build();
  // play once when the loop first comes into view, unless the visitor asked for less motion
  if (!still() && 'IntersectionObserver' in window) {
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting && !autoplayed) { autoplayed = true; io.disconnect(); start(); } }, { threshold: 0.5 });
    io.observe(lanes);
  }
}
loop();

// "Inside": the console's views and this build's modules, listed by the server (/api/modules), never typed here.
(async () => {
  const ul = document.getElementById('inside-list'); if (!ul) return;
  const mods = await fetch('/api/modules').then((r) => (r.ok ? r.json() : null)).catch(() => null);
  ul.textContent = '';
  if (!mods) { const li = document.createElement('li'); li.className = 'muted'; li.textContent = 'The server did not answer, so this list is empty rather than guessed.'; ul.append(li); return; }
  const add = (title, blurb, href) => {
    const li = document.createElement('li'), b = document.createElement('b'), sp = document.createElement('span');
    if (href) { const a = document.createElement('a'); a.href = href; a.textContent = title; b.append(a); } else b.textContent = title;
    sp.textContent = blurb; li.append(b, sp); ul.append(li);
  };
  for (const c of mods.console) add(c.title, c.blurb);
  for (const m of mods.modules) add(m.title, m.blurb, m.href && '/login?next=' + encodeURIComponent(m.href));
  const nav = document.querySelector('.sitenav');
  for (const m of mods.modules) if (m.nav && nav) { const a = document.createElement('a'); a.href = '/login?next=' + encodeURIComponent(m.href); a.textContent = m.title; nav.append(a); }
})();
