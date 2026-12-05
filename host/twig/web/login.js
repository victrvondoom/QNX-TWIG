// The sign-in page. A token is stored only after the server accepted it, and
// the visitor then goes to the console view they came from (never elsewhere).
import { $ } from './dom.js';
import { token, forget, whoIs, signIn, safeNext, initContrast } from './session.js';
import { field } from './viz.js';
import { startMotion } from './motion.js';

initContrast($('#contrast'));
startMotion();
field($('#field'));

const q = new URLSearchParams(location.search);
const next = safeNext(q.get('next'));
const NOTES = { signed_out: 'You are signed out. The token was removed from this browser.', expired: 'The server no longer accepts the token this browser had. Sign in again.' };
$('#login-note').textContent = Object.hasOwn(NOTES, q.get('why') || '') ? NOTES[q.get('why')] : '';
$('#login-note').hidden = !$('#login-note').textContent;
$('#continue').href = next;

const form = $('#login-form'), err = $('#login-err'), go = $('#login-go');
const describe = (res) => (res.offline ? 'The server could not be reached. Check that the console is running and try again.'
  : res.status === 401 ? 'That token is not valid on this server.'
    : res.status === 429 ? 'Too many attempts. Wait a moment, then try again.'
      : `The server refused the sign-in (${res.status}${res.error ? `: ${res.error}` : ''}).`);

// Already signed in on this browser, and the server still agrees: offer to continue.
(async () => {
  if (!token()) return $('#token').focus();
  const res = await whoIs(token());
  if (res.me) {
    $('#signed-as').textContent = `This browser is signed in as ${res.me.name} (${res.me.roles.join(', ')}).`;
    $('#signed-in').hidden = false; form.hidden = true; $('#continue').focus();
  } else {
    if (res.status === 401) forget();
    $('#token').focus();
  }
})();
$('#switch').addEventListener('click', () => { forget(); $('#signed-in').hidden = true; form.hidden = false; $('#token').focus(); });

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  const tok = $('#token').value.trim();
  if (!tok) { err.textContent = 'Enter your sign-in token.'; $('#token').setAttribute('aria-invalid', 'true'); $('#token').focus(); return; }
  go.disabled = true; go.textContent = 'Checking…'; err.textContent = '';
  const res = await signIn(tok);
  if (res.me) { go.textContent = `Signed in as ${res.me.name}`; location.replace(next); return; }
  go.disabled = false; go.textContent = 'Sign in';
  err.textContent = describe(res); $('#token').setAttribute('aria-invalid', 'true'); $('#token').select();
});
$('#token').addEventListener('input', () => { $('#token').removeAttribute('aria-invalid'); err.textContent = ''; });
