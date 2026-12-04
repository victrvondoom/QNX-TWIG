# QNX-Twig

**QNX-Twig is a runtime experimentation and safety-guardrail platform for
QNX. It measures competing application configurations inside a live
real-time workload and automatically rejects changes that threaten timing
guarantees.**

> **Evidence status, read this first.** Nothing has been compiled with `qcc`
> or run on QNX yet, because that needs a QNX SDP 8.0 licence and a target.
> Every number in this repository comes from one of two places:
> - the **Linux simulation build** (`linux-sim`), which runs the real target
>   C code over an emulation of QNX message passing;
> - **Monte-Carlo simulation**.
>
> Every such number is labelled SIMULATION. The QNX evidence package is one
> command away ([below](#the-evidence-package)); it has not been produced.

---

## For judges: the 60-second version

| | |
|---|---|
| **What it is** | A supervisor (`twigd`) and a client library (`libtwig`) for QNX 8.0. They run A/B experiments *inside* a running SCHED_FIFO control loop, and roll back a variant **on the target** when it threatens the loop's deadline. A host workbench, **TwigBench**, builds, deploys, runs and judges those experiments from the hash-chained evidence ledger the target writes. |
| **Category** | **Developer Tooling & Host Tools** (primary). Bonus target: **Best Use of QNX-Specific Technologies**. Not entered: Robotics & Medical, Low-level Software. |
| **What is new** | Feature flags that change only at a cycle boundary. Switchback experiments driven by a QNX timer pulse. A guardrail designed to run at the real-time loop's own priority through pulse priority inheritance (to be measured on QNX). A predictive tail-risk early warning that can act before the first missed deadline. A hash-chained, host-anchored evidence ledger. |
| **What is shown** (SIMULATION) | In the Linux simulation build, the full demo runs end to end: an EMA vs Kalman experiment gives a statistical verdict, and an unsafe treatment is rolled back by the target and latched. The ledger verifies. The scenarios pass 12/12 on linux-sim, the host has 188 tests, and CI is green. |
| **What is not shown** | Any QNX behaviour: the `qcc` build, `ClockCycles()` timing, priority inheritance, `pidin`. These are **BLOCKED** on the SDP licence. |
| **Check it yourself (5 min, Linux)** | `scripts/evidence.sh`, then open `results/evidence-linux-sim-*/report.html` |
| **Committed rehearsal** | [`docs/evidence/sim/demo-linux-sim/`](docs/evidence/sim/demo-linux-sim/), every file of the evidence package, labelled SIMULATION |

---

## The problem

Real-time teams often have two versions of a component (an EMA or a Kalman
filter, two schedulers, two codecs) and must choose one. Today that means
offline benchmarks, a redeploy and a guess: the variants are never measured
inside the live workload they will run in.

Web-style feature flags don't solve this inside a control loop:
- a flag can flip in the middle of a cycle;
- the flag system knows nothing about deadlines;
- a bad variant keeps running until a person notices.

## How QNX-Twig works

```
 QNX 8.0 target
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ sensorfuse (SCHED_FIFO 50, 500 Hz)              twigd (one thread)       │
 │  twig_cycle_begin()   ◄── flags in shm, read-only ──  name_attach("twig") │
 │    flags fixed for the whole cycle                   MsgReceive loop:     │
 │  ... control law (ema | kalman | particle) ...        admission control   │
 │  twig_cycle_end()                                     switchback blocks   │
 │    ClockCycles() timing → window ring (shm)           TWO-LAYER GUARDRAIL │
 │    MsgSendPulse WINDOW / BREACH  ── priority ──────►  rollback + latch    │
 │                                    inherited          hash-chained ledger │
 │  twigctl ── MsgSend (sender checked with ConnectClientInfo) ──►           │
 └───────────────────────────────────────────────┬──────────────────────────┘
                              events.jsonl + {seq, head} anchors (ssh)
                                                 ▼
          host: TwigBench · twig_analyze (statistics) · twig verify · report.html
```

1. **Safe points.** Flags change only at `twig_cycle_begin()`, never in the
   middle of a cycle. When nothing changed, the cost is one atomic load.
2. **Switchback experiments on the target.** Randomised pairs of control and
   treatment blocks, timed by a QNX timer pulse. Washout cycles after each
   switch are left out of the statistics.
3. **Two-layer guardrail, no host in the loop.** A hard deterministic limit
   and a predictive early warning
   ([below](#the-guardrail-a-hard-limit-and-an-early-warning)). A rolled-back
   value is **latched** until an operator clears it.
4. **Admission control.** A spec is accepted whole or rejected with every
   reason, whoever sent it: a person, a script or an AI planner.
5. **Fail-safe.** If twigd dies or hangs, the application reverts to the safe
   defaults it declared.
6. **Valid statistics.** The analysis uses per-pair block differences: a
   paired t-test, an always-valid mSPRT p-value, and p99 latency
   non-inferiority.
7. **Tamper-evident evidence.** Ledger lines carry `seq` and a SHA-256 chain
   hash. Replies carry `{seq, head}`, which the host anchors, so `twig verify`
   detects edits, insertions, reordering, deletions and later truncation.
8. **Sender authorisation.** State changes are accepted only from root,
   twigd's uid or a `-G` group, checked with `ConnectClientInfo()`.

## The three-minute demo

[`scripts/demo.sh`](scripts/demo.sh) runs **on the target**.
[`scripts/evidence.sh`](scripts/evidence.sh) builds it, copies it over, runs
it and collects the evidence. Between starting the unsafe treatment and its
rollback, the script sends **no command**: the target decides.

| Step | What happens | Rehearsal result (**SIMULATION**, linux-sim, [files](docs/evidence/sim/demo-linux-sim/)) |
|---|---|---|
| **0. Platform** | `uname -a`, `pidin info` | Linux; `pidin` not available. On QNX: QNX 8.0 and the CPU/memory map. |
| **1. A real QNX app** | twigd starts. `sensorfuse`, a 500 Hz SCHED_FIFO radar-fusion loop with a 1500 µs budget, registers its five flags. twigbench measures the cost of the safe points. | Safe-point overhead p50 134 ns, p99 1.6 µs. MsgSend round trip p50 31.6 µs. 50/50 benchmark rollbacks, at most 2 cycles. |
| **2. EMA vs Kalman** | `twigctl start filter ema kalman blocks=20 block_ms=500 washout=50`. The blocks run in a seeded order: `TCTCCTCTCTCTTCCTTCCT`. | Squared tracking error −50.0 % over 10 pairs, p = 0.0043, always-valid p = 0.0049, p99 latency non-inferior. Verdict **SHIP_TREATMENT**. |
| **3. Unsafe treatment** | `sensorfuse -b 1500 -H 200` sizes a particle filter to about 200 % of the budget **on this machine**: 47 580 particles here. A second experiment then starts. | The first treatment cycle misses its deadline. |
| **4. Rollback inside the target** | twigd's warm-up guard trips on that miss. It restores `filter=ema` and the `pf_particles` default at the next safe point, aborts the experiment and latches the bad values. | 2.4 ms from the first missed deadline to the safe variant running. 0 windows lost. Verdict **REJECT_TREATMENT_GUARDRAIL**. |
| **5. Verify** | A new experiment with `particle` is refused because the value is latched. The host verifies the ledger and checks it against the head twigd reported, then writes the before/after report. | `"reasons": ["treatment previously tripped the guardrail (twigctl clear filter)"]`. Ledger: 5220 events, `ok: true`, anchored at seq 5216. |

On QNX, the same run adds what the simulation cannot show:
- the `rollback` event's `handler_prio` should be **50**, the loop's
  priority, through pulse priority inheritance. On linux-sim it is 0;
- the timings come from `ClockCycles()`;
- `pidin info` is real.

The video script follows these steps: [docs/demo-script.md](docs/demo-script.md).

## The evidence package

One command, on a machine with QNX SDP 8.0 and a QNX target (QEMU made with
`mkqnximage`, or a Raspberry Pi):

```bash
source ~/qnx800/qnxsdp-env.sh
```

```bash
TARGET=root@<qemu-or-board-ip> ARCH=x86_64 scripts/evidence.sh
```

It writes `results/evidence-qnx-<stamp>/`:

| File | What it proves |
|---|---|
| `build.log` | the `qcc` build (`-Wall -Wextra -Wformat=2`; warnings are visible, not fatal, on the first QNX build) |
| `uname.txt`, `pidin-info.txt` | the system it ran on |
| `twigbench.json` | safe-point overhead, MsgSend round trip, 50 timed on-target rollbacks |
| `events.jsonl` | twigd's hash-chained ledger of the whole demo |
| `ledger.json` | `twig verify` result, plus a check that the head twigd reported is in the file with the same hash |
| `report.md`, `report.html` | per-experiment verdicts, p-values, latency, rollbacks; a per-application breakdown |
| `provenance.txt` | platform, git commit, modified-file count, build command, compiler, SHA-256 of every binary, run id |
| `console.txt`, `calibration.jsonl`, `final_status.json` | everything the demo printed; the particle-filter sizing; twigd's last reply |

With no `TARGET` set, the same script runs the Linux simulation and writes
`results/evidence-linux-sim-<stamp>/`. `provenance.txt` then carries
`NOTE=SIMULATION`.

## The guardrail: a hard limit and an early warning

Each telemetry window of a non-default configuration goes through two
layers (`target/twigd/twigd.c`).

**1. Deterministic: the hard limit.** Always on; its thresholds can be set
but never below 1. It rolls back when any of these happens:
- `guard` misses in one window (default 3);
- any miss during warm-up (the first 12 windows of a new configuration);
- `miss_budget` misses in the last 64 windows (default 3).

This layer is the guarantee, and step 4 of the demo is this layer.

**2. Predictive tail-risk early warning.** Optional (`tail_risk_ppm 0`
turns it off).
- **Method.** A Gumbel extreme-value fit to the last 64 window maxima
  (`target/twigd/evt.c`). It rolls back when the lower confidence bound of
  P(next window's max > budget) exceeds 1e-3. This can be **before the first
  missed deadline**, which layer 1 cannot do.
- **Assumptions.** Window maxima are independent, identically distributed
  within a configuration, and light-tailed. The runs test, lag-1
  autocorrelation and the shape estimate ξ ≤ 0.2 reject obvious violations,
  but they are weak on short samples and prove nothing. When a check fails,
  the model **stands down**: the `tail` event records `model` and `acts`, and
  layer 1 alone protects the loop (scenario E).
- **Not a certified WCET bound.** The `pwcet_1e6_ns` and `pwcet_1e9_ns`
  fields are 1e-6 and 1e-9 quantiles **extrapolated** far beyond 64
  samples. They are logged for inspection and drive no decision.

**Measured in SIMULATION** (400 runs per case, Wilson 95 % CIs, both layers):

| Case | Result |
|---|---|
| Safe variant | rolled back in 0/400 runs |
| Risky variant | caught in 391/400 runs, 329 of them before any miss; layer 1 alone catches 11/400 within 300 windows |
| Borderline variant (a third of the risk threshold) | rolled back in 34/400 runs |
| Heavy tail, Pareto α = 3: **the main limitation** | caught in 206/400 runs within 300 windows |

The full tables are in
[docs/STATISTICAL_VALIDATION.md](docs/STATISTICAL_VALIDATION.md).

## QNX-specific technology used

| QNX facility | Where | Why |
|---|---|---|
| `name_attach()` / `name_open()` | `target/twigd/twigd.c` `main()`, `target/libtwig/twig.c` | service discovery without a config file |
| `MsgReceive()` / `MsgReply()` / `MsgError()` | `twigd.c` | one single-writer server, no locks |
| `MsgSendPulse()` with sender priority | `twig.c` `publish()` | non-blocking telemetry; the guardrail is handled at the real-time loop's priority |
| `_PULSE_CODE_DISCONNECT` | `twigd.c` `main()` | detects a client that died; aborts its experiment, reclaims its slot (scenario J) |
| `timer_create()` + `SIGEV_PULSE_INIT` | `twigd.c` `start_tick_timer()` | block boundaries and heartbeat as pulses into the same receive loop |
| `ClockCycles()` + `SYSPAGE_ENTRY(qtime)->cycles_per_sec` | `twig.c`, `target/bench/twigbench.c` | cycle-accurate per-cycle timing |
| `sched_param.sched_curpriority` | `twigd.c` `handler_prio()` | records the inherited priority in every rollback, as evidence |
| `ConnectClientInfo()` | `twigd.c` `authorized()` | kernel-reported sender credentials for state-changing commands (scenario K) |
| `ThreadCtl(_NTO_TCTL_RUNMASK)` | `target/demo/ecu_thermal.c`, `twigload.c` | CPU pinning for the demo and the interference generator |
| POSIX shm, `SCHED_FIFO`, `clock_nanosleep(TIMER_ABSTIME)` | all | a deterministic periodic loop and zero-copy telemetry |

## Try it without QNX (Linux, about 5 minutes)

Needs gcc or clang and Python 3.10 or newer, with no other dependencies.

```bash
scripts/evidence.sh
```

This runs the full demo and evidence package, as SIMULATION. For the rest:
- `make -C target PLATFORM=linux-sim check` runs the C unit tests;
- `python3 -m pytest -q host/tests` runs the 188 host tests;
- `cd host && python3 -m twig bench run all --platform linux-sim` runs
  scenarios A–K.

Every result says `platform: "linux-sim"`. The simulation has no priority
inheritance, so its timings say nothing about QNX.

## TwigBench: the developer tool

Run from `host/` as `python3 -m twig ...`.

| Command | What it does |
|---|---|
| `twig bench doctor --target root@<ip>` | checks the toolchain, ssh and target before a run |
| `twig bench build --platform qnx --arch x86_64` | builds the target binaries with qcc and records provenance |
| `twig bench run all --target root@<ip>` | copies the binaries, runs scenarios A–K on the target, and fetches raw evidence with provenance |
| `twig bench run all --platform linux-sim` | the same, locally, on the simulation |
| `twig bench report DIR` / `compare A B` | PASS / FAIL / INCONCLUSIVE per criterion, read only from the target's own ledger; a QNX vs simulation diff |
| `twig verify events.jsonl --device D` | hash-chain and anchor check |
| `twig_analyze.py events.jsonl --follow` | a live verdict with an always-valid p-value |
| `twig report events.jsonl -o report.html` | a self-contained HTML report |

Scenarios A–K (baseline, safe-point flips under load, overrunning feature,
interference, heavy tail, supervisor loss, pulse flood, rollback priority,
mid-cycle publication, app exit, unauthorised sender) are described in
[docs/DEMO_SCENARIOS.md](docs/DEMO_SCENARIOS.md).

## TWIG Exchange: share an experiment with its evidence

An experiment can leave the machine as a **capsule**: one JSON file that
carries a selectively disclosed slice of twigd's on-target hash chain, not
just the result. A recipient anywhere can then:

- **check it** — digest, chain, and the verdict *recomputed* from the
  disclosed ledger events. An edited number, a rewritten verdict or a
  simulation relabelled as QNX is refused.
- **see where it ran** — QNX, linux-sim or the test double, read from the
  ledger, never from the publisher.
- **compare it** with their own results. The console says when two results
  are *not* comparable, and why.
- **reproduce it**. This creates a normal run whose start waits for an
  approver, under the recipient's own admission control and guardrail.

Someone else's capsule never becomes local evidence: it cannot feed a rollout
gate, and it cannot carry trust or permissions. Trust is decided on the
recipient's installation:
IMPORTED → INSPECTED → COMPATIBILITY_CHECKED → REPRODUCED → LOCALLY_VALIDATED.

Sharing works two ways:
- **a file**, always;
- **a GitHub Gist link**, with `TWIG_GITHUB_TOKEN`. You must choose
  `unlisted` (a secret gist: *not private*, anyone with the link can read it)
  or `public` each time. The publish counts only after a read-back matches.

A voice or typed assistant (English, Hindi, Tamil) handles share, import,
search, explain, compare and reproduce through preview → confirm → execute.
It uses the console's single browser voice stack.

```bash
cd host && python3 -m twig exchange create ../docs/evidence/sim/demo-linux-sim/events.jsonl --exp ab-kalman --publisher you
```

```bash
cd host && python3 -m twig exchange verify tc1-*.twig-capsule.json
```

Design, capsule format, threat model and limits: [docs/EXCHANGE.md](docs/EXCHANGE.md).
**Status:** tested with linux-sim evidence and simulated targets. The Gist
transport is tested with a mock only. No capsule from QNX exists yet.

## Supporting capabilities

These run on the host and **only propose**. Each target's twigd still
validates every change. **AI proposes, the QNX target decides, statistics
judge.**

- **MCP server.** Agents and IDEs can read targets. Writes are opt-in and
  still pass twigd's admission control; latch release and rollout are never
  offered to an agent.
- **Knowledge graph and experiment memory.** Verdicts with provenance,
  cited to the ledger head they came from.
- **LLM planner and grounded QNX Q&A** (Sarvam), voice in English, Hindi and
  Tamil (browser speech), and **multi-agent durable workflows** with human
  approvals.
- **Fleet tools.** AI-SRE incident reports, flag debt, and gated rollout
  with automatic revert.

These are tested against a simulated twigd (`host/twig/sim.py`). The live
Sarvam and Flagsmith paths were not re-checked in the latest pass. Commands
and details: [docs/HOST_TOOLS.md](docs/HOST_TOOLS.md). Design:
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Status, stated plainly

| Item | Status |
|---|---|
| Target C builds `-Werror` with gcc and clang; tests pass under ASan/UBSan | **verified on host** (CI) |
| Target C builds with `qcc` | **BLOCKED**: no SDP licence |
| Demo and evidence package | **verified on linux-sim**; not run on QNX |
| Scenarios A–K | **12/12 PASS on linux-sim**; not run on QNX |
| Guardrail and analyser statistics | validated by Monte-Carlo against ground truth (SIMULATION) |
| Host tests | 188/188 pass (82 before TWIG Exchange, plus 106 Exchange tests), with resource warnings as errors |
| TWIG Exchange: capsules, import, trust lifecycle, reproduction, assistant, console | **verified on host** with linux-sim evidence and simulated targets; browser-checked in Chromium |
| TWIG Exchange: GitHub Gist publish/import | tested against a **mock** of GitHub's API only; never published to GitHub |
| Live Sarvam and Flagsmith | not re-checked in the latest pass |
| Open-source port to QNX | **NOT READY**: none done |
| Video | not recorded; it must be recorded on QNX |

Every defect found and fixed is listed with a status label in
[docs/ENGINEERING_FINDINGS.md](docs/ENGINEERING_FINDINGS.md).

## How this was built

This project was built with AI-assisted development. The author directed
the work: they set the requirements, priorities, category strategy and
acceptance criteria, and reviewed the results. The code, tests and
documents were written in Claude Code (Anthropic's coding agent) sessions,
and every commit in this repository is attributed to Claude.

The git history has not been rewritten. The evidence files record the exact
commit they came from.

<!-- AUTHOR: add here, in your own words, the technical decisions you made
     yourself and what you would defend in a Q&A. Do not let anyone else
     write this part for you. -->

## Documents

| Document | For |
|---|---|
| [docs/HACKATHON_EVIDENCE.md](docs/HACKATHON_EVIDENCE.md) | each claim, with its evidence and what is not claimed |
| [docs/EXCHANGE.md](docs/EXCHANGE.md) | TWIG Exchange: capsule format, trust model, threat model, sharing, assistant |
| [docs/codelab.md](docs/codelab.md) | tutorial: add guarded experiments to your own QNX loop |
| [docs/QNX_TARGET_VERIFICATION.md](docs/QNX_TARGET_VERIFICATION.md) | the checklist for the first QNX run (BLOCKED) |
| [docs/STATISTICAL_VALIDATION.md](docs/STATISTICAL_VALIDATION.md) | guardrail and analyser validation, with assumptions |
| [docs/ENGINEERING_FINDINGS.md](docs/ENGINEERING_FINDINGS.md) | defects found, fixes, status labels |
| [docs/TEST_MATRIX.md](docs/TEST_MATRIX.md) | what each test proves, and what it does not |
| [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md) | threat model |
| [docs/DEMO_SCENARIOS.md](docs/DEMO_SCENARIOS.md) | scenarios A–K |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/HOST_TOOLS.md](docs/HOST_TOOLS.md) | design and repository map; host tool reference |
| [docs/demo-script.md](docs/demo-script.md) | the video script |

## Licence

Apache-2.0.
