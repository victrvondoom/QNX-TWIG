// Command palette: Ctrl+K / Cmd+K (or "/" outside a text field) jumps to any
// view, run, capsule or example question, and switches the contrast. It only
// navigates and asks: nothing here approves, starts on a target, or changes a
// flag. Runs and capsules are read from the API each time it opens.
let X; // { $, h, api, state, openRun, openCast, openCapsule, submit, setContrast, contrast }

export function mountPalette(helpers) {
  X = helpers;
  addEventListener('keydown', (e) => {
    const typing = e.target instanceof HTMLElement && (e.target.matches('input, textarea, select') || e.target.isContentEditable);
    if ((e.key === 'k' || e.key === 'K') && (e.ctrlKey || e.metaKey) && !e.altKey) { e.preventDefault(); toggle(); return; }
    if (e.key === '/' && !typing && !e.ctrlKey && !e.metaKey && !e.altKey && !document.querySelector('.palette')) { if (X.state.me) { e.preventDefault(); open(); } }
  });
  const btn = X.$('#palette-btn');
  if (btn) btn.addEventListener('click', () => toggle());
}

let el = null, back = null, benched = [];
const toggle = () => (el ? close() : open());

function close() {
  if (!el) return;
  el.remove(); el = null;
  benched.forEach((n) => { n.inert = false; }); benched = [];
  if (back && back.isConnected) back.focus({ preventScroll: true });
  back = null;
}

// subsequence match, scored: earlier, tighter and word-start hits rank higher
function score(q, text) {
  if (!q) return 1;
  const t = text.toLowerCase();
  let i = 0, s = 0, last = -1;
  for (const ch of q) {
    const j = t.indexOf(ch, i);
    if (j < 0) return 0;
    s += j === last + 1 ? 3 : 1;
    if (j === 0 || /[\s·/:=-]/.test(t[j - 1])) s += 2;
    last = j; i = j + 1;
  }
  return s - t.length * 0.01;
}

async function open() {
  if (el || !X.state.me) return;
  const { h } = X;
  back = document.activeElement;
  const can = (p) => X.state.me.perms.includes(p);
  const go = (id) => () => { const b = X.$(`#${id}`); if (b && !b.hidden) b.click(); };
  const items = [
    ...[['show-home', 'Home'], ['show-exchange', 'Exchange'], ['show-cast', 'Cast — who did what'], ['show-approvals', 'Approvals'],
      ['show-graph', 'Knowledge graph'], ['show-metrics', 'Metrics']].filter(([id]) => { const b = X.$(`#${id}`); return b && !b.hidden; })
      .map(([id, label]) => ({ group: 'Go to', label, run: go(id) })),
    { group: 'Display', label: X.contrast() === 'more' ? 'Contrast: back to standard' : 'Contrast: high', run: () => X.setContrast(X.contrast() === 'more' ? 'standard' : 'more') },
    ...(can('intent') ? ['is kalman better than ema?', 'why was filter rolled back on car-17?', 'roll out filter=kalman']
      .map((q) => ({ group: 'Ask', label: q, hint: 'starts a run; anything on a target still needs an approver', run: () => { X.$('#q').value = q; X.submit(q, 'text'); } })) : []),
  ];
  const input = h('input', { type: 'text', role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'pal-list', 'aria-autocomplete': 'list',
    'aria-label': 'Search views, runs and capsules', placeholder: 'Jump to a view, run or capsule…', autocomplete: 'off', spellcheck: 'false' });
  const list = h('ul', { id: 'pal-list', role: 'listbox', 'aria-label': 'Results' });
  const status = h('p', { class: 'pal-status', 'aria-live': 'polite' });
  el = h('div', { class: 'palette', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Command palette', onclick: (e) => { if (e.target === el) close(); } },
    h('div', { class: 'pal-box' }, h('div', { class: 'pal-in' }, h('span', { class: 'mono', 'aria-hidden': 'true' }, '›'), input, h('kbd', {}, 'esc')), list, status));
  document.body.append(el);
  benched = [...document.body.children].filter((n) => n !== el && !n.inert);
  benched.forEach((n) => { n.inert = true; });
  el.addEventListener('mousedown', (e) => { if (e.target !== input) { e.preventDefault(); input.focus(); } });
  input.focus();

  let shown = [], active = 0;
  const choose = (it) => { close(); it.run(); };
  const paint = () => {
    const keep = shown[active];
    const q = input.value.trim().toLowerCase();
    shown = items.map((it) => ({ it, s: score(q, `${it.group} ${it.label}`) })).filter((x) => x.s > 0)
      .sort((a, b) => b.s - a.s).slice(0, 40).map((x) => x.it);
    if (!q) shown = items.slice(0, 40);
    active = keep && shown.includes(keep) ? shown.indexOf(keep) : Math.min(active, Math.max(0, shown.length - 1));
    let g = '';
    list.replaceChildren(...shown.flatMap((it, i) => {
      const head = it.group !== g ? [h('li', { class: 'pal-group', role: 'presentation' }, (g = it.group))] : [];
      return [...head, h('li', { id: `pal-${i}`, role: 'option', 'aria-selected': String(i === active), class: i === active ? 'on' : '',
        onmousemove: () => { if (active !== i) { active = i; mark(); } }, onclick: () => choose(it) },
      h('span', {}, it.label), it.hint ? h('small', {}, it.hint) : null)];
    }));
    mark();
    status.textContent = shown.length ? `${shown.length} result${shown.length === 1 ? '' : 's'}` : 'No match';
  };
  const mark = () => {
    list.querySelectorAll('[role=option]').forEach((o) => { const on = o.id === `pal-${active}`; o.setAttribute('aria-selected', String(on)); o.classList.toggle('on', on); });
    const cur = list.querySelector(`#pal-${active}`);
    if (cur) { input.setAttribute('aria-activedescendant', cur.id); cur.scrollIntoView({ block: 'nearest' }); } else input.removeAttribute('aria-activedescendant');
  };
  input.addEventListener('input', () => { active = 0; shown = []; paint(); });
  el.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); close(); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); active = Math.min(shown.length - 1, active + 1); mark(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); active = Math.max(0, active - 1); mark(); }
    else if (e.key === 'Enter') { e.preventDefault(); if (shown[active]) choose(shown[active]); }
    else if (e.key === 'Tab') { e.preventDefault(); input.focus(); }      // focus stays in the dialog
  });
  paint();

  // runs and capsules, read now so the list is current
  const [runs, xs] = await Promise.all([X.api('/api/runs').catch(() => []), X.api('/api/exchange/summary').catch(() => null)]);
  if (!el) return;
  for (const r of runs.slice(0, 25)) {
    items.push({ group: 'Runs', label: `${r.intent} · ${r.kind} · ${r.state}`, run: () => X.openRun(r.id) });
    items.push({ group: 'Replay in Cast', label: r.intent, hint: r.state, run: () => X.openCast({ replay: r.id }) });
  }
  if (xs) for (const c of [...xs.mine, ...xs.received].slice(0, 25)) items.push({ group: 'Capsules', label: `${c.title || c.app || c.id} · ${c.origin === 'imported' ? `from ${c.publisher}` : 'mine'}`, run: () => X.openCapsule(c.id) });
  paint();
}
