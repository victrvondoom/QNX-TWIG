# Console screenshots

Every dashboard of the TWIG console, captured by `scripts/screenshots.sh` on
2026-12-05. The tour signs in, asks real questions, approves the runs and
waits for their verdicts; nothing is staged in the page.

**Target: simulated (twig serve --sim 1): a SIMULATION, not QNX.** The verdicts, ledgers and counts are real
outputs of the console against `host/twig/sim.py`. They are not QNX evidence;
see [QNX_TARGET_VERIFICATION.md](QNX_TARGET_VERIFICATION.md).

Re-create them (Linux, Chromium via Playwright, about four minutes):

```bash
scripts/screenshots.sh
```

## 01. Landing

The landing page, public. The status line is this server's own /api/health, read now.

![Landing](screenshots/01-landing.jpg)

## 02. Landing loop

Walk the loop: the experiment procedure read from /api/procedures, in swimlanes by who holds control. The approver's gate sits before the only step that starts anything on the target.

![Landing loop](screenshots/02-landing-loop.jpg)

## 03. Landing full

The whole landing page: the loop, who decides, what is inside the console, and what is proven and what is not.

![Landing full](screenshots/03-landing-full.jpg)

## 04. Sign in

Sign-in, its own page. The token is checked by the server before it is stored; afterwards the visitor returns to the view they asked for.

![Sign in](screenshots/04-sign-in.jpg)

## 05. Home

Home: live figures from the API (targets, kill switch, approvals, runs, journal), refreshed every 10 s; doors into every dashboard.

![Home](screenshots/05-home.jpg)

## 06. Experiment awaits approval

An experiment the planner proposed (kalman vs ema). Nothing touches the target until a person approves.

![Experiment awaits approval](screenshots/06-experiment-awaits-approval.jpg)

## 07. Experiment verdict

The same run carried to its end (state: succeeded): the target ran the switchback, the verifier's paired statistics give the verdict.

![Experiment verdict](screenshots/07-experiment-verdict.jpg)

## 08. Investigate

Investigate: "why was filter rolled back on car-17?" (state: succeeded). Incidents and context come from the acquired ledger and the knowledge graph.

![Investigate](screenshots/08-investigate.jpg)

## 09. Rollout

Roll out filter=kalman (state: succeeded): the security agent's gate needs proven evidence, and every stage needs an approver.

![Rollout](screenshots/09-rollout.jpg)

## 10. Knowledge graph

Knowledge graph: currently valid facts filed from the acquired ledgers.

![Knowledge graph](screenshots/10-knowledge-graph.jpg)

## 11. Metrics

Metrics from the journal: task completion, policy denials, tools, runs by state, datasets. Re-read every 15 s.

![Metrics](screenshots/11-metrics.jpg)

## 12. Cast

Cast: every character the journal recorded (people, AI agents, engine, target) and the handoffs between them. The balance contrasts AI work with human decisions.

![Cast](screenshots/12-cast.jpg)

## 13. Cast replay

Replay: the experiment run's recorded handoffs played back in journal order. Sparks travel from character to character.

![Cast replay](screenshots/13-cast-replay.jpg)

## 14. Exchange

TWIG Exchange: capsules shared with their evidence, the real-coastline map with the sourced QNX sites and declared origins.

![Exchange](screenshots/14-exchange.jpg)

## 15. Exchange full

The whole Exchange dashboard: counts, map, assistant, share, import and the capsule lists.

![Exchange full](screenshots/15-exchange-full.jpg)

## 16. Exchange assistant

The Exchange assistant previews a share and waits for a yes; the stepper shows where the safety flow is.

![Exchange assistant](screenshots/16-exchange-assistant.jpg)

## 17. Capsule

A received capsule: the trust ladder, the recomputed verdict, where it ran (from the ledger), compatibility and the reproduction checklist.

![Capsule](screenshots/17-capsule.jpg)

## 18. Compare

Compare two capsules: kalman vs particle filter are NOT COMPARABLE, and the page says why.

![Compare](screenshots/18-compare.jpg)

## 19. Command palette

Ctrl+K: jump to any view, run, capsule or replay; type to filter.

![Command palette](screenshots/19-command-palette.jpg)

## 20. High contrast

High contrast: black surfaces, white text, bright rules, no decorative glow. Follows the system setting until you choose.

![High contrast](screenshots/20-high-contrast.jpg)

## 21. Phone home

Phone: one column, the nav scrolls sideways.

![Phone home](screenshots/21-phone-home.jpg)

## 22. Phone cast

Phone: the Cast stage. People and tooling along the top, the agents around the engine, the target at the bottom.

![Phone cast](screenshots/22-phone-cast.jpg)
