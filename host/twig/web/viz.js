// Canvas renderers for the console. No dependencies, no network, no innerHTML.
//
//   worldMap() the Exchange map: real coastlines (Natural Earth), sourced QNX
//            sites, this installation (set by an approver), and arcs only from
//            publisher-declared capsule origins. Globe and flat views morph.
//   field()  a decorative dot-matrix backdrop (sign-in page). It carries no data.
//   ticker() a marquee of live values supplied by the caller.
//
// Every animation runs only while its canvas is on screen and the tab is
// visible, stops for good once the canvas leaves the DOM, and draws a single
// still frame under prefers-reduced-motion.
import { valueOf } from './motion.js';

const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

export function animate(canvas, draw, fps = 60) {
  const ctx = canvas.getContext('2d');
  let w = 0, h = 0, raf = 0, onScreen = true, dead = false, last = 0;
  const t0 = performance.now();
  const render = (now) => { if (w && h) draw(ctx, w, h, (now - t0) / 1000); };
  const should = () => !dead && onScreen && !document.hidden && !reduced();
  const tick = (now) => {
    raf = 0;
    if (!canvas.isConnected) return stop();
    if (now - last >= 1000 / fps - 2) { last = now; render(now); }
    if (should()) raf = requestAnimationFrame(tick);
  };
  // left the page (after having been on it): stop, even when no frame is running (reduced motion, offscreen)
  let was = false;
  const left = () => { if (canvas.isConnected) { was = true; return false; } return was; };
  const kick = () => { if (left()) { if (!dead) stop(); return; } if (!raf && should()) raf = requestAnimationFrame(tick); };
  const size = () => {
    if (left()) return stop();
    const r = canvas.getBoundingClientRect(), dpr = Math.min(2, window.devicePixelRatio || 1);
    w = r.width; h = r.height;
    canvas.width = Math.max(1, Math.round(w * dpr)); canvas.height = Math.max(1, Math.round(h * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0); render(performance.now());
  };
  const ro = new ResizeObserver(size); ro.observe(canvas);
  const io = new IntersectionObserver(([e]) => { onScreen = e.isIntersecting; kick(); }); io.observe(canvas);
  const vis = () => kick(); document.addEventListener('visibilitychange', vis);
  const gone = new MutationObserver(() => { if (left()) stop(); });
  gone.observe(document.body, { childList: true, subtree: true });
  function stop() { dead = true; if (raf) cancelAnimationFrame(raf); ro.disconnect(); io.disconnect(); gone.disconnect(); document.removeEventListener('visibilitychange', vis); }
  size(); kick();
  return { redraw: () => render(performance.now()), kick, stop };
}

// FNV-1a: a stable 32-bit hash (decoration only: the field's sparkle).
const hash = (s) => { let x = 0x811c9dc5; for (const c of s) { x ^= c.codePointAt(0); x = Math.imul(x, 0x01000193) >>> 0; } return x; };
const rad = (d) => (d * Math.PI) / 180;
const vec = (lat, lon) => [Math.cos(rad(lat)) * Math.sin(rad(lon)), Math.sin(rad(lat)), Math.cos(rad(lat)) * Math.cos(rad(lon))];
const wrap = (d) => ((((d + 180) % 360) + 360) % 360) - 180;
const lerp = (a, b, t) => a + (b - a) * t;

// Colours come from the stylesheet's custom properties, so the map and the
// rest of the console share one palette. Fallbacks are the QNX tokens.
export function palette() {
  const cs = getComputedStyle(document.documentElement), v = (k, d) => (cs.getPropertyValue(k) || '').trim() || d;
  return { coral: v('--qnx-coral', '#ff443a'), ember: v('--qnx-ember', '#ff7a3d'), rose: v('--qnx-rose', '#ff4f8b'),
    ok: v('--ok', '#ff8a6b'), bad: v('--bad', '#8c62ff'), sand: v('--shared', '#f4ebe1'), warn: v('--warn', '#f3b13c') };
}

// Decode the 0.5-degree land bitmask served by /api/geo?land=1 into dots on a
// grid that keeps roughly even spacing on the sphere (fewer dots near the poles).
function landDots(land, step = 1.5) {
  const bits = Uint8Array.from(atob(land.bits), (c) => c.charCodeAt(0)), W = land.width, r = land.resolution_deg;
  const on = (lat, lon) => { const x = Math.min(W - 1, Math.floor((lon + 180) / r)), y = Math.min(land.height - 1, Math.floor((90 - lat) / r)), n = y * W + x; return (bits[n >> 3] >> (7 - (n & 7))) & 1; };
  const out = [];
  for (let lat = -88 + step / 2; lat < 88; lat += step) {
    const dl = step / Math.max(0.2, Math.cos(rad(lat)));
    for (let lon = -180 + dl / 2; lon < 180; lon += dl) if (on(lat, lon)) out.push(lat, lon);
  }
  return Float32Array.from(out);
}

/* -------------------------------------------------------------- world map -- */
// The Exchange map. Real geography (Natural Earth land, from the server), and
// only three kinds of point, each from stored data:
//   sites     public QNX office/lab locations, each with its source (reference only)
//   here      where an approver said this installation is (nothing if unset)
//   origins   where a capsule's publisher DECLARED they were (sealed, unverified)
// An arc is drawn only between a declared origin and here. Nothing is placed
// at an invented position: a capsule with no declared location is not drawn
// (the caller lists it beside the map).
//
// data = /api/geo?land=1 ; opts = { h, readout, onOpen(capsuleId), mode: 'globe'|'flat' }
export function worldMap(canvas, labels, data, { h, readout, onOpen, mode = 'globe' } = {}) {
  const dots = landDots(data.land);
  const dv = new Float32Array((dots.length / 2) * 3);
  for (let i = 0; i < dots.length / 2; i++) dv.set(vec(dots[i * 2], dots[i * 2 + 1]), i * 3);
  let C = palette(), model = null, hover = null, pinned = null;
  let morph = mode === 'flat' ? 1 : 0, want = morph, lon0 = 0, lat0 = 18, dragLon = 0, drag = null, auto = 0;
  const groupKey = (lat, lon) => `${lat.toFixed(1)},${lon.toFixed(1)}`;

  // ---- the model: rebuilt whenever the data changes (update()), never invented
  function build(d) {
    // the old nodes go away: forget them, but keep keyboard focus on the same origin
    const had = document.activeElement && labels.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    hover = pinned = null;
    if (readout) readout.setAttribute('hidden', '');
    labels.replaceChildren();
    const here = d.here ? { kind: 'here', lat: d.here.lat, lon: d.here.lon, label: d.here.label, v: vec(d.here.lat, d.here.lon) } : null;
    const sg = new Map();
    for (const s of d.sites) { const k = groupKey(s.lat, s.lon); if (!sg.has(k)) sg.set(k, []); sg.get(k).push(s); }
    const sites = [...sg.values()].map((g) => {
      const top = g.find((s) => s.kind === 'headquarters') || g.find((s) => s.kind === 'lab') || g.find((s) => s.kind === 'engineering') || g[0];
      return { kind: 'site', sites: g, lat: top.lat, lon: top.lon, v: vec(top.lat, top.lon), glyph: top.kind, city: top.city.replace(/ \(.*\)$/, ''),
        label: `${top.city.replace(/ \(.*\)$/, '')}${g.length > 1 ? ` ·${g.length}` : ''}`, prio: top.kind === 'headquarters' ? 3 : 1 };
    });
    const og = new Map();
    for (const c of d.capsules) {
      if (!c.location || c.origin !== 'imported') continue;
      const k = groupKey(c.location.lat, c.location.lon);
      if (!og.has(k)) og.set(k, []);
      og.get(k).push(c);
    }
    const origins = [...og.values()].map((caps, i) => {
      const L = caps[0].location, st = caps.map((c) => c.state), sim = caps.every((c) => c.simulated);
      const tone = st.includes('REPRODUCTION_DISAGREES') ? 'disagrees' : st.includes('LOCALLY_VALIDATED') ? 'validated' : 'imported';
      const pubs = [...new Set(caps.map((c) => c.publisher))];
      const o = { kind: 'origin', key: groupKey(L.lat, L.lon), caps, lat: L.lat, lon: L.lon, v: vec(L.lat, L.lon), tone, simulated: sim, phase: i * 0.29, prio: 4,
        label: L.label, small: caps.length > 1 ? String(caps.length) : null,
        sub: `${pubs.join(', ')} · declared ${L.label} (${L.lat}, ${L.lon}), not verified · ${caps.length} capsule${caps.length > 1 ? 's' : ''} · ${sim ? 'simulation / unverifiable' : 'QNX ledger'} · ${tone === 'imported' ? 'not yet reproduced' : tone === 'validated' ? 'validated here' : 'reproduction disagrees'}` };
      if (here) {
        const dot = Math.max(-1, Math.min(1, o.v[0] * here.v[0] + o.v[1] * here.v[1] + o.v[2] * here.v[2]));
        o.omega = Math.acos(dot);
        // same place as here: nothing to draw between them; antipodal: no unique great circle
        o.arc = o.omega > 1e-3 && o.omega < Math.PI - 1e-3;
      }
      return o;
    });
    const mine = d.capsules.filter((c) => c.origin === 'local');
    const published = mine.filter((c) => (c.published || []).length).length;
    if (here) { here.prio = 5; here.small = mine.length ? String(mine.length) : null; here.published = published; }
    // labels: real elements. Origins are buttons (open the capsule); the rest are text.
    const mk = (n) => {
      const isBtn = n.kind === 'origin';
      const el = h(isBtn ? 'button' : 'span', { class: isBtn ? `gl ${n.tone}` : n.kind === 'here' ? 'here-label' : 'pin-label', type: isBtn ? 'button' : null,
        style: 'position:absolute;left:0;top:0;white-space:nowrap', 'data-key': n.key || null,
        'aria-label': isBtn ? `${n.label}: ${n.sub}. Open` : null, 'aria-hidden': isBtn ? null : 'true',
        onclick: isBtn ? () => onOpen && onOpen(n.caps[0].id) : null },
      n.kind === 'here' ? `Here · ${n.label}` : n.label, n.small ? h('small', {}, n.small) : null);
      if (isBtn) {
        el.addEventListener('mouseenter', () => setHover(n)); el.addEventListener('focus', () => { pinned = n; turnTo(n.lat, n.lon); setHover(n); });
        el.addEventListener('mouseleave', () => setHover(null)); el.addEventListener('blur', () => { pinned = null; setHover(null); });
      }
      labels.append(el); n.el = el; n.w = 0;
    };
    [...sites, ...origins, ...(here ? [here] : [])].forEach(mk);
    if (had) { const el = labels.querySelector(`[data-key="${had}"]`); if (el) el.focus({ preventScroll: true }); }
    if (here) lon0 = here.lon; else if (origins.length) lon0 = origins[0].lon; else lon0 = 10;
    model = { here, sites, origins, all: [...(here ? [here] : []), ...origins, ...sites] };
  }

  function turnTo(lat, lon) { dragLon = lon - lon0; auto = 0; lat0 = Math.max(-40, Math.min(50, lat)); }
  function describe(n) {
    if (n.kind === 'site') return n.sites.map((s) => `${s.name} — ${s.kind}, ${s.city}, ${s.country} · source ${new URL(s.source).host}${s.note ? ` · ${s.note}` : ''}`).join('\n');
    if (n.kind === 'here') return `This installation: ${n.label} (${n.lat}, ${n.lon}) · set by an approver · ${n.small || 0} capsule(s) of its own${n.published ? ` · ${n.published} published as a link` : ''}`;
    return n.sub;
  }
  function setHover(n) {
    hover = n || pinned;
    if (readout) { if (hover) { readout.textContent = describe(hover); readout.removeAttribute('hidden'); } else readout.setAttribute('hidden', ''); }
    view.redraw();
  }

  // ---- interaction: drag to turn (globe) or pan (flat); hover finds the nearest point
  let proj = [];
  canvas.addEventListener('pointerdown', (e) => { drag = { x: e.clientX, lon: dragLon, moved: false }; canvas.setPointerCapture(e.pointerId); canvas.style.cursor = 'grabbing'; });
  canvas.addEventListener('pointermove', (e) => {
    if (drag) {
      const dx = e.clientX - drag.x; if (Math.abs(dx) > 3) drag.moved = true;
      dragLon = drag.lon - dx * (morph > 0.5 ? 0.35 : 0.3); view.redraw(); return;
    }
    const r = canvas.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
    let best = null, bd = 14 * 14;
    for (const q of proj) { const dd = (q.x - x) ** 2 + (q.y - y) ** 2; if (q.vis > 0.4 && dd < bd) { bd = dd; best = q.n; } }
    if (best !== hover) setHover(best);
  });
  const up = (e) => {
    if (drag && !drag.moved && hover && hover.kind === 'origin' && onOpen) onOpen(hover.caps[0].id);
    drag = null; canvas.style.cursor = 'grab';
    if (e && e.type === 'pointerleave') setHover(null);
  };
  canvas.addEventListener('pointerup', up); canvas.addEventListener('pointercancel', up); canvas.addEventListener('pointerleave', up);
  canvas.style.cursor = 'grab'; canvas.style.touchAction = 'pan-y';

  // ---- drawing
  const glyph = (ctx, kind, x, y, s, col) => {
    ctx.fillStyle = col; ctx.strokeStyle = col; ctx.lineWidth = 1.6; ctx.beginPath();
    if (kind === 'headquarters') { ctx.moveTo(x, y - s * 1.5); ctx.lineTo(x + s * 1.5, y); ctx.lineTo(x, y + s * 1.5); ctx.lineTo(x - s * 1.5, y); ctx.closePath(); ctx.fill(); }
    else if (kind === 'lab') { ctx.moveTo(x, y - s * 1.3); ctx.lineTo(x + s * 1.2, y + s); ctx.lineTo(x - s * 1.2, y + s); ctx.closePath(); ctx.fill(); }
    else if (kind === 'engineering') { ctx.rect(x - s, y - s, s * 2, s * 2); ctx.fill(); }
    else { ctx.arc(x, y, s, 0, 7); ctx.stroke(); }
  };
  const siteCol = (k) => ({ headquarters: C.coral, lab: C.ember, engineering: C.rose }[k] || C.coral);
  const toneCol = (t) => ({ validated: C.coral, disagrees: C.bad }[t] || C.sand);

  const view = animate(canvas, (ctx, W, H, t) => {
    const still = reduced();
    morph += (want - morph) * (still ? 1 : 0.12); if (Math.abs(want - morph) < 0.002) morph = want;
    if (!still && !drag && !hover && morph < 0.5) auto += 0.035;
    const m = morph, centre = lon0 + dragLon + (m < 1 ? auto * (1 - m) : 0);
    ctx.clearRect(0, 0, W, H);
    const R = Math.min(W * 0.4, H * 0.44), cx = W * 0.5, cy = H * 0.52;
    const FW = Math.min(W * 0.96, H * 0.92 * (360 / 142)), FH = FW * (142 / 360);
    const yaw = -rad(centre), pitch = rad(lat0) * (1 - m) * 0.9;
    const cyw = Math.cos(yaw), syw = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    const G = (x, y, z) => { const x1 = x * cyw + z * syw, z1 = -x * syw + z * cyw; const y2 = y * cp - z1 * sp, z2 = y * sp + z1 * cp; return [cx + x1 * R, cy - y2 * R, z2]; };
    const F = (lat, lon) => [cx + (wrap(lon - centre) / 180) * (FW / 2), cy - ((lat - 13) / 71) * (FH / 2), lat >= -58 && lat <= 84 ? 1 : 0];
    // a point: globe position, flat position, blended; vis 0..1
    const P = (lat, lon, v, lift = 1) => {
      const g = G(v[0] * lift, v[1] * lift, v[2] * lift), f = F(lat, lon);
      const gv = g[2] > 0 ? Math.min(1, g[2] * 4) : 0;
      return { x: lerp(g[0], f[0], m), y: lerp(g[1], f[1], m), vis: lerp(gv, f[2], m), z: g[2] };
    };
    // body / frame
    if (m < 1) {
      ctx.globalAlpha = 1 - m;
      let g = ctx.createRadialGradient(cx, cy, R * 0.9, cx, cy, R * 1.25);
      g.addColorStop(0, 'rgba(255,68,58,0.16)'); g.addColorStop(1, 'rgba(255,68,58,0)');
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(cx, cy, R * 1.25, 0, 7); ctx.fill();
      g = ctx.createRadialGradient(cx - R * 0.3, cy - R * 0.35, R * 0.1, cx, cy, R);
      g.addColorStop(0, '#1d1513'); g.addColorStop(1, '#070505');
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(cx, cy, R, 0, 7); ctx.fill();
      ctx.globalAlpha = 1;
    }
    if (m > 0) {
      ctx.globalAlpha = m * 0.5; ctx.strokeStyle = 'rgba(244,235,225,0.12)'; ctx.lineWidth = 1;
      for (const lat of [-30, 0, 30, 60]) { const y = F(lat, 0)[1]; ctx.beginPath(); ctx.moveTo(cx - FW / 2, y); ctx.lineTo(cx + FW / 2, y); ctx.stroke(); }
      ctx.globalAlpha = 1;
    }
    // land
    const n = dots.length / 2;
    for (let i = 0; i < n; i++) {
      const lat = dots[i * 2], lon = dots[i * 2 + 1];
      const p = P(lat, lon, [dv[i * 3], dv[i * 3 + 1], dv[i * 3 + 2]]);
      if (p.vis <= 0.02) continue;
      const depth = m < 1 ? lerp(Math.max(0, p.z), 0.75, m) : 0.75;
      const s = 1 + depth * 1.1;
      ctx.fillStyle = `rgba(244,226,214,${(0.1 + depth * 0.5) * p.vis})`;
      ctx.fillRect(p.x - s / 2, p.y - s / 2, s, s);
    }
    if (!model) return;
    proj = [];
    const hp = model.here ? P(model.here.lat, model.here.lon, model.here.v) : null;
    // arcs: declared origin -> here, lifted; dashed when the evidence is simulated
    const S = 48;
    for (const o of model.origins) {
      const op = P(o.lat, o.lon, o.v);
      proj.push({ n: o, x: op.x, y: op.y, vis: op.vis });
      o.p = op;
      if (!hp || !o.arc) continue;
      const col = toneCol(o.tone), dim = hover && hover !== o, so = Math.sin(o.omega) || 1e-6, lift = 0.05 + 0.3 * (o.omega / Math.PI);
      const pts = [];
      for (let i = 0; i <= S; i++) {
        const u = i / S, A = Math.sin((1 - u) * o.omega) / so, B = Math.sin(u * o.omega) / so, k = 1 + lift * Math.sin(Math.PI * u);
        const gv = [(A * o.v[0] + B * model.here.v[0]), (A * o.v[1] + B * model.here.v[1]), (A * o.v[2] + B * model.here.v[2])];
        const g = G(gv[0] * k, gv[1] * k, gv[2] * k);
        const fa = F(o.lat, o.lon), fb = F(model.here.lat, model.here.lon), dist = Math.hypot(fb[0] - fa[0], fb[1] - fa[1]);
        const fx = lerp(fa[0], fb[0], u), fy = lerp(fa[1], fb[1], u) - Math.sin(Math.PI * u) * dist * 0.22;
        const behind = g[2] < 0 && (g[0] - cx) ** 2 + (g[1] - cy) ** 2 < R * R;
        pts.push({ x: lerp(g[0], fx, m), y: lerp(g[1], fy, m), hid: behind && m < 0.5 });
      }
      ctx.setLineDash(o.simulated ? [5, 5] : []);
      for (const [lw, a] of [[5, 0.12], [1.7, 0.95]]) {
        ctx.strokeStyle = col; ctx.globalAlpha = dim ? a * 0.25 : a; ctx.lineWidth = hover === o ? lw * 1.4 : lw; ctx.beginPath();
        let pen = false;
        for (const q of pts) { if (q.hid) { pen = false; continue; } if (pen) ctx.lineTo(q.x, q.y); else { ctx.moveTo(q.x, q.y); pen = true; } }
        ctx.stroke();
      }
      ctx.setLineDash([]); ctx.globalAlpha = 1;
      if (!still && !dim) {        // a pulse travels from the publisher towards here
        const f = (t * 0.2 + o.phase) % 1;
        for (let k = 0; k < 8; k++) {
          const q = pts[Math.max(0, Math.round((f - k * 0.014) * S))];
          if (!q || q.hid) continue;
          ctx.globalAlpha = (1 - k / 8) * 0.9; ctx.fillStyle = k ? col : '#fff';
          ctx.beginPath(); ctx.arc(q.x, q.y, k ? 2 - k * 0.15 : 2.4, 0, 7); ctx.fill();
        }
        ctx.globalAlpha = 1;
      }
    }
    // QNX sites (reference)
    for (const s of model.sites) {
      const p = P(s.lat, s.lon, s.v); s.p = p;
      proj.push({ n: s, x: p.x, y: p.y, vis: p.vis });
      if (p.vis <= 0.05) continue;
      ctx.globalAlpha = p.vis * (hover && hover !== s ? 0.55 : 1);
      ctx.shadowColor = siteCol(s.glyph); ctx.shadowBlur = hover === s ? 14 : 6;
      glyph(ctx, s.glyph, p.x, p.y, hover === s ? 4.2 : 3.2, siteCol(s.glyph));
      ctx.shadowBlur = 0; ctx.globalAlpha = 1;
    }
    // origins on top of sites
    for (const o of model.origins) {
      const p = o.p; if (p.vis <= 0.05) continue;
      const col = toneCol(o.tone);
      ctx.globalAlpha = p.vis; ctx.fillStyle = col; ctx.shadowColor = col; ctx.shadowBlur = 12;
      ctx.beginPath(); ctx.arc(p.x, p.y, hover === o ? 5.5 : 4.5, 0, 7); ctx.fill(); ctx.shadowBlur = 0; ctx.globalAlpha = 1;
    }
    // here
    if (hp) {
      model.here.p = hp; proj.push({ n: model.here, x: hp.x, y: hp.y, vis: hp.vis });
      if (hp.vis > 0.05) {
        const ring = still ? 0.5 : (t * 0.5) % 1;
        ctx.globalAlpha = hp.vis * (1 - ring); ctx.strokeStyle = C.coral; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(hp.x, hp.y, 8 + ring * 16, 0, 7); ctx.stroke();
        ctx.globalAlpha = hp.vis; ctx.fillStyle = '#fff'; ctx.shadowColor = C.coral; ctx.shadowBlur = 18;
        ctx.beginPath(); ctx.arc(hp.x, hp.y, 5.5, 0, 7); ctx.fill(); ctx.shadowBlur = 0;
        ctx.strokeStyle = C.coral; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(hp.x, hp.y, 8, 0, 7); ctx.stroke(); ctx.globalAlpha = 1;
      }
    }
    // labels: highest priority first; a label that would overlap one already
    // placed is hidden (the point stays, and hovering it shows the details)
    const placed = [];
    const order = [...model.all].sort((a, b) => (b === hover) - (a === hover) || b.prio - a.prio);
    for (const L of order) {
      const p = L.p, el = L.el;
      if (!p || !el) continue;
      if (!L.w) { L.w = el.offsetWidth; L.h = el.offsetHeight; }
      // try right, left, above, below the point; take the first that fits and is free
      const cands = [[p.x + 9, p.y - L.h / 2 - 1], [p.x - 9 - L.w, p.y - L.h / 2 - 1], [p.x - L.w / 2, p.y - L.h - 10], [p.x - L.w / 2, p.y + 10]];
      const inside = (r) => r[2] < W - 2 && r[0] > 2 && r[1] > 2 && r[3] < H - 2;
      const free = (r) => !placed.some((q) => r[0] < q[2] + 4 && r[2] + 4 > q[0] && r[1] < q[3] + 2 && r[3] + 2 > q[1]);
      const rects = cands.map(([cx0, cy0]) => [cx0, cy0, cx0 + L.w, cy0 + L.h]);
      const suppressed = L.kind === 'site' && model.here && groupKey(L.lat, L.lon) === groupKey(model.here.lat, model.here.lon);
      let r = L === hover ? rects.find((q) => inside(q) && free(q)) || rects.find(inside) || null
        : p.vis > 0.5 && !suppressed ? rects.find((q) => inside(q) && free(q)) || null : null;
      const show = !!r;
      if (!r) r = rects[0];
      const x = r[0], y = r[1];
      if (show) placed.push(r);
      el.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`;
      // a hidden button stays focusable (focus shows it); a hidden text label is just hidden
      if (el.tagName === 'BUTTON') el.style.opacity = show ? '' : '0'; else el.style.visibility = show ? '' : 'hidden';
    }
  }, 30);

  build(data);
  return {
    ...view,
    setMode(next) { want = next === 'flat' ? 1 : 0; auto = 0; view.kick(); view.redraw(); },
    // new data from the server: rebuild points and labels, keep the view where it is
    update(next) {
      const before = model && model.here ? `${model.here.lat},${model.here.lon}` : '', keep = dragLon + lon0;
      build(next);
      const moved = next.here && `${next.here.lat},${next.here.lon}` !== before;
      dragLon = moved ? 0 : keep - lon0;               // a newly placed installation is turned to the front
      if (moved) { auto = 0; lat0 = Math.max(-40, Math.min(50, next.here.lat)); }
      C = palette(); view.redraw();
    },
    focus(lat, lon) { turnTo(lat, lon); view.redraw(); },
  };
}

/* ------------------------------------------------------------------ field -- */
// A slow contour field rendered as a dot matrix. Decoration only.
export function field(canvas) {
  const C = 10;
  const stars = Array.from({ length: 70 }, (_, i) => [((hash(`x${i}`) % 1000) / 1000), ((hash(`y${i}`) % 1000) / 1000)]);
  return animate(canvas, (ctx, W, H, t) => {
    ctx.fillStyle = '#080505'; ctx.fillRect(0, 0, W, H);
    const T = t * 0.06;
    for (let y = C / 2; y < H; y += C) {
      for (let x = C / 2; x < W; x += C) {
        const u = x * 0.0042, v = y * 0.0042;
        const n = Math.sin(u * 2.3 + T * 1.3) * Math.cos(v * 1.9 - T) + 0.6 * Math.sin((u + v) * 1.7 + T * 0.7) + 0.35 * Math.sin(u * 0.8 - v * 3.1 + T * 0.4);
        const lvl = (n + 1.95) / 3.9, band = (lvl * 6) % 1, edge = 1 - Math.abs(band - 0.5) * 2;
        const e3 = edge ** 6, plateau = lvl > 0.62 ? 0.32 : 0;
        const k = Math.max(e3, plateau * (0.6 + 0.4 * Math.sin(x * 0.7 + y * 0.3)));
        if (k < 0.08) continue;
        const s = 1 + k * (C - 3.2), cell = hash(`${x | 0},${y | 0}`);
        // QNX coral, shading to ember (orange) on one side and rose (pink) on the other
        const sand = e3 > 0.6 && lvl > 0.7 && cell % 7 === 0, mix = x / W;
        const gch = mix < 0.5 ? lerp(122, 68, mix * 2) : lerp(68, 79, mix * 2 - 1), bch = mix < 0.5 ? lerp(61, 58, mix * 2) : lerp(58, 139, mix * 2 - 1);
        ctx.fillStyle = sand ? `rgba(244,235,225,${0.3 + k * 0.5})` : `rgba(255,${gch + k * 30 | 0},${bch + k * 20 | 0},${0.16 + k * 0.6})`;
        if (e3 > 0.5 && cell % 5 === 0) { ctx.strokeStyle = ctx.fillStyle; ctx.lineWidth = 1; ctx.strokeRect(x - s / 2 + 0.5, y - s / 2 + 0.5, s - 1, s - 1); }
        else ctx.fillRect(x - s / 2, y - s / 2, s, s);
      }
    }
    ctx.fillStyle = '#fff1ea';
    for (const [sx, sy] of stars) ctx.fillRect(sx * W, sy * H, 1.5, 1.5);
  }, 30);
}

/* ----------------------------------------------------------------- ticker -- */
// items: [{k: label, v: value, cls}] — live values only.
export function ticker(h, items, label) {
  const group = (hidden) => h('div', { class: 'g', 'aria-hidden': hidden ? 'true' : null },
    ...items.map((i) => h('span', { class: i.cls || '', 'data-k': i.k }, i.k, h('b', {}, String(i.v)))));
  const el = h('div', { class: 'ticker', role: 'group', 'aria-label': label || 'Live status' }, h('div', { class: 'track' }, group(false), group(true)));
  el.style.setProperty('--dur', `${Math.max(24, items.length * 6)}s`);
  return el;
}
// Update a ticker in place with fresh values. Returns false when the set of
// labels changed, so the caller rebuilds it instead.
export function tickerSet(el, items) {
  const keys = [...new Set([...el.querySelectorAll('span[data-k]')].map((s) => s.dataset.k))];
  if (keys.join('\n') !== items.map((i) => i.k).join('\n')) return false;
  for (const i of items) {
    for (const s of el.querySelectorAll('span[data-k]')) {
      if (s.dataset.k !== i.k) continue;
      if (s.className !== (i.cls || '')) s.className = i.cls || '';
      const b = s.querySelector('b'), v = String(i.v);
      if (valueOf(b) !== v) b.textContent = v;
    }
  }
  return true;
}
