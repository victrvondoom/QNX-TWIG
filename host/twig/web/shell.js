// Shared page chrome: the navigation and health pill are built from the server (/api/modules, /api/health),
// so a page never lists a module the build does not have.
export async function mountNav(nav, current, home = true) {
  const mods = await fetch('/api/modules').then((r) => (r.ok ? r.json() : { modules: [] })).catch(() => ({ modules: [] }));
  const mk = (href, text, on) => { const a = document.createElement('a'); a.href = href; a.textContent = text; if (on) a.setAttribute('aria-current', 'page'); return a; };
  if (home) nav.append(mk('/console', 'Console', current === 'console'));
  for (const m of mods.modules) if (m.nav) nav.append(mk(m.href, m.title, current === m.id));
  return mods;
}
export async function mountHealth(el) {
  const hz = await fetch('/api/health').then((r) => (r.ok ? r.json() : null)).catch(() => null);
  el.textContent = hz ? `server ok · ${hz.targets} target${hz.targets === 1 ? '' : 's'}` : 'server unreachable';
  el.className = 'pill ' + (hz ? 'ok' : 'warn');
}
