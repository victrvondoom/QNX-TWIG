// Motion for the console: words that rise into place, panels that reveal as
// they scroll in, numbers that count to their new value, surfaces that follow
// the pointer and a nav indicator that slides to the current view.
//
// Presentation only. It never changes what a value is: a counted number always
// ends on the exact text the app wrote, and the text a reader (or a screen
// reader, or a test) gets from the DOM is unchanged, word for word. None of it
// runs under prefers-reduced-motion. It needs no change to the code that
// renders a view: a MutationObserver picks up whatever the app puts on screen.

const RM = matchMedia('(prefers-reduced-motion: reduce)');
const still = () => RM.matches;

// what moves
const WORDS = 'h1, h2, h3, p, summary, .reply, .kicker, .door .k, .door .d, .tile .l, .rule, .crumb';
const REVEAL = '.card, .door, .tile, .chip, .caps li, tbody tr, .legend span, .site-list li, .timeline li';
const COUNT = '.tile .v, .door .n, .readout b, .readouts b, .ticker b, #ap-count, [data-count]';
// text inside these is never split: controls keep their exact text nodes
const SKIP = 'a, button, select, option, textarea, input, label, svg, canvas, code, pre, kbd, script, style, time, #voice-line, #x-transcript, [data-still]';
const MAX_WORDS = 160;

let calmDepth = 0;                       // > 0 while a view re-renders in place
const shown = new WeakMap();             // counter element -> text on screen now
const running = new WeakMap();           // counter element -> {raf, busy}
const target = new WeakMap();            // counter element -> text the app last wrote
const ours = new WeakSet();              // text nodes motion.js wrote
const lastByKey = new Map();             // counter key -> last number shown (survives a re-render)
const watched = new Set();               // elements waiting to scroll into view

// ------------------------------------------------------------------ words --
const delay = (i) => (i < 28 ? i * 26 : 728 + Math.min(i - 28, 60) * 6);

function splitWords(el) {
  if (still() || calmDepth) return;
  const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  const todo = [];
  let words = 0;
  for (let t = walk.nextNode(); t; t = walk.nextNode()) {
    if (!t.data.trim()) continue;
    const p = t.parentElement;
    if (!p || p.classList.contains('w')) continue;
    const s = p.closest(SKIP);
    if (s && el.contains(s)) continue;
    todo.push(t);
    words += t.data.trim().split(/\s+/).length;
  }
  if (!todo.length) return;
  let i = el.querySelectorAll('.w').length;
  if (i + words > MAX_WORDS) return;       // long prose arrives as one block
  for (const t of todo) {
    // one inline wrapper per text node, so a flex parent keeps the spaces
    const ws = document.createElement('span');
    ws.className = 'ws';
    for (const part of t.data.split(/(\s+)/)) {
      if (!part) continue;
      if (/^\s+$/.test(part)) { ws.append(part); continue; }
      const w = document.createElement('span');
      w.className = 'w';
      w.textContent = part;
      w.style.animationDelay = `calc(var(--d, 0ms) + ${delay(i++)}ms)`;
      ws.append(w);
    }
    t.replaceWith(ws);
  }
  el.setAttribute('data-words', '');
  watch(el);
}

// ----------------------------------------------------------------- reveal --
const io = 'IntersectionObserver' in window ? new IntersectionObserver((entries) => {
  let k = 0;
  for (const e of entries) {
    if (!e.isIntersecting) continue;
    const el = e.target;
    io.unobserve(el); watched.delete(el);
    el.style.setProperty('--d', `${Math.min(k++, 12) * 55}ms`);
    el.classList.add('seen');
    if (el.matches(COUNT)) firstCount(el);
  }
}, { threshold: 0 }) : null;

function watch(el) {
  if (!io || still() || calmDepth) { el.classList.add('seen'); return; }
  watched.add(el); io.observe(el);
}

function reveal(el) {
  if (el.hasAttribute('data-rv')) return;
  if (still() || calmDepth) return;      // a re-render in place does not re-enter
  el.setAttribute('data-rv', '');
  watch(el);
}

