// The session as the pages see it. The server is the gate: every /api/ route
// but health and procedures checks the bearer token. These helpers only decide
// which page a visitor is sent to, so the console never renders for someone
// without a token, and a token is stored only after the server accepted it.
const KEY = 'twig.token';
export const token = () => localStorage.getItem(KEY);
export const forget = () => localStorage.removeItem(KEY);

// Ask the server who a token belongs to. {me} on success, {status} when the
// server refused it, {offline} when it could not be reached.
export async function whoIs(tok) {
  if (!tok) return { status: 401 };
  try {
    const r = await fetch('/api/me', { headers: { Authorization: `Bearer ${tok}` } });
    if (!r.ok) return { status: r.status, error: (await r.json().catch(() => ({}))).error };
    return { me: await r.json() };
  } catch { return { offline: true }; }
}
export async function signIn(tok) {
  const res = await whoIs(tok);
  if (res.me) localStorage.setItem(KEY, tok);
  return res;
}

// Where to go after signing in: only the console or the Flight Deck, optionally one of its own
// views (#/cast, #/run/ID). Anything else (another site, a script URL, a
// path elsewhere on this server) falls back to the console.
export function safeNext(raw) {
  return typeof raw === 'string' && /^\/(console|flightdeck)(#\/[\w/-]{0,120})?$/.test(raw) ? raw : '/console';
}
export const toLogin = (next, why) => {
  const q = new URLSearchParams({ next: safeNext(next) }); if (why) q.set('why', why);
  location.replace(`/login?${q}`);
};

// High contrast: follows the system's "more contrast" setting until the person
// chooses, then remembers the choice. The same on every page.
export const contrast = () => (document.documentElement.dataset.contrast === 'more' ? 'more' : 'standard');
export function applyContrast(v, btn) {
  if (v === 'more') document.documentElement.dataset.contrast = 'more'; else delete document.documentElement.dataset.contrast;
  if (btn) btn.setAttribute('aria-pressed', String(v === 'more'));
  dispatchEvent(new CustomEvent('twig:contrast', { detail: v }));      // canvases re-read their colours
}
export function setContrast(v, btn) { localStorage.setItem('twig.contrast', v); applyContrast(v, btn); }
export function initContrast(btn) {
  applyContrast(localStorage.getItem('twig.contrast') || (matchMedia('(prefers-contrast: more)').matches ? 'more' : 'standard'), btn);
  if (btn) btn.addEventListener('click', () => setContrast(contrast() === 'more' ? 'standard' : 'more', btn));
}
