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

## 01. Sign in

Sign-in. The headline rises word by word; the dot field behind it is decoration.

![Sign in](screenshots/01-sign-in.jpg)

## 02. Home

Home: live figures from the API (targets, kill switch, approvals, runs, journal), refreshed every 10 s; doors into every dashboard.

![Home](screenshots/02-home.jpg)

## 03. Experiment awaits approval

An experiment the planner proposed (kalman vs ema). Nothing touches the target until a person approves.

![Experiment awaits approval](screenshots/03-experiment-awaits-approval.jpg)

## 04. Experiment verdict

The same run carried to its end (state: succeeded): the target ran the switchback, the verifier's paired statistics give the verdict.

![Experiment verdict](screenshots/04-experiment-verdict.jpg)

## 05. Investigate

Investigate: "why was filter rolled back on car-17?" (state: succeeded). Incidents and context come from the acquired ledger and the knowledge graph.

![Investigate](screenshots/05-investigate.jpg)

## 06. Rollout

Roll out filter=kalman (state: succeeded): the security agent's gate needs proven evidence, and every stage needs an approver.

![Rollout](screenshots/06-rollout.jpg)

## 07. Knowledge graph

Knowledge graph: currently valid facts filed from the acquired ledgers.

![Knowledge graph](screenshots/07-knowledge-graph.jpg)

## 08. Metrics

Metrics from the journal: task completion, policy denials, tools, runs by state, datasets. Re-read every 15 s.

![Metrics](screenshots/08-metrics.jpg)

## 09. Cast

Cast: every character the journal recorded (people, AI agents, engine, target) and the handoffs between them. The balance contrasts AI work with human decisions.

![Cast](screenshots/09-cast.jpg)

## 10. Cast replay

Replay: the experiment run's recorded handoffs played back in journal order. Sparks travel from character to character.

![Cast replay](screenshots/10-cast-replay.jpg)

## 11. Exchange

TWIG Exchange: capsules shared with their evidence, the real-coastline map with the sourced QNX sites and declared origins.

![Exchange](screenshots/11-exchange.jpg)

## 12. Exchange full

The whole Exchange dashboard: counts, map, assistant, share, import and the capsule lists.

![Exchange full](screenshots/12-exchange-full.jpg)

## 13. Exchange assistant

The Exchange assistant previews a share and waits for a yes; the stepper shows where the safety flow is.

![Exchange assistant](screenshots/13-exchange-assistant.jpg)

## 14. Capsule

A received capsule: the trust ladder, the recomputed verdict, where it ran (from the ledger), compatibility and the reproduction checklist.

![Capsule](screenshots/14-capsule.jpg)

## 15. Compare

Compare two capsules: kalman vs particle filter are NOT COMPARABLE, and the page says why.

![Compare](screenshots/15-compare.jpg)

## 16. Command palette

Ctrl+K: jump to any view, run, capsule or replay; type to filter.

![Command palette](screenshots/16-command-palette.jpg)

## 17. High contrast

High contrast: black surfaces, white text, bright rules, no decorative glow. Follows the system setting until you choose.

![High contrast](screenshots/17-high-contrast.jpg)

## 18. Phone home

Phone: one column, the nav scrolls sideways.

![Phone home](screenshots/18-phone-home.jpg)

## 19. Phone cast

Phone: the Cast stage. People and tooling along the top, the agents around the engine, the target at the bottom.

![Phone cast](screenshots/19-phone-cast.jpg)