// ---------------------------------------------------------------- numbers --
const NUM = /^(\D*?)(-?(?:\d{1,3}(?:,\d{3})+|\d+))(\.\d+)?(\D*)$/;
function parse(text) {
  const m = NUM.exec(String(text).trim());
  if (!m || /\d/.test(m[4])) return null;
  const v = parseFloat(m[2].replace(/,/g, '') + (m[3] || ''));
  if (!Number.isFinite(v) || Math.abs(v) > 1e12) return null;
  const dec = m[3] ? m[3].length - 1 : 0, commas = m[2].includes(',');
  return { v, dec, fmt: (x) => m[1] + (commas ? x.toLocaleString('en-US', { minimumFractionDigits: dec, maximumFractionDigits: dec }) : x.toFixed(dec)) + m[4] };
}
function keyOf(el) {
  const k = el.closest('[data-k]');
  if (k) return `k:${k.dataset.k}`;
  if (el.id) return `#${el.id}`;
  const box = el.closest('.tile, .door, .readouts > div');
  const l = box && box.querySelector('.l, .k, span');
  return l ? `l:${l.textContent}` : null;
}
// The live region that holds el is marked busy while a number counts, so a
// screen reader hears the final value once, not every frame. Counters outside
// the view (the nav badge) leave it alone.
let busyN = 0;
function busy(el, on) {
  const v = document.getElementById('view');
  if (!v || !v.contains(el)) return false;
  busyN = Math.max(0, busyN + (on ? 1 : -1));
  if (busyN) v.setAttribute('aria-busy', 'true'); else v.removeAttribute('aria-busy');
  return true;
}
// Our frames are written as text nodes we created, so the observer can tell
// them from a value the app wrote, even when the two texts are the same.
function paint(el, text) {
  const n = document.createTextNode(text);
  ours.add(n);
  el.replaceChildren(n);
  shown.set(el, text);
}
function stop(el) {
  const r = running.get(el);
  if (!r) return;
  cancelAnimationFrame(r.raf);
  running.delete(el);
  el.removeAttribute('data-counting');
  if (r.busy) busy(el, false);
}
// Count from `from` to the value the app last wrote. Only whole numbers count:
// a statistic with decimals (a p-value, an effect size) is never shown passing
// through values it does not have.
function countTo(el, from) {
  stop(el);
  const text = target.get(el) ?? el.textContent, p = parse(text);
  shown.set(el, el.textContent);
  if (!p || p.dec || from === null || from === undefined || from === p.v || still() || document.hidden) {
    if (el.textContent !== text) paint(el, text);
    return;
  }
  const t0 = performance.now(), dur = 900, d = p.v - from;
  el.setAttribute('data-counting', '');
  const r = { raf: 0, busy: busy(el, true) };
  running.set(el, r);
  const step = (now) => {
    if (running.get(el) !== r) return;
    if (!el.isConnected) { stop(el); return; }
    const t = Math.min(1, (now - t0) / dur), e = 1 - (1 - t) ** 3;
    const end = target.get(el) ?? text;                     // always finish on the app's latest text
    const out = t < 1 ? p.fmt(Math.round(from + d * e)) : end;
    if (out !== el.textContent) paint(el, out);
    if (t < 1) r.raf = requestAnimationFrame(step); else stop(el);
  };
  r.raf = requestAnimationFrame(step);
}
function remember(el) {
  const k = keyOf(el), p = parse(target.get(el) ?? el.textContent);
  if (k && p) lastByKey.set(k, p.v);
}
function firstCount(el) {
  const k = keyOf(el), prev = k ? lastByKey.get(k) : undefined;
  remember(el);
  countTo(el, prev !== undefined ? prev : 0);
}
function counterAdded(el) {
  target.set(el, el.textContent);
  shown.set(el, el.textContent);
  if (still()) { remember(el); return; }
  if (calmDepth) {                         // re-render: count from what was on screen before, if anything
    const k = keyOf(el), prev = k ? lastByKey.get(k) : undefined;
    remember(el);
    countTo(el, prev);
    return;
  }
  watch(el);                               // counts from zero once it scrolls into view
}
// The app wrote a value into a counter.
function counterChanged(el) {
  const text = el.textContent;
  if (text === target.get(el)) {           // the same value again: it is on screen now, so stop counting
    stop(el);
    shown.set(el, text);
    return;
  }
  const before = parse(shown.get(el) ?? '');
  target.set(el, text);
  remember(el);
  el.classList.remove('bump'); void el.offsetWidth; el.classList.add('bump');
  countTo(el, before ? before.v : null);
}

/** The text the app last wrote into a counter (what it is counting towards). */
export function valueOf(el) { return target.get(el) ?? el.textContent; }

// ------------------------------------------------------------------ scan ---
function scan(node) {
  if (node.nodeType !== 1) return;
  const all = (sel) => (node.matches(sel) ? [node] : []).concat([...node.querySelectorAll(sel)]);
  for (const el of all(REVEAL)) reveal(el);
  for (const el of all(COUNT)) if (!el.closest('[data-still]')) counterAdded(el);
  for (const el of all(WORDS)) splitWords(el);
}

