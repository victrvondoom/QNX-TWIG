# QNX-Twig

[![ci](https://github.com/victrvondoom/QNX-TWIG/actions/workflows/ci.yml/badge.svg)](https://github.com/victrvondoom/QNX-TWIG/actions/workflows/ci.yml)
&nbsp;**Judge it in one command:** [`scripts/judge.sh`](#judge-it-yourself-three-ways-in)
&nbsp;·&nbsp;[live console](#judge-it-yourself-three-ways-in)
&nbsp;·&nbsp;[Docker, any OS](#judge-it-yourself-three-ways-in)
&nbsp;·&nbsp;[screenshots](docs/SCREENSHOTS.md)

**A new control law is pushed into a running battery-thermal ECU loop on
QNX 8.0. It blows its deadline. The QNX target itself takes it back out, at
the loop's own priority, with no host, network or AI in the loop, and a
hash-chained ledger proves every step.** That is TWIG: live, guarded A/B
experiments for real-time QNX software.

### The 60-second story (scenario H, on QNX 8.0)

| | What happens | Proof from the QNX run |
|---|---|---|
| 1 | A live real-time workload: `ecu_thermal`, a 100 Hz SCHED_FIFO battery-thermal loop, 2 ms budget per cycle | [`H/events.jsonl`](docs/evidence/qnx/twigbench-qnx-x86_64-qemu/H/events.jsonl): 53 telemetry windows |
| 2 | Two configurations: the PID law in service, an MPC law under test, switched only at cycle boundaries | `exp_start` (seq 11): `pid` vs `mpc`, 8 randomised blocks |
| 3 | The MPC law is unsafe: its horizon overruns the budget | `rollback` (seq 21–22): `mpc_horizon` 12 876, first deadline miss |
| 4 | **The target detects it**: twigd handles the breach pulse at the loop's priority (pulse priority inheritance) | `detect_us` **73**, `handler_prio` **40** = the ECU's own priority |
| 5 | **The target rolls back with no host command** and latches the bad value | 0 host commands between start and rollback; PID running again **6.7 ms** after the miss, inside one 10 ms period; a retry is refused |
| 6 | **Independent proof**: anyone re-verifies the ledger and recomputes the verdict | hash chain intact and anchored; [scenario H: PASS](docs/evidence/qnx/twigbench-qnx-x86_64-qemu/summary.md#h-automatic-rollback-with-no-host-in-the-loop--pass) |
| 7 | **Why did it miss?** A QNX kernel trace, with TWIG's markers in it, names the culprit | scenario T: `twigload`, priority 60, ran **3.02 ms** of the 4.31 ms cycle while the loop (priority 40) was ready; the rollback markers match their ledger lines. [Evidence](docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T/) |

Run on QNX 8.0 in a QEMU/KVM virtual machine (not a hardware board, so the
timings are indicative). Reproduce it with `python3 -m twig bench run H
--target root@<qnx-ip>`, or every claim at once with
[`scripts/judge.sh`](#judge-it-yourself-three-ways-in).

**What it adds around that core:** A/B verdicts with valid statistics (paired
switchback blocks, always-valid p-values, p99 non-inferiority), sender
authorisation with `ConnectClientInfo()`, an AI planner whose proposals the
target accepts or refuses like anyone else's, and **TWIG Exchange**: an
experiment shared as one file that carries its own on-target evidence, so a
colleague can check it and reproduce it under their own guardrail.

> **Evidence status, read this first.** The target code builds with `qcc`
> (QNX SDP 8.0.6) for **x86_64 and aarch64le**, 0 warnings each. The demo has
> run on **QNX 8.0 virtual machines**: x86_64 under QEMU/KVM and aarch64le
> under QEMU with an emulated ARM CPU. On both, the guardrail rejected the
> unsafe treatment on the target, every rollback ran at the loop's priority
> (50) through pulse priority inheritance, and the scorecard reads 15 PASS,
> 0 FAIL, 0 BLOCKED. Scenarios A–K on the x86_64 VM: **11 PASS, 0 FAIL,
> 1 INCONCLUSIVE**, and scenario T, the kernel-trace root cause of a miss:
> **PASS** ([scenario page](docs/DEMO_SCENARIOS.md)). All of it is
> committed in [`docs/evidence/qnx/`](docs/evidence/qnx/). These are virtual
> machines, **not hardware boards**: timings are indicative on x86_64 and
> meaningless on the emulated ARM.
>
> Every other number in this repository comes from the **Linux simulation
> build** (`linux-sim`, the real target C code over an emulation of QNX
> message passing) or from **Monte-Carlo simulation**, and is labelled
> SIMULATION.

<table><tr>
<td width="50%"><a href="docs/SCREENSHOTS.md"><img src="docs/screenshots/02-landing-loop.jpg" alt="The public landing page walking through the experiment procedure in swimlanes: agents, a person, the target and the statistics"></a></td>
<td width="50%"><a href="docs/SCREENSHOTS.md"><img src="docs/screenshots/06-experiment-awaits-approval.jpg" alt="An experiment the planner proposed, stopped at the approval step: nothing touches the target until a person approves"></a></td>
</tr><tr>
<td><sub>The landing page reads the engine's real procedures and shows, step by step, who holds control.</sub></td>
<td><sub>Inside the console: the AI proposed an experiment; nothing reaches the target until a person approves. (Simulated target.)</sub></td>
</tr></table>

## Judge it yourself: three ways in

Every claim in this README can be checked by running it. Pick one:

| | Command | What you get |
|---|---|---|
| **1. The scorecard** (about 2 min, Linux with gcc and Python 3.10+) | `scripts/judge.sh` | Builds the target code from clean with `-Werror`, runs the C tests and the host suite, produces the evidence package, re-verifies its hash-chained ledger, **edits one number in a copy to show the edit is detected**, reads the guardrail's rollbacks and verdicts, tries three capsule forgeries, and drives the console in a headless browser if Playwright is installed. Writes [`results/judge/SCORECARD.md`](#judge-it-yourself-three-ways-in): each claim marked PASS, FAIL, SKIPPED or BLOCKED, next to the file that proves it. |
| **2. The live console** (1 min) | `scripts/console-demo.sh` | Opens <http://localhost:8765/> against one simulated target, prints three sign-in tokens (approver, operator, viewer), and leaves **a real experiment the AI planned waiting for your approval**. Sign in as the approver, read the plan, approve or reject it, then watch the verdict arrive. Nothing is approved for you. |
| **3. Any OS, with Docker** | `docker build -t twig .`<br>`docker run --rm twig`<br>`docker run --rm -it -p 127.0.0.1:8765:8765 twig console` | The same scorecard and the same console, on Windows, macOS or Linux. Add `-v "$PWD/results:/twig/results"` to keep the scorecard. The image has no browser, so that one row is SKIPPED there; CI runs it on every push. |

What `scripts/judge.sh` printed on a Linux x86_64 machine while this README
was written (your run writes its own scorecard, with its own timings, hashes
and file paths):

```
✔ PASS    Target builds with -Werror (twigd, twigctl, sensorfuse, twigbench)
           clean build in 1s, exit 0, 0 warnings
✔ PASS    C unit tests and EVT golden vectors pass
           exit 0: EVT golden vectors 5 cases, fails 0; unit_test ok, fails 0
✔ PASS    Host test suite passes (agents, gateway, workflow, exchange, pages)
           45s: 206 passed in 44.65s
✔ PASS    Evidence package is produced (linux-sim)
           22s -> results/evidence-linux-sim-<stamp>
✔ PASS    The target's ledger is an intact hash chain, ending at the head twigd reported
           5085 events, 1 chain, anchored=True, head d17a3120b050913a…
✔ PASS    Re-verified here, independently of the demo
           twig.ledger.verify: ok=True, 5085 events, head matches
✔ PASS    Editing one number in the ledger is detected
           line 2543: t 823572237560 -> 823572237561: verify ok=False (hash mismatch: line edited, inserted, reordered, or a predecessor removed)
✔ PASS    On-target rollback: the guardrail puts the safe variant back every time
           50/50 rollbacks succeeded, 0 failed
✔ PASS    A treatment that blows the deadline is rejected by the guardrail, not by an agent
           guard-pf verdict: REJECT_TREATMENT_GUARDRAIL
✔ PASS    The tripped treatment stays latched: the target refuses to run it again
           twigctl answered ok=False: treatment previously tripped the guardrail (twigctl clear filter)
✔ PASS    Paired switchback blocks give a verdict from the ledger
           ab-kalman verdict: BETTER_BUT_LATENCY_UNPROVEN (better metric, but p99 latency not proven on a simulation: the honest answer)
✔ PASS    The package labels itself a SIMULATION, not QNX evidence
           NOTE=SIMULATION: Linux emulation of QNX IPC (target/sim). Not QNX evidence.
✔ PASS    A capsule verifies anywhere: digest, hash chain, verdict recomputed from its evidence
           1s, exit 0
✔ PASS    Forgeries are refused: edited verdict, resealed digest, simulation relabelled as QNX
           3/3 refused: verdict edited; verdict edited AND digest resealed; simulation relabelled as QNX
✔ PASS    Landing, sign-in gate, approvals, Cast, Exchange, contrast, phone layout in a browser
           23s: UI CHECK PASSED, screenshots in results/judge/browser
■ BLOCKED The same demo, built with qcc, runs on a QNX 8.0 target
           needs the licensed QNX SDP 8.0 (qcc) and a QNX board or VM; not run yet, so nothing here is QNX evidence

15 PASS  0 FAIL  0 SKIPPED  1 BLOCKED   (92 s, Linux x86_64)
```

That sample is the linux-sim run, where the QNX row is BLOCKED. On a machine
with the QNX SDP 8.0 and a board or VM, `source ~/qnx800/qnxsdp-env.sh &&
TARGET=root@<board-ip> scripts/judge.sh` builds with `qcc`, runs the same demo
on the target, and turns that row PASS only if the evidence package says
`platform=qnx`. That has been done once, on QNX 8.0 in a QEMU/KVM virtual
machine: **15 PASS, 0 FAIL, 0 BLOCKED** (browser row skipped), committed with
its evidence in [`docs/evidence/qnx/`](docs/evidence/qnx/).

---

## For judges: where to look

| | |
|---|---|
| **What it is** | A supervisor (`twigd`) and a client library (`libtwig`) for QNX 8.0. They run A/B experiments *inside* a running SCHED_FIFO control loop, and roll back a variant **on the target** when it threatens the loop's deadline. A host workbench, **TwigBench**, builds, deploys, runs and judges those experiments from the hash-chained evidence ledger the target writes. |
| **Category** | **Developer Tooling & Host Tools** (primary). Bonus target: **Best Use of QNX-Specific Technologies**. Not entered: Robotics & Medical, Low-level Software. |
| **What is new** | Feature flags that change only at a cycle boundary. Switchback experiments driven by a QNX timer pulse. A guardrail designed to run at the real-time loop's own priority through pulse priority inheritance (on QNX 8.0 the rollback ran at priority 50: [evidence](docs/evidence/qnx/)). A predictive tail-risk early warning that can act before the first missed deadline. A hash-chained, host-anchored evidence ledger. |
| **New: TWIG Exchange** | Share an experiment as an **evidence-carrying capsule**. It carries a selectively disclosed slice of the target's hash-chained ledger, so the recipient recomputes the verdict and reads where it ran (QNX or simulation) from the evidence, not from the sender's word. Edited numbers, resealed forgeries and simulations relabelled as QNX are refused. Someone else's result never becomes local evidence: reproducing it is a normal run that waits for an approver and the recipient's own guardrail. File or GitHub Gist transport; a voice or typed assistant in English, Hindi and Tamil. [Details below](#twig-exchange-share-an-experiment-with-its-evidence). |
| **What is shown in the simulation** | In the Linux simulation build, the full demo runs end to end: an EMA vs Kalman experiment gives a statistical verdict, and an unsafe treatment is rolled back by the target and latched. The ledger verifies. The scenarios pass 12/12 on linux-sim, the host has 229 tests, and CI is green. |
| **What is shown on QNX** | Built with `qcc` (0 warnings) and run on **QNX 8.0 in a QEMU/KVM virtual machine**: the unsafe treatment is rejected by the target's guardrail and latched, 50/50 timed rollbacks succeed, every rollback runs at the application's own priority through pulse priority inheritance (50 in the demo, 40 in scenario H), timing comes from `ClockCycles()`, and the ledgers verify. The same demo, built for **ARM** (`aarch64le`, 0 warnings), passes the same checks on an emulated ARM QNX VM ([evidence](docs/evidence/qnx/demo-qnx-aarch64le-qemu/)). Scenarios A–K: **11 PASS, 0 FAIL, 1 INCONCLUSIVE** (K after a re-run), including another user's commands refused through `ConnectClientInfo()`. [`docs/evidence/qnx/`](docs/evidence/qnx/) |
| **What is not shown** | QNX on **hardware** (the QNX runs are on virtual machines, so their timings are indicative only; the ARM one is emulated, so its timings mean nothing for hardware). A real GitHub Gist publish: that transport is tested against a mock only. |
| **Check everything in one command** | `scripts/judge.sh` writes `results/judge/SCORECARD.md`: every claim, PASS / FAIL / SKIPPED / BLOCKED, next to its evidence. [Three ways in](#judge-it-yourself-three-ways-in), including Docker on any OS. |
| **Ask why a deadline missed (QNX)** | `python3 -m twig bench run T --target root@<qnx-ip>` records a QNX kernel trace (`tracelogger`) around a miss; `python3 -m twig why trace.txt --events events.jsonl` names the threads that ran on the loop's CPU instead of the loop, with their priority and time, tied to the ledger line of the rollback. **On QNX 8.0 (VM) it named `twigload`, priority 60, running 3.02 ms of the 4.31 ms missed cycle while the loop (priority 40) was ready; an independent count agrees.** [evidence](docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T/) · [docs/KERNEL_TRACE.md](docs/KERNEL_TRACE.md) |
| **Gate your own pipeline** | `python3 -m twig gate <evidence-dir> --require-platform qnx --sarif gate.sarif`, or the GitHub Action in [`action.yml`](action.yml): re-verifies the ledger, reads the platform from it (a simulation never passes as QNX), recomputes every verdict, applies a policy; exit 0 / 1 / 2, SARIF and JUnit. [docs/CI_GATE.md](docs/CI_GATE.md) |
| **Check the evidence package (5 min, Linux)** | `scripts/evidence.sh`, then open `results/evidence-linux-sim-*/report.html` |
| **Use the console (1 min)** | `scripts/console-demo.sh`: sign in with a printed token; an experiment is waiting for your approval |
| **Check Exchange yourself (1 min, Linux)** | `scripts/exchange-demo.sh`: two people share a capsule, and three forgeries are refused |
| **Committed QNX runs** | [`docs/evidence/qnx/`](docs/evidence/qnx/): the evidence packages fetched back from QNX 8.0 (x86_64 under QEMU/KVM, aarch64le under emulated QEMU), their scorecards, and scenarios A–K |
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

On QNX, the same run adds what the simulation cannot show. In the committed
run on QNX 8.0 in a QEMU/KVM virtual machine ([files](docs/evidence/qnx/)):
- every `rollback` event's `handler_prio` is **50**, the loop's priority,
  through pulse priority inheritance (on linux-sim it is 0);
- the timings come from `ClockCycles()` (3.41 GHz): safe-point overhead p50
  21 ns, MsgSend round trip p50 1.9 µs, 50/50 timed rollbacks (p50 1.6 ms);
- `guard-pf` is **REJECT_TREATMENT_GUARDRAIL** and then refused; `ab-kalman`
  is **BETTER_BUT_LATENCY_UNPROVEN** (metric −65 %, p = 0.002, but p99 latency
  not proven within the margin);
- `pidin info` is real.

These are the timings of a virtual machine, not of a board.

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
`scripts/judge.sh` runs all of the below and writes a scorecard
([above](#judge-it-yourself-three-ways-in)); one at a time:

```bash
scripts/evidence.sh
```

This runs the full demo and evidence package, as SIMULATION. For the rest:
- `make -C target PLATFORM=linux-sim check` runs the C unit tests;
- `python3 -m pytest -q host/tests` runs the 229 host tests;
- `cd host && python3 -m twig bench run all --platform linux-sim` runs
  scenarios A–K;
- `scripts/exchange-demo.sh` runs the TWIG Exchange walkthrough (about a
  minute).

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

**The problem it solves.** Real-time results travel badly. "Kalman was 50 %
better on my rig" arrives as a screenshot or a spreadsheet row. The recipient
cannot tell whether the numbers were edited, whether the verdict follows from
the data, whether it ran on QNX or in a simulation, or whether it would hold
on their own system.

**What Exchange does.** An experiment leaves the machine as a **capsule**:
one JSON file that carries the evidence, not just the result. It holds a
*selectively disclosed slice* of the hash-chained ledger that twigd wrote on
the target: about 50 of 5,000 lines in the demo, with raw telemetry left out
by default. The recipient's installation then:

| Checks | How | Refuses |
|---|---|---|
| the file is unchanged | SHA-256 over canonical JSON; the capsule id derives from it | any edit after sealing |
| the evidence is consistent | recomputes the hash chain from its root to the head, with sequence numbers | an edited, dropped or reordered ledger line |
| the verdict follows from it | re-runs the same statistics on the disclosed events | a rewritten verdict, even with the digest resealed |
| where it ran | reads `qnx` or `linux-sim` from the ledger itself | a simulation relabelled as QNX |
| one history per ledger | indexes disclosed lines by position | two conflicting capsules cut from one ledger |

**Safety authority stays local.**
- Someone else's capsule never becomes local evidence. It cannot feed a
  rollout gate, and it cannot carry trust or permissions.
- Trust is decided on the recipient's installation:
  IMPORTED → INSPECTED → COMPATIBILITY_CHECKED → REPRODUCED → LOCALLY_VALIDATED.
- **Reproducing** a capsule creates an ordinary run. It waits for a human
  approver, and twigd's admission control and guardrail decide on the target.
- Nothing in a capsule is ever executed. Nothing starts, changes a flag,
  clears a latch or deploys on its own.

**Honest about what is not proven.**
- A capsule shows that its evidence is *consistent*, not who produced it.
  There are no signatures yet.
- The only identity signal is the transport's: GitHub reports the gist
  owner's account.
- Only a local reproduction shows that a result holds on your system. The
  console answers these questions separately.

### Try it (1 minute, Linux, no QNX, no network)

```bash
scripts/exchange-demo.sh
```

Two people, each with their own installation, share the committed linux-sim
experiment, and three forgeries are tried. Abridged real output:

```
3. anyone: verify it without importing (digest, hash chain, verdict recomputed from the evidence)
  ok=True  integrity=ok  chain=verified  recomputed=match  ran on=linux_sim
4. bob: import it on his own installation, then ask what it says
  state: IMPORTED
  ... Verdict: SHIP_TREATMENT. Platform per the ledger: SIMULATION ... not QNX.
  This is someone else's result: it is not local evidence until you reproduce it.
5. three forgeries, all refused
  REFUSED (verdict edited): integrity digest does not match the content ...
  REFUSED (verdict edited AND digest resealed): statistical_result.verdict disagrees with a
          recomputation from the evidence (claimed KEEP_CONTROL, recomputed SHIP_TREATMENT)
  REFUSED (simulation relabelled as QNX): capsule says source 'qnx_target' but its ledger says 'linux_sim'
```

The script ends by printing the two commands that open the recipient's
console. There you can check compatibility and press **Reproduce**: the run
stops at the approval card.

### What else is there

| | |
|---|---|
| **Three pages** (`python3 -m twig serve`) | `/` is a public landing page: what TWIG does, this server's health, and **Walk the loop**, swimlanes of the procedures the engine really runs (read from `/api/procedures`), showing at each step whether an agent, a person, the target or the statistics hold control. `/login` is sign-in on its own: the server checks the token before the browser keeps it, and you return to the view you asked for. `/console` is the dashboard; without a token the server accepts, it sends you to sign in. Each console view has its own address (`#/cast`, `#/run/ID`). |
| **Console** (`/console`, then **Exchange**) | a dashboard; share with a preview of exactly what leaves the machine; import by file, paste or gist link; a capsule page with a trust ladder and the separate questions; compatibility with a reproduction checklist; a comparison that says when two results are *not* comparable, and why |
| **Cast, palette, contrast** | **Cast** draws every character the journal recorded (people, the nine AI agents, the engine, the target, tooling) and the handoffs between them, with a live spark per real event, a replay of any run's recorded events, and a balance that sets AI actions against people's decisions, calls that reached the target and statistics verdicts. **Ctrl/⌘K** jumps to any view, run, capsule or replay (it navigates and asks; it never approves or starts anything on a target). **Contrast** switches to a black-and-white high-contrast theme and follows the system setting until you choose. [Screenshots of every dashboard](docs/SCREENSHOTS.md). |
| **Assistant** (voice or typed; English, Hindi, Tamil) | share, publish, import, search, explain, compare, reproduce. Anything consequential is previewed and runs only after the same person says yes; the pending action is single-use and expires. Reproduction still waits for an approver. It uses the console's single browser voice stack, and listens only while the microphone button is on. |
| **Sharing** | a file, always. A GitHub Gist link with `TWIG_GITHUB_TOKEN`: you choose `unlisted` (a secret gist, which is **not private**: anyone with the link can read it) or `public` each time, and a publish counts only after a read-back matches. Imports reach only GitHub's gist hosts over HTTPS. |
| **Privacy** | paths, IPs, `user@host`, host and user names, and tokens are scrubbed from free text; a ledger line with sensitive content is withheld, not edited, and the chain still verifies; raw telemetry is opt-in |
| **CLI** | `python3 -m twig exchange preview, create, verify, import, list, inspect, explain, search, compare, compat, reproduce, publish` |

### Status

| | |
|---|---|
| Capsules, import, trust lifecycle, reproduction, assistant | **verified on host**: 115 tests, using linux-sim evidence and simulated targets |
| Console | **browser-checked** in headless Chromium (`scripts/ui-exchange-check.sh`, CI job `exchange-ui`); speech input in that check is scripted |
| `scripts/exchange-demo.sh` | runs in CI on every push |
| GitHub Gist transport | tested against a **mock** of GitHub's API only; nothing has been published to GitHub |
| A capsule from a QNX target | **not yet made**: the QNX evidence package exists ([`docs/evidence/qnx/`](docs/evidence/qnx/)), but no capsule has been made from it |

Capsule format, trust model, threat model and limits: [docs/EXCHANGE.md](docs/EXCHANGE.md).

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
| Target C builds with `qcc` | **verified on QNX SDP 8.0.6** for x86_64 and aarch64le (0 warnings each); the aarch64le build ran the demo on an emulated ARM QNX VM ([`docs/evidence/qnx/demo-qnx-aarch64le-qemu/`](docs/evidence/qnx/demo-qnx-aarch64le-qemu/)) |
| Demo and evidence package | **verified on QNX 8.0 virtual machines**, x86_64 (QEMU/KVM) and aarch64le (emulated ARM) ([`docs/evidence/qnx/`](docs/evidence/qnx/)), not on hardware; also verified on linux-sim |
| Scenarios A–K | **on QNX 8.0 (VM): 11 PASS, 0 FAIL, 1 INCONCLUSIVE** (`docs/evidence/qnx/twigbench-qnx-x86_64-qemu/`): E's heavy tail stayed inside the miss budget; K could not switch uid on QNX in the full run and passed when re-run after the fix (`docs/evidence/qnx/twigbench-qnx-x86_64-qemu-K-rerun/`). **12/12 PASS on linux-sim** in the committed run (`docs/evidence/sim/twigbench-linux-sim/`). On shared CI runners K is INCONCLUSIVE (switching uid needs root) and D can be (no real-time preemption, so the interference may cause no misses); that job reports but does not gate |
| Scenario T (kernel-trace root cause) | **on QNX 8.0 (VM): PASS**, re-judged on the host after a parser fix (FAIL as run: the real `USREVENT` line format was not recognised); `twig why` named `twigload` (priority 60, 3.02 ms of the 4.31 ms missed cycle), confirmed by an independent count (`docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T/`). INCONCLUSIVE on linux-sim by design |
| Guardrail and analyser statistics | validated by Monte-Carlo against ground truth (SIMULATION) |
| Host tests | 229/229 pass (114 core tests, including 10 for the CI gate, 13 for the kernel-trace parser, 5 for the Cast, 2 for the pages and 1 that keeps these counts true, plus 115 Exchange tests), with resource warnings as errors |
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
| [docs/QNX_TARGET_VERIFICATION.md](docs/QNX_TARGET_VERIFICATION.md) | the QNX checklist and its result log (first run: QNX 8.0 in a VM) |
| [docs/STATISTICAL_VALIDATION.md](docs/STATISTICAL_VALIDATION.md) | guardrail and analyser validation, with assumptions |
| [docs/ENGINEERING_FINDINGS.md](docs/ENGINEERING_FINDINGS.md) | defects found, fixes, status labels |
| [docs/TEST_MATRIX.md](docs/TEST_MATRIX.md) | what each test proves, and what it does not |
| [docs/SCREENSHOTS.md](docs/SCREENSHOTS.md) | every console dashboard, captured from real runs against the simulated target (`scripts/screenshots.sh`) |
| [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md) | threat model |
| [docs/DEMO_SCENARIOS.md](docs/DEMO_SCENARIOS.md) | scenarios A–K |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/HOST_TOOLS.md](docs/HOST_TOOLS.md) | design and repository map; host tool reference |
| [docs/demo-script.md](docs/demo-script.md) | the video script |

## Licence

Apache-2.0.
