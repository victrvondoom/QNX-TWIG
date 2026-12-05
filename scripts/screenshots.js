// Screenshot tour of the TWIG console (run by scripts/screenshots.sh). Every
// screen shows real data from the running console: the runs are really asked,
// approved and carried to their verdict against the simulated target. Nothing
// is staged in the page. Pages are scrolled through first, so every panel's
// entrance animation has played and the numbers have settled.
const { chromium, devices } = require('playwright');
const fs = require('fs');
const OUT = process.argv[2]; const B = process.argv[3]; const SHOTS = process.argv[4] || 'docs/screenshots';
const U = (p) => new URL(p, B).href;
const [ana] = fs.readFileSync(OUT + '/tokens.txt', 'utf8').trim().split('\n');
const made = [];
(async () => {
  const br = await chromium.launch();
  const ctx = await br.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  const page = await ctx.newPage();
  const errors = []; page.on('pageerror', (e) => errors.push(String(e)));
  page.on('console', (m) => { if (m.type() === 'error' && !/status of (400|403|409|422)/.test(m.text())) errors.push(m.text()); });
  const api = (p, o = {}) => page.evaluate(([p, o]) => fetch(p, { ...o, headers: { Authorization: 'Bearer ' + localStorage.getItem('twig.token'), 'Content-Type': 'application/json' } }).then((r) => r.json()), [p, o]);
  // play every entrance: scroll to the bottom and back, then let counters land
  const settle = async (ms = 1400) => {
    await page.waitForTimeout(400);
    await page.evaluate(async () => { for (let y = 0; y < document.body.scrollHeight; y += 500) { scrollTo(0, y); await new Promise((r) => setTimeout(r, 90)); } scrollTo(0, 0); });
    await page.waitForTimeout(ms);
  };
  // a full-page capture stitches the page as one tall image: sticky bars would land mid-page, so they are
  // laid out in place for the capture only (presentation; no content changes)
  const flat = '.top,.status{position:relative!important}.side,.feed{position:static!important}body{padding-bottom:0!important}';
  const shot = async (name, caption, full = true) => {
    const path = `${SHOTS}/${name}.jpg`;
    await page.mouse.move(2, 2);
    if (full) await settle(700);
    const tag = full ? await page.addStyleTag({ content: flat }) : null;
    if (tag) await page.waitForTimeout(150);
    await page.screenshot({ path, fullPage: full, type: 'jpeg', quality: 82 });
    if (tag) await tag.evaluate((t) => t.remove());
    made.push({ file: `${name}.jpg`, caption }); console.log('shot', name);
  };
  const ask = async (q) => { await page.click('#show-home'); await page.waitForTimeout(500); await page.fill('#q', q); await page.click('#go'); await page.waitForSelector('#view .card h1'); };
  const latest = async (kind) => (await api('/api/runs')).find((r) => r.kind === kind);
  const until = async (kind, states, s = 120) => {
    for (let i = 0; i < s; i++) { const r = await latest(kind); if (r && states.includes(r.state)) return r; await page.waitForTimeout(1000); }
    return latest(kind);
  };

  // 1. the public pages: landing (with the engine's real procedures) and sign-in
  await page.goto(U('/')); await page.waitForSelector('.lanes .cell'); await page.waitForTimeout(1800);
  await shot('01-landing', 'The landing page, public. The status line is this server\'s own /api/health, read now.', false);
  await page.click('a[href="#loop"]'); await page.waitForTimeout(600);
  await page.click('.loop-ctl button:text-is("Pause")').catch(() => {});
  for (let i = 0; i < 3; i++) await page.click('.loop-ctl button:has-text("Next")');
  await page.locator('#loop').scrollIntoViewIfNeeded(); await page.waitForTimeout(900);
  await page.screenshot({ path: `${SHOTS}/02-landing-loop.jpg`, type: 'jpeg', quality: 82 });
  made.push({ file: '02-landing-loop.jpg', caption: 'Walk the loop: the experiment procedure read from /api/procedures, in swimlanes by who holds control. The approver\'s gate sits before the only step that starts anything on the target.' }); console.log('shot 02-landing-loop');
  await shot('03-landing-full', 'The whole landing page: the loop, who decides, what is inside the console, and what is proven and what is not.');
  await page.click('#cta-main'); await page.waitForSelector('#login-form'); await page.waitForTimeout(1500);
  await shot('04-sign-in', 'Sign-in, its own page. The token is checked by the server before it is stored; afterwards the visitor returns to the view they asked for.', false);
  await page.fill('#token', ana); await page.click('#login-go'); await page.waitForURL(/\/console/); await page.waitForSelector('.doors .door');
  await settle(2200);
  await shot('05-home', 'Home: live figures from the API (targets, kill switch, approvals, runs, journal), refreshed every 10 s; doors into every dashboard.');

  // 2. an experiment: AI proposes, a person approves, the target decides, statistics judge
  await ask('is kalman better than ema?');
  await page.waitForSelector('text=Approval required', { timeout: 30000 }); await settle();
  await shot('06-experiment-awaits-approval', 'An experiment the planner proposed (kalman vs ema). Nothing touches the target until a person approves.');
  await page.fill('input[aria-label="Reason"]', 'screenshot tour'); await page.click('.approval button:text-is("Approve")');
  const exp = await until('experiment', ['succeeded', 'failed', 'cancelled'], 150);
  await page.waitForTimeout(1500);
  await page.evaluate(() => document.querySelector('#runs button') && document.querySelector('#runs button').click());
  await page.waitForTimeout(800);
  const runBtn = await page.$(`#runs button:has-text("is kalman better than ema?")`); if (runBtn) await runBtn.click();
  await page.waitForTimeout(1500); await settle(1800);
  await shot('07-experiment-verdict', `The same run carried to its end (state: ${exp && exp.state}): the target ran the switchback, the verifier's paired statistics give the verdict.`);

  // 3. investigate
  await ask('why was filter rolled back on car-17?');
  const inv = await until('investigate', ['succeeded', 'failed', 'cancelled'], 60);
  const invBtn = await page.$('#runs button:has-text("why was filter rolled back")'); if (invBtn) await invBtn.click();
  await page.waitForTimeout(1500); await settle();
  await shot('08-investigate', `Investigate: "why was filter rolled back on car-17?" (state: ${inv && inv.state}). Incidents and context come from the acquired ledger and the knowledge graph.`);

  // 4. roll out (gated by evidence and an approver)
  await ask('roll out filter=kalman');
  await page.waitForTimeout(4000);
  let ro = await latest('rollout');
  for (let i = 0; i < 4 && ro && ro.state === 'waiting_approval'; i++) {
    const ap = (await api('/api/approvals')).filter((a) => a.run_id === ro.id);
    for (const a of ap) await api(`/api/approvals/${a.id}`, { method: 'POST', body: JSON.stringify({ decision: 'approve', reason: 'screenshot tour' }) });
    await page.waitForTimeout(4000); ro = await latest('rollout');
  }
  ro = await until('rollout', ['succeeded', 'failed', 'cancelled'], 60);
  const roBtn = await page.$('#runs button:has-text("roll out filter=kalman")'); if (roBtn) await roBtn.click();
  await page.waitForTimeout(1500); await settle();
  await shot('09-rollout', `Roll out filter=kalman (state: ${ro && ro.state}): the security agent's gate needs proven evidence, and every stage needs an approver.`);

  // 5. knowledge graph and metrics
  if (await page.isVisible('#show-graph')) { await page.click('#show-graph'); await page.waitForTimeout(1500); await settle(); await shot('10-knowledge-graph', 'Knowledge graph: currently valid facts filed from the acquired ledgers.'); }
  await page.click('#show-metrics'); await page.waitForTimeout(1200); await settle(1800);
  await shot('11-metrics', 'Metrics from the journal: task completion, policy denials, tools, runs by state, datasets. Re-read every 15 s.');

  // 6. the cast, live and replayed
  await page.click('#show-cast'); await page.waitForSelector('.cn'); await settle(2200);
  await page.click('.cn.agent >> nth=1'); await page.waitForTimeout(800);
  await shot('12-cast', 'Cast: every character the journal recorded (people, AI agents, engine, target) and the handoffs between them. The balance contrasts AI work with human decisions.');
  await page.evaluate(() => scrollTo(0, 0));
  const sel = await page.$('select[aria-label="Run to replay"]');
  const expOpt = await page.$$eval('select[aria-label="Run to replay"] option', (o) => (o.find((x) => x.textContent.startsWith('is kalman')) || {}).value);
  if (sel && expOpt) {
    await page.selectOption('select[aria-label="Run to replay"]', expOpt); await page.click('.cast-tools button:text-is("Replay")');
    await page.locator('.stage.cast').scrollIntoViewIfNeeded(); await page.waitForTimeout(5200);
    await page.screenshot({ path: `${SHOTS}/13-cast-replay.jpg`, type: 'jpeg', quality: 82 });
    made.push({ file: '13-cast-replay.jpg', caption: 'Replay: the experiment run\'s recorded handoffs played back in journal order. Sparks travel from character to character.' }); console.log('shot 13-cast-replay');
    await page.click('.cast-tools button:text-is("Stop")').catch(() => {});
  }

  // 7. Exchange
  await page.click('#show-exchange'); await page.waitForSelector('button.gl'); await settle(2000);
  await shot('14-exchange', 'TWIG Exchange: capsules shared with their evidence, the real-coastline map with the sourced QNX sites and declared origins.', false);
  await shot('15-exchange-full', 'The whole Exchange dashboard: counts, map, assistant, share, import and the capsule lists.');
  await page.fill('#x-say', 'share my last experiment'); await page.press('#x-say', 'Enter');
  await page.waitForSelector('#x-reply button:has-text("Confirm")'); await page.locator('#x-say').scrollIntoViewIfNeeded(); await page.waitForTimeout(1200);
  await page.screenshot({ path: `${SHOTS}/16-exchange-assistant.jpg`, type: 'jpeg', quality: 82 });
  made.push({ file: '16-exchange-assistant.jpg', caption: 'The Exchange assistant previews a share and waits for a yes; the stepper shows where the safety flow is.' }); console.log('shot 16-exchange-assistant');
  await page.click('#x-reply button:has-text("Cancel")').catch(() => {});
  await page.click('#show-exchange'); await page.waitForSelector('section[aria-label="Received"] button.link');
  await page.click('section[aria-label="Received"] button.link'); await page.waitForSelector('text=Trust on this installation');
  await page.click('text=Check compatibility'); await page.waitForSelector('text=Reproduction checklist'); await settle();
  await shot('17-capsule', 'A received capsule: the trust ladder, the recomputed verdict, where it ran (from the ledger), compatibility and the reproduction checklist.');
  await page.click('text=Compare…'); await page.waitForSelector('.cmp'); await settle();
  await shot('18-compare', 'Compare two capsules: kalman vs particle filter are NOT COMPARABLE, and the page says why.');

  // 8. palette and contrast
  await page.click('#show-home'); await page.waitForTimeout(1500);
  await page.keyboard.press('Control+k'); await page.waitForSelector('.palette'); await page.keyboard.type('kal'); await page.waitForTimeout(900);
  await shot('19-command-palette', 'Ctrl+K: jump to any view, run, capsule or replay; type to filter.', false);
  await page.keyboard.press('Escape');
  await page.click('#contrast'); await page.click('#show-cast'); await page.waitForSelector('.cn'); await settle(1600);
  await shot('20-high-contrast', 'High contrast: black surfaces, white text, bright rules, no decorative glow. Follows the system setting until you choose.', false);
  await page.click('#contrast');

  // 9. phone
  const ph = await br.newContext({ ...devices['iPhone 13'] });
  const pp = await ph.newPage();
  await pp.goto(U('/')); await pp.evaluate((t) => localStorage.setItem('twig.token', t), ana); await pp.goto(U('/console')); await pp.waitForSelector('.doors .door'); await pp.waitForTimeout(2600);
  await pp.screenshot({ path: `${SHOTS}/21-phone-home.jpg`, type: 'jpeg', quality: 82 }); made.push({ file: '21-phone-home.jpg', caption: 'Phone: one column, the nav scrolls sideways.' }); console.log('shot 21-phone-home');
  await pp.click('#show-cast'); await pp.waitForSelector('.cn'); await pp.addStyleTag({ content: flat }); await pp.locator('.stage.cast').scrollIntoViewIfNeeded(); await pp.waitForTimeout(2200);
  await pp.locator('.stage.cast').screenshot({ path: `${SHOTS}/22-phone-cast.jpg`, type: 'jpeg', quality: 82 }); made.push({ file: '22-phone-cast.jpg', caption: 'Phone: the Cast stage. People and tooling along the top, the agents around the engine, the target at the bottom.' }); console.log('shot 22-phone-cast');
  await ph.close();

  fs.writeFileSync(`${SHOTS}/index.json`, JSON.stringify({ made: new Date().toISOString().slice(0, 10), target: 'simulated (twig serve --sim 1): a SIMULATION, not QNX', shots: made }, null, 2) + '\n');
  if (errors.length) { console.error('console errors:', errors.join(' | ')); process.exitCode = 1; }
  console.log(process.exitCode ? 'TOUR FAILED' : `TOUR DONE: ${made.length} screenshots`);
  await br.close();
})().catch((e) => { console.error('FAIL', e); process.exit(1); });
