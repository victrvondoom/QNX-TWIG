# Test matrix

What each check covers, where it runs, and what a pass does and does not
prove. "linux-sim" means the real target C code built against the Linux
emulation of QNX IPC (`target/sim/`). It is never QNX evidence.

| Layer | What runs | Where | Command | Last result |
|---|---|---|---|---|
| Target C, pure logic | SHA-256 FIPS vectors, latency histogram, schema validation, protocol layout (`target/tests/unit_test.c`) | Linux (any) | `make -C target PLATFORM=linux-sim check` | pass (gcc 13, clang) |
| Target C, EVT fit | Gumbel fit, runs test, r1, PWM ξ, model status on 5 golden series (`target/tests/evt_test.c`) | Linux | same | pass |
| Target C, memory safety | both of the above under ASan and UBSan | Linux | `make -C target PLATFORM=linux-sim SAN=1 OUT=build/linux-sim-san check` | pass |
| Target C, compile hygiene | `-Wall -Wextra -Wshadow -Wformat=2 -Werror`, printf attributes, gcc and clang | Linux | CI matrix | clean |
| Target C, **QNX build** | `qcc` for x86_64 and aarch64le | QNX SDP 8.0 host | `make -C target ARCH=x86_64` | **pass** for x86_64 and aarch64le (SDP 8.0.6, 0 warnings each, `docs/evidence/qnx/`) |
| C ↔ Python twin | the C fit and `host/twig/evt.py` agree on every golden series | Linux | `pytest host/tests/test_evt_c.py` | pass |
| Scenarios A–K, end to end | twigd, twigctl, ecu_thermal and twigload processes; criteria read the ledger | linux-sim | `cd host && python3 -m twig bench run all --platform linux-sim` | **12/12 PASS** (`docs/evidence/sim/twigbench-linux-sim/`) |
| Scenarios A–K, **on QNX** | same scripts, run on the target over ssh | QNX 8.0 | `... bench run all --target root@<ip>` | QNX 8.0 in a VM: **11 PASS, 1 INCONCLUSIVE** (E: heavy tail inside the miss budget; K passed on a re-run after its QNX fix), `docs/evidence/qnx/twigbench-qnx-x86_64-qemu/` and `...-K-rerun/` |
| Scenario T, **on QNX** | tracelogger around a miss caused by a priority-60 burst; `twig why` on traceprinter's text | QNX 8.0 (QEMU/KVM VM) | `... bench run T --target root@<ip>` | **PASS** after a parser fix, FAIL as run (`docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T/`) |
| Demo and evidence package | `scripts/evidence.sh`: build, twigbench, EMA vs Kalman A/B, calibrated particle-filter overrun, on-target rollback, latch refusal, ledger verify plus anchor, report | linux-sim | `scripts/evidence.sh` | pass (`docs/evidence/sim/demo-linux-sim/`) |
| Demo, **on QNX** | the same, over ssh | QNX 8.0 virtual machines: x86_64 (QEMU/KVM) and aarch64le (QEMU, emulated ARM) | `TARGET=root@<ip> scripts/evidence.sh` | **pass** on both (`docs/evidence/qnx/`): guardrail rejection and latch, `handler_prio` 50, ledger verified; not run on hardware |
| Scenario A in the test suite | full pipeline smoke test (build output → run → judge) | linux-sim | `pytest host/tests/test_bench.py` | pass |
| Scenario definitions | every script parses (`sh -n`); judge verdict logic; anchor and tamper detection on synthetic ledgers | Linux | `pytest host/tests/test_bench.py` | pass |
| Guardrail decision rules | Monte-Carlo with ground truth: 7 scenarios × 400 runs × 300 windows; k = 1, k = 2, deterministic only | Linux | `python3 -m twig.evt_study ...` (STATISTICAL_VALIDATION.md) | reproduced byte-identical |
| Guardrail study regression | smaller study (40 runs) with asserted bounds | Linux | `pytest host/tests/test_host.py -k evt_study` | pass |
| Analyser calibration | A/A false-positive rate and power for t-test and mSPRT, 4000 reps per cell | Linux | `python3 -m twig.calibration` | reproduced byte-identical |
| Analyser | statistics, verdicts, p-value floor and formatting, report | Linux | `pytest host/tests/test_analyze.py host/tests/test_host.py` | pass |
| Host security | key file, stream tickets, URL tokens refused, persistent rate limit, timeouts and cancellation, ID-bound abort, leases, per-run concurrency, ledger anchors | Linux | `pytest host/tests/test_hardening.py` | pass (9) |
| Host system | the workflow acceptance criteria (approvals, crash resume, dead letters, injection flags, KG, journal, HTTP auth, MCP) | Linux, simulated targets (`host/twig/sim.py`) | `pytest host/tests/test_system.py` | pass (22) |
| Fleet operations | memory, incident, debt, rollout, MCP standalone | Linux, simulated targets | `pytest host/tests/test_ops.py` | pass (12) |
| Agent evals | intent 14/14, planner 6/6, workflow 7/7 | Linux, simulated targets, no LLM | `cd host && python3 -m twig eval all` | 1.0 / 1.0 / 1.0 |
| Live LLM (Sarvam) | planner and Q&A against the real API | needs `SARVAM_API_KEY` | `python3 -m twig plan ...` | **not re-run in this pass** |
| Live Flagsmith | read path and refusal write-back | needs `FLAGSMITH_ENVIRONMENT_KEY` | `python3 -m twig flagsmith-sync ...` | **not re-run in this pass** |
| TWIG Exchange: capsules | creation from linux-sim and synthetic QNX-labelled ledgers, 13 tampering cases, 8 unsafe inputs, privacy scrub, withheld ledger lines, report-only capsules | Linux | `pytest host/tests/test_exchange.py` | pass |
| TWIG Exchange: journey and trust | person-to-person import, duplicates, equivocation, imports never reach memory or the target, lifecycle, reproduction gated by approval, comparison, search | Linux, simulated targets | same | pass |
| TWIG Exchange: Gist transport | publish with read-back, typed failures, no token → no request, generic `GITHUB_TOKEN` ignored, 11 refused URLs, redirects, truncated raw links | Linux, **MOCK** of GitHub's API | same | pass; **never run against real GitHub** |
| TWIG Exchange: assistant and API | 25 utterances in EN/HI/TA, confirm/cancel per language, person-bound single-use expiring actions, viewer refusals, HTTP routes and roles, CLI | Linux, simulated targets | same | pass (115 Exchange tests in total) |
| Landing, sign-in and the console gate in a browser | the landing page carries neither the console nor the sign-in form; its loop has one cell per real procedure step plus one per approval, the only person gate in an experiment is before `start`, the rollout shows its evidence gate; `/console#/cast` without a token goes to `/login` and returns to the cast after sign-in; a refused token is not stored; `next` pointing at another site falls back to the console; an unknown view is replaced by home and Back does not return to it | headless Chromium | `scripts/ui-exchange-check.sh` | pass |
| Exchange console in a browser | home doors with live counts; current view marked; the world map draws real land and the sourced QNX sites, one origin label per declared location, a capsule without a location listed and not placed, no arcs until an approver places the installation, setting the site updates the map in place, globe/flat toggle, viewer cannot set the site; voice device and safety stepper follow preview → confirm; dashboard, share preview → confirm (spoken Hindi "yes" through the single recogniser, scripted), denied-microphone message, download, publish disabled without a token, refused imports, compatibility → reproduce stops at approval, comparison, viewer; word motion leaves the heading text unchanged and counted tiles end on the API's figures; reduced motion stops all animation and splits no text | headless Chromium (Playwright) | `scripts/ui-exchange-check.sh` (CI job `exchange-ui`) | pass; the speech API is a scripted stand-in, not a real microphone |
| Exchange walkthrough (two installations) | create, verify, import, explain; three forgeries refused (edited verdict, resealed verdict, simulation relabelled as QNX) | Linux, committed linux-sim evidence | `scripts/exchange-demo.sh` (CI host job) | pass; exits non-zero if any forgery is accepted |
| Pages and public API (`test_pages.py`) | `/`, `/login`, `/console` serve the right page with the security headers; the landing and sign-in pages never carry the console; `/index.html` moves to `/console`; pages only through the route table (no `.html` by name, case variants, trailing slashes, encoded traversal); `/api/health` gives a count and names only with a token; `/api/procedures` matches the engine's procedures step for step, carries no arguments, and every step that changes a target needs an approver except the standby revert; other routes need a token | Linux, simulated target | `pytest host/tests/test_pages.py` | pass (2) |
| CI gate (`test_gate.py`) | `twig gate` passes the committed QNX evidence (x86_64 and aarch64le) with `--require-platform qnx`; linux-sim evidence fails that requirement; an edited ledger line, a simulation relabelled as QNX and a stored verdict that disagrees with the recomputation are refused (exit 2); policy limits; SARIF 2.1.0 shape and JUnit XML; a TwigBench FAIL fails the gate | Linux, committed evidence | `pytest host/tests/test_gate.py` | pass (10) |
| Kernel-trace root cause (`test_kev.py`) | `twig why` on **synthetic** traceprinter text written from the documented QNX 8.0 format: per-CPU run timeline, 32-bit timestamp unwrap, a missed cycle attributed to the higher-priority thread that ran while the loop was ready, own overrun, blocked/IPC, undetermined when the trace is short; markers tied to ledger lines by seq and hash; junk lines counted, not guessed; scenario T is INCONCLUSIVE on linux-sim ("kernel trace needs QNX") | Linux, synthetic fixtures and the committed real QNX trace | `pytest host/tests/test_kev.py` | pass (13), including one test on the **real QNX 8.0 trace** of scenario T |
| Cast (`/api/cast`) | characters, handoffs and balance counted from journal events; a target call adds a hop to the target; replay order; per-user visibility (a team-scoped user sees no other team's agents; replay of a hidden run is 403); 400 for a bad id or `n`, 404 for an unknown run, 401 without a user; the kill switch counts as a decision, a failed target call does not count as reaching the target; the simulated target is flagged | Linux, simulated targets | `pytest host/tests/test_cast.py` | pass (5) |
| Cast, palette and contrast in a browser | one label per API character, canvas drawn, selection, the balance tile ends on the API's count; Ctrl+K focuses the search, Enter navigates, Escape closes; the contrast toggle sets `data-contrast`, is remembered across a reload and switches back | headless Chromium | `scripts/ui-exchange-check.sh` | pass |
| Screenshot tour | drives real flows (ask, approve, verdict, investigate, roll out with approvals) through every dashboard and fails on any console error | headless Chromium, simulated target | `scripts/screenshots.sh` | pass (22 screenshots); the target is a simulation, not QNX |
| Judge scorecard | runs the clean `-Werror` build, the C tests, the host suite, the evidence package, the Exchange walkthrough and the browser check; re-verifies the ledger, shows that editing one number in a copy is detected, reads rollbacks, the guardrail verdict, the latch and the SIMULATION label from the files produced; QNX row BLOCKED unless the package says `platform=qnx` | Linux (and the Docker image) | `scripts/judge.sh` → `results/judge/SCORECARD.md` | pass on linux-sim: 15 PASS, 1 BLOCKED (QNX); on QNX 8.0 in a VM (`TARGET=...`): 15 PASS, 0 BLOCKED, browser skipped (`docs/evidence/qnx/scorecard/`); in Docker the browser row is SKIPPED (no browser in the image) |
| Live console demo | seeds three users and the linux-sim ledger, starts the console on one simulated target, asks for an experiment as the operator and checks it stopped at the approval step (nothing approved by the script); tokens printed and kept in a mode-600 file, never in a URL; SIGTERM stops it in under a second | Linux, Docker | `scripts/console-demo.sh`, `docker run -p 127.0.0.1:8765:8765 twig console` | pass (manual run) |
| Documented test counts (`test_docs.py`) | every test count in README, TEST_MATRIX, ARCHITECTURE, HACKATHON_EVIDENCE and EXCHANGE equals what the suite collects; skips on a partial run | Linux | `pytest host/tests` | pass (1) |
| Older run views in a browser | layout, EventSource reconnect with tickets | browser | manual | `node --check` only; not browser-tested |

Totals: 229 pytest tests (`python3 -m pytest -q host/tests`), 2 C test
programs and 12 scenarios.

## What a pass does not prove

- **QNX behaviour is verified only by the demo, in a virtual machine.** The
  QNX run (QEMU/KVM, `docs/evidence/qnx/`) shows the `qcc` build, pulse
  priority inheritance (`handler_prio` 50), `ClockCycles()` timing and the
  on-target guardrail. Scenarios A–K also ran there (11 PASS, 1
  INCONCLUSIVE), including `ConnectClientInfo()` refusing another uid (K).
  The demo also ran on an aarch64le QNX VM whose ARM CPU is emulated, so
  its timings say nothing about ARM hardware. Nothing has run on QNX hardware
  (QNX_TARGET_VERIFICATION.md).
- Scenario timing in linux-sim depends on the host. On shared CI runners,
  isolated deadline misses from preemption occur, so the CI TwigBench job is
  non-gating and uploads its verdicts as an artefact.
- The host system tests use a simulated twigd (`host/twig/sim.py`), so they
  test the host's logic, not the target's.
