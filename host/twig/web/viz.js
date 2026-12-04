// Canvas renderers for the console. No dependencies, no network, no innerHTML.
//
//   globe()  the Exchange network: one arc per real stored capsule relation.
//            It is NOT a map: there are no continents, and each node's place
//            on the sphere is derived from a hash of its name, never from a
//            location. The caller says so in a caption.
//   field()  a decorative dot-matrix backdrop (sign-in page). It carries no data.
//   ticker() a marquee of live values supplied by the caller.
//
// Every animation runs only while its canvas is on screen and the tab is
// visible, stops for good once the canvas leaves the DOM, and draws a single
// still frame under prefers-reduced-motion.
const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

function animate(canvas, draw, fps = 60) {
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
  const kick = () => { if (!raf && should()) raf = requestAnimationFrame(tick); };
  const size = () => {
    const r = canvas.getBoundingClientRect(), dpr = Math.min(2, window.devicePixelRatio || 1);
    w = r.width; h = r.height;
    canvas.width = Math.max(1, Math.round(w * dpr)); canvas.height = Math.max(1, Math.round(h * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0); render(performance.now());
  };
  const ro = new ResizeObserver(size); ro.observe(canvas);
  const io = new IntersectionObserver(([e]) => { onScreen = e.isIntersecting; kick(); }); io.observe(canvas);
  const vis = () => kick(); document.addEventListener('visibilitychange', vis);
  function stop() { dead = true; if (raf) cancelAnimationFrame(raf); ro.disconnect(); io.disconnect(); document.removeEventListener('visibilitychange', vis); }
  size(); kick();
  return { redraw: () => render(performance.now()), kick, stop };
}

// FNV-1a: a stable 32-bit hash, so a name always lands on the same spot.
const hash = (s) => { let x = 0x811c9dc5; for (const c of s) { x ^= c.codePointAt(0); x = Math.imul(x, 0x01000193) >>> 0; } return x; };
const rad = (d) => (d * Math.PI) / 180;
const vec = (lat, lon) => [Math.cos(rad(lat)) * Math.sin(rad(lon)), Math.sin(rad(lat)), Math.cos(rad(lat)) * Math.cos(rad(lon))];
const COLORS = { imported: '#ff6b1f', validated: '#8be3a6', disagrees: '#ff5d5d', gist: '#b69cff', home: '#ff6b1f' };

/* ------------------------------------------------------------------ globe -- */
// model = { home: {label, sub}, nodes: [{id, label, sub, state, simulated, dir: 'in'|'out', onclick}] }
// labels: an absolutely positioned element over the canvas, for focusable label buttons.
export function globe(canvas, labels, model, { h, readout } = {}) {
  const HOME = vec(16, -8);
  const nodes = model.nodes.map((n, i) => {
    const k = hash(`${n.kind}:${n.label}`);
    const side = k & 1 ? 1 : -1;
    const lon = side * (34 + ((k >>> 1) % 997) / 997 * 62) - 8;
    const lat = -48 + ((k >>> 11) % 991) / 991 * 100;
    const v = vec(lat, lon);
    const omega = Math.acos(Math.max(-1, Math.min(1, HOME[0] * v[0] + HOME[1] * v[1] + HOME[2] * v[2])));
    return { ...n, v, omega, phase: (k % 1000) / 1000 + i * 0.13, lon };
  });
  // Fibonacci sphere: evenly spread dots, no geography
  const N = 1700, dots = new Float32Array(N * 3), GA = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < N; i++) {
    const y = 1 - (2 * (i + 0.5)) / N, r = Math.sqrt(1 - y * y), th = i * GA;
    dots[i * 3] = Math.cos(th) * r; dots[i * 3 + 1] = y; dots[i * 3 + 2] = Math.sin(th) * r;
  }
  // arc samples: great circle from home to node, lifted in proportion to distance
  const S = 56;
  const arc = (b, omega) => {
    const pts = [], so = Math.sin(omega) || 1e-6, lift = 0.06 + 0.34 * (omega / Math.PI);
    for (let i = 0; i <= S; i++) {
      const t = i / S, A = Math.sin((1 - t) * omega) / so, B = Math.sin(t * omega) / so, m = 1 + lift * Math.sin(Math.PI * t);
      pts.push([(A * HOME[0] + B * b[0]) * m, (A * HOME[1] + B * b[1]) * m, (A * HOME[2] + B * b[2]) * m]);
    }
    return pts;
  };
  nodes.forEach((n) => { n.pts = arc(n.v, n.omega); });

  // label buttons: real, focusable, clickable
  const mk = (n, home) => {
    // the home label is a plain marker; remote labels are buttons
    const b = h(home ? 'span' : 'button', { class: `gl ${home ? 'home' : n.state}`, type: home ? null : 'button', onclick: n.onclick || null, 'aria-label': home ? null : n.aria || n.label },
      n.label, n.small ? h('small', {}, n.small) : null);
    if (!home) {
      const on = () => { hover = n; if (readout) readout.textContent = n.sub; readout && readout.removeAttribute('hidden'); view.redraw(); };
      const off = () => { if (hover === n) hover = null; if (readout) readout.setAttribute('hidden', ''); view.redraw(); };
      b.addEventListener('mouseenter', on); b.addEventListener('focus', on); b.addEventListener('mouseleave', off); b.addEventListener('blur', off);
    }
    labels.append(b); return b;
  };
  const homeLabel = mk({ label: model.home.label, small: model.home.small, onclick: model.home.onclick, aria: model.home.aria }, true);
  nodes.forEach((n) => { n.el = mk(n, false); });

  let hover = null, dragYaw = 0, dragPitch = 0, focusYaw = 0, drag = null;
  canvas.addEventListener('pointerdown', (e) => { drag = { x: e.clientX, y: e.clientY, yaw: dragYaw, pitch: dragPitch }; canvas.setPointerCapture(e.pointerId); canvas.style.cursor = 'grabbing'; });
  canvas.addEventListener('pointermove', (e) => {
    if (!drag) return;
    dragYaw = drag.yaw + (e.clientX - drag.x) * 0.006;
    dragPitch = Math.max(-0.5, Math.min(0.5, drag.pitch + (e.clientY - drag.y) * 0.004)); view.redraw();
  });
  const up = () => { drag = null; canvas.style.cursor = 'grab'; };
  canvas.addEventListener('pointerup', up); canvas.addEventListener('pointercancel', up);
  canvas.style.cursor = 'grab'; canvas.style.touchAction = 'none';

  const view = animate(canvas, (ctx, W, H, t) => {
    ctx.clearRect(0, 0, W, H);
    const R = Math.min(W * 0.36, H * 0.4), cx = W * 0.5, cy = H * 0.5;
    // hovering a label turns the globe a little towards that node
    const want = hover ? -rad(hover.lon + 8) * 0.45 : 0;
    focusYaw += (want - focusYaw) * (reduced() ? 1 : 0.06);
    const yaw = (reduced() ? 0 : Math.sin(t * 0.11) * 0.32) + dragYaw + focusYaw, pitch = 0.22 + dragPitch;
    const cyw = Math.cos(yaw), syw = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
    const P = (x, y, z) => { const x1 = x * cyw + z * syw, z1 = -x * syw + z * cyw; const y2 = y * cp - z1 * sp, z2 = y * sp + z1 * cp; return [cx + x1 * R, cy - y2 * R, z2]; };
    const hidden = (p) => p[2] < 0 && (p[0] - cx) ** 2 + (p[1] - cy) ** 2 < R * R;

    // halo and body
    let g = ctx.createRadialGradient(cx, cy, R * 0.92, cx, cy, R * 1.22);
    g.addColorStop(0, 'rgba(111,160,255,0.16)'); g.addColorStop(1, 'rgba(111,160,255,0)');
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(cx, cy, R * 1.22, 0, 7); ctx.fill();
    g = ctx.createRadialGradient(cx - R * 0.3, cy - R * 0.35, R * 0.1, cx, cy, R);
    g.addColorStop(0, '#151918'); g.addColorStop(1, '#030404');
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(cx, cy, R, 0, 7); ctx.fill();
    // dots (front hemisphere only; the body is opaque)
    for (let i = 0; i < N; i++) {
      const p = P(dots[i * 3], dots[i * 3 + 1], dots[i * 3 + 2]);
      if (p[2] <= 0.02) continue;
      const s = 0.7 + p[2] * 1.1;
      ctx.fillStyle = `rgba(206,218,212,${0.12 + p[2] * 0.6})`;
      ctx.fillRect(p[0] - s / 2, p[1] - s / 2, s, s);
    }
    // arcs
    const hp = P(...HOME);
    for (const n of nodes) {
      const col = COLORS[n.state] || COLORS.imported, dim = hover && hover !== n;
      const pts = n.pts.map((q) => P(...q));
      ctx.setLineDash(n.simulated ? [5, 5] : []);
      for (const [lw, a] of [[5, 0.10], [1.7, 0.95]]) {
        ctx.strokeStyle = col; ctx.globalAlpha = dim ? a * 0.25 : a; ctx.lineWidth = hover === n ? lw * 1.4 : lw; ctx.beginPath();
        let pen = false;
        for (const p of pts) { if (hidden(p)) { pen = false; continue; } if (pen) ctx.lineTo(p[0], p[1]); else { ctx.moveTo(p[0], p[1]); pen = true; } }
        ctx.stroke();
      }
      ctx.setLineDash([]); ctx.globalAlpha = 1;
      // a pulse travels in the direction the capsule went
      if (!reduced() && !dim) {
        const u = (t * 0.22 + n.phase) % 1, f = n.dir === 'out' ? u : 1 - u;
        for (let k = 0; k < 9; k++) {
          const fi = Math.max(0, Math.min(1, n.dir === 'out' ? f - k * 0.012 : f + k * 0.012)), p = pts[Math.round(fi * S)];
          if (hidden(p)) continue;
          ctx.globalAlpha = (1 - k / 9) * 0.9; ctx.fillStyle = k ? col : '#fff';
          ctx.beginPath(); ctx.arc(p[0], p[1], k ? 2.1 - k * 0.18 : 2.4, 0, 7); ctx.fill();
        }
        ctx.globalAlpha = 1;
      }
      const e = pts[S];
      if (!hidden(e)) { ctx.fillStyle = col; ctx.shadowColor = col; ctx.shadowBlur = 12; ctx.beginPath(); ctx.arc(e[0], e[1], 4.5, 0, 7); ctx.fill(); ctx.shadowBlur = 0; }
      n.el.style.left = `${e[0]}px`; n.el.style.top = `${e[1]}px`; n.el.classList.toggle('back', hidden(e));
    }
    // home: a larger node with a slow ring
    const ring = reduced() ? 0.5 : (t * 0.5) % 1;
    ctx.strokeStyle = COLORS.home; ctx.globalAlpha = 1 - ring; ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.arc(hp[0], hp[1], 9 + ring * 16, 0, 7); ctx.stroke(); ctx.globalAlpha = 1;
    ctx.fillStyle = COLORS.home; ctx.shadowColor = COLORS.home; ctx.shadowBlur = 18;
    ctx.beginPath(); ctx.arc(hp[0], hp[1], 9, 0, 7); ctx.fill(); ctx.shadowBlur = 0;
    homeLabel.style.left = `${hp[0]}px`; homeLabel.style.top = `${hp[1] - 4}px`;
  });
  return view;
}