function handle(records) {
  for (const r of records) {
    if (r.type === 'characterData') {
      const c = r.target.parentElement && r.target.parentElement.closest(COUNT);
      if (c) counterChanged(c);
      continue;
    }
    const t = r.target.nodeType === 1 ? r.target : null;
    if (!t) continue;
    if (t.matches(COUNT)) {
      if (![...r.addedNodes].every((n) => ours.has(n))) counterChanged(t);
      continue;
    }
    let text = false;
    for (const n of r.addedNodes) {
      if (n.nodeType === 1) scan(n);
      else if (n.nodeType === 3 && n.data.trim()) text = true;
    }
    if (text) { const w = t.closest(WORDS); if (w) splitWords(w); }
  }
  // forget elements that left the page before they were ever seen
  if (watched.size > 400) for (const el of watched) if (!el.isConnected) { io.unobserve(el); watched.delete(el); }
}

const mo = new MutationObserver(handle);

/** Run fn (which re-renders a view in place, e.g. a live refresh) without
 *  replaying entrances; numbers still count from their previous value. */
export function calm(fn) {
  calmDepth++;
  try { return fn(); } finally { handle(mo.takeRecords()); calmDepth--; }
}

/** Call fn every ms while el is on the page and the tab is visible. */
export function live(el, ms, fn) {
  let inflight = false;
  const id = setInterval(async () => {
    if (!el.isConnected) { clearInterval(id); return; }
    if (document.hidden || inflight) return;
    inflight = true;
    try { await fn(); } catch { /* the next tick retries; the view keeps its last good values */ } finally { inflight = false; }
  }, ms);
  return () => clearInterval(id);
}

// ---------------------------------------------------------------- pointer --
let pt = null, raf = 0, litCard = null, hot = null;
const px = (n) => `${Math.round(n)}px`;
function pointerFrame() {
  raf = 0;
  const e = pt;
  if (!e || still()) return;
  const root = document.documentElement.style;
  root.setProperty('--px', px(e.clientX)); root.setProperty('--py', px(e.clientY));
  const t = e.target instanceof Element ? e.target : null;
  const card = t && t.closest('.card');
  if (card !== litCard) { if (litCard) litCard.classList.remove('lit'); litCard = card; if (card) card.classList.add('lit'); }
  if (card) { const r = card.getBoundingClientRect(); card.style.setProperty('--mx', px(e.clientX - r.left)); card.style.setProperty('--my', px(e.clientY - r.top)); }
  const s = t && t.closest('.door, .tile');
  if (s !== hot) { if (hot) { hot.style.removeProperty('--rx'); hot.style.removeProperty('--ry'); } hot = s; }
  if (s) {
    const r = s.getBoundingClientRect(), x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
    s.style.setProperty('--mx', px(e.clientX - r.left)); s.style.setProperty('--my', px(e.clientY - r.top));
    if (s.classList.contains('door')) { s.style.setProperty('--ry', `${(x * 7).toFixed(2)}deg`); s.style.setProperty('--rx', `${(-y * 7).toFixed(2)}deg`); }
  }
}
function pointerOut() {
  pt = null;
  if (litCard) { litCard.classList.remove('lit'); litCard = null; }
  if (hot) { hot.style.removeProperty('--rx'); hot.style.removeProperty('--ry'); hot = null; }
  document.documentElement.style.removeProperty('--px'); document.documentElement.style.removeProperty('--py');
}

// ------------------------------------------------------------------- nav ---
function navInk() {
  const nav = document.getElementById('topnav');
  if (!nav) return;
  const ink = document.createElement('span');
  ink.className = 'nav-ink';
  ink.setAttribute('aria-hidden', 'true');
  nav.append(ink);
  nav.classList.add('has-ink');
  const place = () => {
    const b = nav.querySelector('button[aria-current=page]');
    if (!b || nav.hidden || b.hidden) { ink.style.opacity = '0'; return; }
    ink.style.opacity = '1';
    ink.style.setProperty('--x', `${b.offsetLeft + 6}px`);
    ink.style.setProperty('--w', `${Math.max(0, b.offsetWidth - 12)}px`);
  };
  new MutationObserver(place).observe(nav, { attributes: true, subtree: true, attributeFilter: ['aria-current', 'hidden'] });
  if ('ResizeObserver' in window) { const ro = new ResizeObserver(place); ro.observe(nav); nav.querySelectorAll('button').forEach((b) => ro.observe(b)); }
  place();
}

let started = false;
export function startMotion() {
  if (started) return;
  started = true;
  navInk();
  addEventListener('pointermove', (e) => { if (e.pointerType === 'touch') return; pt = e; if (!raf) raf = requestAnimationFrame(pointerFrame); }, { passive: true });
  document.documentElement.addEventListener('pointerleave', pointerOut);
  addEventListener('blur', pointerOut);
  RM.addEventListener('change', () => { if (still()) { pointerOut(); for (const el of watched) { io.unobserve(el); el.classList.add('seen'); } watched.clear(); } });
  scan(document.body);
  mo.observe(document.body, { childList: true, subtree: true, characterData: true });
}
