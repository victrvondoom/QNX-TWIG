// Browser check of the TWIG Exchange console (run by scripts/ui-exchange-check.sh).
// Uses a scripted SpeechRecognition stand-in: first it reports a denied
// microphone permission, then it "hears" one phrase. No real audio is used.
const { chromium } = require('playwright');
const assert = (c, m) => { if (!c) { console.error('ASSERT FAILED:', m); process.exitCode = 1; } };
const fs = require('fs');
const SP = process.argv[2]; const [ana, vic] = fs.readFileSync(SP + '/tokens.txt', 'utf8').trim().split('\n');
const B = process.argv[3] || 'http://127.0.0.1:8799/';
const U = (p) => new URL(p, B).href;
(async () => {
  const br = await chromium.launch();
  const ctx = await br.newContext({ viewport: { width: 1400, height: 1000 }, acceptDownloads: true });
  // A fake recogniser that behaves like a browser whose microphone permission was denied, then one that hears speech.
  await ctx.addInitScript(() => {
    window.__mode = 'deny';
    window.SpeechRecognition = class { start() { setTimeout(() => {
      if (window.__mode === 'deny') { this.onerror && this.onerror({ error: 'not-allowed' }); this.onend && this.onend(); return; }
      const res = [{ 0: { transcript: window.__say }, isFinal: true, length: 1 }];
      this.onresult && this.onresult({ resultIndex: 0, results: res }); }, 50); } stop() { this.onend && this.onend(); } };
  });
  const page = await ctx.newPage();
  const errors = []; page.on('console', (m) => m.type() === 'error' && errors.push(m.text())); page.on('pageerror', (e) => errors.push(String(e)));
  const shot = async (n) => { const t = await page.innerText('main'); for (const w of ['null', 'undefined', 'NaN', '[object']) if (t.includes(w)) assert(false, `stray '${w}' on ${n}: ` + t.slice(t.indexOf(w) - 60, t.indexOf(w) + 20)); await page.screenshot({ path: `${SP}/${n}.png`, fullPage: true }); };
  // the landing page: public, no console on it, and the loop is the engine's real procedure
  await page.goto(U('/')); await page.waitForSelector('.lanes .cell');
  assert(!(await page.$('#topnav')) && !(await page.$('#login-form')), 'landing carries neither the console nor the sign-in form');
  assert((await page.getAttribute('#cta-main', 'href')) === '/login', 'landing sends a visitor to sign in');
  const procs = await page.evaluate(() => fetch('/api/procedures').then((r) => r.json()));
  const exp = procs.find((x) => x.kind === 'experiment');
  const cols = exp.steps.length + exp.steps.filter((x) => x.approval).length;
  assert((await page.$$('.lanes .cell')).length === cols, `one cell per step plus one per approval (${cols})`);
  assert((await page.$$('.lanes .cell.person')).length === 1 && (await page.textContent('.lanes .cell.person')).includes('start'), 'the only person gate in an experiment is before start');
  await page.click('.loop-tabs button:has-text("Roll out")'); await page.waitForTimeout(200);
  assert((await page.textContent('.lanes')).includes('gate'), 'rollout shows the evidence gate');
  console.log('landing ok:', procs.map((x) => `${x.kind} ${x.steps.length}`).join(', '));
  // the console is gated: no token sends the visitor to sign in, and back to the same view after
  await page.goto(U('/console#/cast')); await page.waitForURL(/\/login\?next=/);
  assert(new URL(page.url()).searchParams.get('next') === '/console#/cast', 'sign-in remembers the view: ' + page.url());
  await page.fill('#token', 'not-a-token'); await page.click('#login-go'); await page.waitForSelector('#login-err:has-text("not valid")');
  assert((await page.evaluate(() => localStorage.getItem('twig.token'))) === null, 'a refused token is not stored');
  await page.fill('#token', ana); await page.click('#login-go'); await page.waitForURL(/\/console#\/cast$/); await page.waitForSelector('.cn');
  assert((await page.getAttribute('#show-cast', 'aria-current')) === 'page', 'came back to the cast');
  // "next" can only ever be the console: another site falls back to it
  await page.goto(U('/login?next=https://evil.example/x')); await page.waitForSelector('#signed-in:not([hidden])');
  assert((await page.getAttribute('#continue', 'href')) === '/console', 'no open redirect');
  console.log('gate ok');
  await page.goto(U('/console')); await page.waitForSelector('.doors .door');
  assert(new URL(page.url()).hash === '#/home', 'home has its own address');
  // an unknown view falls back to home without trapping Back; views add history entries
  await page.goto(U('/console#/no-such-view')); await page.waitForSelector('.doors .door');
  assert(new URL(page.url()).hash === '#/home', 'unknown view replaced by home: ' + page.url());
  await page.click('#show-cast'); await page.waitForSelector('.cn'); assert(new URL(page.url()).hash === '#/cast', 'cast address');
  await page.goBack(); await page.waitForSelector('.doors .door'); assert(new URL(page.url()).hash === '#/home', 'Back returns to home');
  await page.goBack(); await page.waitForTimeout(400);
  assert(!/no-such-view/.test(page.url()), 'Back leaves instead of returning to the bad address: ' + page.url());
  await page.goto(U('/console')); await page.waitForSelector('.doors .door');
  assert((await page.getAttribute('#show-home', 'aria-current')) === 'page', 'home marked current');
  console.log('home doors:', (await page.$$eval('.door', (d) => d.map((x) => x.innerText.replace(/\n/g, ' ')))).join(' | '));
  await shot('0-home');
  await page.click('#show-exchange');
  await page.waitForSelector('text=TWIG Exchange'); await page.waitForSelector('button.gl'); await page.waitForTimeout(600);
  assert((await page.getAttribute('#show-exchange', 'aria-current')) === 'page', 'exchange marked current');
  // the map: real land, the sourced QNX sites, one origin per DECLARED location, none invented
  const lit = await page.$eval('.hero .stage canvas', (c) => { const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i]) n++; return n; });
  assert(lit > 10000, 'map canvas has drawn pixels: ' + lit);
  const geo = await page.evaluate(() => fetch('/api/geo', { headers: { Authorization: 'Bearer ' + localStorage.getItem('twig.token') } }).then((r) => r.json()));
  assert(geo.sites.length >= 10 && geo.sites.every((x) => x.source.startsWith('https://')), 'sourced QNX sites: ' + geo.sites.length);
  const origins = (await page.$$eval('button.gl', (b) => b.map((x) => x.textContent))).sort();
  assert(origins.join() === 'Berlin,Chennai', 'one origin label per declared location: ' + origins.join(','));
  assert((await page.$$eval('.tray button', (b) => b.map((x) => x.textContent))).some((t) => t.startsWith('anon-bench')), 'capsule without a location is listed, not placed');
  assert((await page.textContent('.net-empty')).includes('Set where this installation is'), 'no arcs until this installation is placed');
  assert((await page.$$('.here-label')).length === 0, 'no here marker before an approver sets it');
  assert((await page.$$eval('.site-list li', (l) => l.length)) === geo.sites.length, 'every site listed with its source');
  // an approver places this installation at a QNX site; the map updates in place
  await page.selectOption('select[aria-label="Place this installation at"]', 'ottawa-hq');
  await page.click('section[aria-label="On the map"] button:text-is("Set")');
  await page.waitForSelector('.here-label'); await page.waitForTimeout(500);
  assert((await page.textContent('.here-label')).includes('Ottawa'), 'here marker at the chosen site');
  assert(await page.isHidden('.net-empty'), 'arcs drawn once here is set');
  const lit2 = await page.$eval('.hero .stage canvas', (c) => { const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 0; i < d.length; i += 4) if (d[i + 3] && d[i] > 200 && d[i + 1] < 140) n++; return n; });
  console.log('coral-ish pixels after placing here:', lit2);
  await page.click('.map-tools button:text-is("Flat")'); await page.waitForTimeout(900); await shot('1b-map-flat');
  assert((await page.getAttribute('.map-tools button:text-is("Flat")', 'aria-pressed')) === 'true', 'flat view pressed');
  await page.click('.map-tools button:text-is("Globe")'); await page.waitForTimeout(700);
  assert((await page.getAttribute('#x-mic', 'data-state')) === 'idle', 'device idle at start');
  await shot('1-dashboard');
  const tiles = await page.$$eval('.tile', (t) => t.map((x) => x.innerText.replace('\n', ' ')));
  console.log('tiles', tiles);
  // motion: the headline rises word by word but its text is unchanged; counted tiles end on the API's figures
  assert((await page.textContent('.hero h1')) === 'Evidence travels.Authority stays local.', 'hero text unchanged by word motion');
  assert((await page.$$('.hero h1 .w')).length === 5, 'hero heading animates word by word');
  const counts = await page.evaluate(() => fetch('/api/exchange/summary', { headers: { Authorization: 'Bearer ' + localStorage.getItem('twig.token') } }).then((r) => r.json()).then((s) => s.counts));
  assert((await page.textContent('.tile[data-k="Received"] .v')) === String(counts.received), 'received tile ends on the real count');
  assert((await page.textContent('.tile[data-k="Need reproduction"] .v')) === String(counts.needs_reproduction), 'reproduction tile ends on the real count');
  // microphone denied -> clear message, typing still works
  await page.click('#x-mic'); await page.waitForTimeout(200);
  assert((await page.textContent('#flash')).includes('permission was denied'), 'mic denial message');
  // typed assistant: share -> preview + confirm
  await page.fill('#x-say', 'share my last experiment'); await page.press('#x-say', 'Enter');
  await page.waitForSelector('#x-reply button:has-text("Confirm")');
  // the device waits for a yes, and the stepper says Confirm is the current step
  assert((await page.getAttribute('#x-mic', 'data-state')) === 'confirm', 'device in confirm state');
  assert((await page.$$eval('#x-steps li', (l) => l.findIndex((x) => x.getAttribute('aria-current') === 'step'))) === 2, 'stepper at Confirm');
  console.log('share reply:', (await page.textContent('#x-reply .reply')).slice(0, 160));
  const before = await page.evaluate(() => fetch('/api/exchange/summary', { headers: { Authorization: 'Bearer ' + localStorage.getItem('twig.token') } }).then((r) => r.json()).then((s) => s.counts.mine));
  await shot('2-assistant-pending');
  // voice: say "yes" in Hindi through the single recogniser
  await page.selectOption('#lang', 'hi-IN');
  await page.evaluate(() => { window.__mode = 'speak'; window.__say = 'हाँ'; });
  await page.click('#x-mic'); await page.waitForSelector('#x-reply button.link'); await page.waitForTimeout(200);
  const after = await page.evaluate(() => fetch('/api/exchange/summary', { headers: { Authorization: 'Bearer ' + localStorage.getItem('twig.token') } }).then((r) => r.json()).then((s) => s.counts.mine));
  assert(after === before + 1, 'confirm created exactly one capsule');
  assert((await page.$$eval('#x-steps li.done', (l) => l.length)) === 3, 'stepper: ask, preview, confirm done'); console.log('mine before/after confirm:', before, after, '| transcript:', await page.textContent('#x-transcript'), '| reply:', (await page.textContent('#x-reply .reply')).slice(0, 120));
  await page.selectOption('#lang', 'en-IN');
  await page.click('#x-reply button.link'); await page.waitForSelector('text=Separate questions'); await shot('3-my-capsule');
  const [dl] = await Promise.all([page.waitForEvent('download'), page.click('text=Download capsule file')]);
  const p = await dl.path(); const cap = JSON.parse(fs.readFileSync(p, 'utf8'));
  console.log('download', dl.suggestedFilename(), cap.capsule_id, cap.execution_status.source);
  await page.click('text=Publish a link…'); await page.waitForSelector('text=Publish a link (GitHub Gist)');
  assert(await page.isDisabled('form button[type=submit]:has-text("Publish")'), 'publish disabled without token'); console.log('publish disabled:', await page.isDisabled('form button[type=submit]:has-text("Publish")'), '|', (await page.textContent('.warn')).slice(0, 80));
  await shot('4-publish-not-configured');
  // import: a tampered capsule is refused, nothing stored
  await page.click('button:text-is("Back")'); await page.waitForSelector('text=Import a capsule');
  cap.statistical_result.verdict = 'REJECT_TREATMENT';
  await page.fill('textarea[aria-label="Capsule JSON"]', JSON.stringify(cap)); await page.click('text=Check and import');
  await page.waitForSelector('text=refused and nothing was stored'); console.log('tampered:', (await page.textContent('section[aria-label="Import a capsule"] .err')).slice(0, 120));
  await page.fill('textarea[aria-label="Capsule JSON"]', ''); await page.fill('input[aria-label="Gist link"]', 'https://169.254.169.254/latest');
  await page.click('text=Check and import'); await page.waitForTimeout(300);
  console.log('internal url:', (await page.textContent('section[aria-label="Import a capsule"] .err')).slice(0, 120));
  await shot('5-import-refused');
  // received capsule: trust ladder, compatibility, reproduce (needs approval)
  await page.click('section[aria-label="Received"] button.link'); await page.waitForSelector('text=Trust on this installation');
  await page.click('text=Check compatibility'); await page.waitForSelector('text=Reproduction checklist'); await shot('6-received-compat');
  await page.click('text=Reproduce on this device…'); await page.click('text=Create run (needs approval to start)');
  await page.waitForSelector('text=Approval required', { timeout: 15000 }); await shot('7-reproduce-awaits-approval');
  console.log('approval card shown; starts remain gated');
  await page.click('#show-exchange'); await page.waitForSelector('section[aria-label="Received"] button.link');
  await page.click('section[aria-label="Received"] button.link'); await page.waitForSelector('text=Compare…');
  await page.click('text=Compare…'); await page.waitForSelector('.cmp'); assert((await page.textContent('.cmp')) === 'NOT COMPARABLE', 'kalman vs particle not comparable'); await shot('8-compare');
  // Cast: characters and the balance come from /api/cast, the stage draws them
  await page.click('#show-cast'); await page.waitForSelector('.cn'); await page.waitForTimeout(600);
  const cast = await page.evaluate(() => fetch('/api/cast?n=1500', { headers: { Authorization: 'Bearer ' + localStorage.getItem('twig.token') } }).then((r) => r.json()));
  assert((await page.$$('.cn')).length === cast.characters.length, 'one label per journal character');
  assert(cast.characters.some((c) => c.kind === 'person') && cast.characters.some((c) => c.kind === 'agent'), 'people and agents in the cast');
  assert(await page.$('.stage.cast canvas'), 'cast canvas drawn');
  await page.click('.cn >> nth=0'); assert((await page.getAttribute('.cn >> nth=0', 'aria-pressed')) === 'true', 'selecting a character');
  let ai = ''; for (let i = 0; i < 30 && Number(ai) !== cast.balance.ai; i++) { await page.waitForTimeout(100); ai = (await page.textContent('.tile.bal-ai .v')).trim(); }   // the count may still be rolling
  assert(Number(ai) === cast.balance.ai, `balance shows the API count (${ai} vs ${cast.balance.ai})`);
  console.log('cast:', cast.characters.length, 'characters,', cast.links.length, 'handoffs, balance', JSON.stringify(cast.balance));
  // command palette: Ctrl+K opens it, typing filters, Enter navigates, Escape returns focus
  await page.keyboard.press('Control+k'); await page.waitForSelector('.palette [role=combobox]');
  assert((await page.evaluate(() => document.activeElement.getAttribute('role'))) === 'combobox', 'palette input focused');
  await page.keyboard.type('metrics'); await page.waitForTimeout(150); await page.keyboard.press('Enter');
  await page.waitForTimeout(500); assert(!(await page.$('.palette')), 'palette closed after choosing');
  assert((await page.getAttribute('#show-metrics', 'aria-current')) === 'page' || (await page.textContent('#view')).includes('Metrics'), 'palette navigated to metrics');
  await page.keyboard.press('Control+k'); await page.waitForSelector('.palette'); await page.click('.pal-status');
  assert((await page.evaluate(() => document.activeElement.getAttribute('role'))) === 'combobox', 'a click inside the palette keeps focus in its search');
  assert(await page.evaluate(() => document.querySelector('.top').inert), 'the page behind the palette is inert'); await page.keyboard.press('Escape');
  assert(!(await page.$('.palette')), 'Escape closes the palette'); console.log('palette ok');
  // contrast: the toggle sets the attribute and is remembered
  await page.click('#contrast');
  assert((await page.getAttribute('html', 'data-contrast')) === 'more' && (await page.getAttribute('#contrast', 'aria-pressed')) === 'true', 'high contrast on');
  await page.reload(); await page.waitForSelector('#contrast');
  assert((await page.getAttribute('html', 'data-contrast')) === 'more', 'contrast remembered');
  await page.click('#contrast'); assert((await page.getAttribute('html', 'data-contrast')) === null, 'contrast back to standard'); console.log('contrast ok');
  // viewer: read-only
  await page.evaluate((t) => localStorage.setItem('twig.token', t), vic); await page.goto(U('/console'));
  await page.click('#show-exchange'); await page.waitForSelector('text=Your role can read capsules but not import them');
  assert(!(await page.$('select[aria-label="Place this installation at"]')), 'viewer cannot place the installation');
  assert((await page.textContent('section[aria-label="On the map"]')).includes('An approver sets this'), 'viewer sees who sets the site');
  console.log('viewer read-only ok');
  // reduced motion: no animation anywhere, the page still works
  await page.emulateMedia({ reducedMotion: 'reduce' }); await page.evaluate((t) => localStorage.setItem('twig.token', t), ana); await page.goto(U('/console'));
  await page.click('#show-exchange'); await page.waitForSelector('button.gl');
  const anim = await page.$eval('.ticker .track', (e) => getComputedStyle(e).animationName);
  assert(anim === 'none', 'ticker still while reduced motion: ' + anim); console.log('reduced motion: ticker animation', anim);
  assert((await page.$$('.w')).length === 0, 'no word motion under reduced motion');
  const unexpected = errors.filter((e) => !/status of (400|401|422)/.test(e)); assert(!unexpected.length, 'console errors: ' + unexpected.join(' | '));
  console.log(process.exitCode ? 'UI CHECK FAILED' : 'UI CHECK PASSED');
  await br.close();
})().catch((e) => { console.error('FAIL', e); process.exit(1); });