/* ------------------------------------------------------------------ field -- */
// A slow contour field rendered as a dot matrix. Decoration only.
export function field(canvas) {
  const C = 10;
  const stars = Array.from({ length: 70 }, (_, i) => [((hash(`x${i}`) % 1000) / 1000), ((hash(`y${i}`) % 1000) / 1000)]);
  return animate(canvas, (ctx, W, H, t) => {
    ctx.fillStyle = '#040605'; ctx.fillRect(0, 0, W, H);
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
        const violet = e3 > 0.6 && lvl > 0.7 && cell % 7 === 0;
        ctx.fillStyle = violet ? `rgba(182,156,255,${0.35 + k * 0.5})` : `rgba(${110 + k * 60 | 0},${200 + k * 40 | 0},${130 + k * 30 | 0},${0.18 + k * 0.62})`;
        if (e3 > 0.5 && cell % 5 === 0) { ctx.strokeStyle = ctx.fillStyle; ctx.lineWidth = 1; ctx.strokeRect(x - s / 2 + 0.5, y - s / 2 + 0.5, s - 1, s - 1); }
        else ctx.fillRect(x - s / 2, y - s / 2, s, s);
      }
    }
    ctx.fillStyle = '#e8ffef';
    for (const [sx, sy] of stars) ctx.fillRect(sx * W, sy * H, 1.5, 1.5);
  }, 30);
}

/* ----------------------------------------------------------------- ticker -- */
// items: [{k: label, v: value, cls}] — live values only.
export function ticker(h, items, label) {
  const group = (hidden) => h('div', { class: 'g', 'aria-hidden': hidden ? 'true' : null },
    ...items.map((i) => h('span', { class: i.cls || '' }, i.k, h('b', {}, String(i.v)))));
  const el = h('div', { class: 'ticker', role: 'group', 'aria-label': label || 'Live status' }, h('div', { class: 'track' }, group(false), group(true)));
  el.style.setProperty('--dur', `${Math.max(24, items.length * 6)}s`);
  return el;
}
