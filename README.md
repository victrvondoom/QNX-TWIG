# QNX-Twig

**Live, guarded A/B experiments for QNX 8.0 real-time loops, and TwigBench,
the host workbench that proves they are safe.**

> **Evidence status.** Nothing has been compiled with `qcc` or run on QNX
> yet: that needs the QNX SDP 8.0 licence and a target. Every result in this
> repository comes from the Linux simulation build (`PLATFORM=linux-sim`,
> which runs the real target code over an emulation of QNX message passing)
> or from Monte-Carlo simulation, and is labelled that way. See
> [docs/QNX_TARGET_VERIFICATION.md](docs/QNX_TARGET_VERIFICATION.md).

Picking between two versions of a real-time component (an EMA or a Kalman
filter, two scheduling strategies, two codecs) usually means offline
benchmarks and a redeploy, with no measurement on the target. Web-style
feature flags are unsafe inside a control loop: they can flip in the middle
of a cycle, they don't know about deadlines, and a bad variant runs until a
human notices.

QNX-Twig runs the experiment **on the QNX target, inside the running loop**:

1. **Safe-point flags.** The loop calls `twig_cycle_begin()` / `twig_cycle_end()`.
   Flag values change only at a cycle boundary, so a variant never changes
   mid-cycle. When nothing has changed, the per-cycle cost is a single atomic load.
2. **On-target switchback experiments.** `twigd` alternates control and treatment
   in randomised *pairs* of time blocks, driven by a QNX timer pulse. Each
   telemetry window covers one variant only, and washout cycles after every
   switch are excluded from the statistics.
3. **Deadline guardrail with no host in the loop.** When a treatment overruns its
   per-cycle budget, the client sends a breach pulse. By design, `twigd` handles
   it at the *client's* priority (QNX pulse priority inheritance; not yet
   measured on QNX). It rolls the flag back and records the bad value, so it
   can't be re-applied until an operator clears it. The deterministic layer
   cannot be disabled. It rolls back on:
   - ≥ `guard` misses in one window;
   - any miss while a new configuration warms up;
   - ≥ `miss_budget` misses in 64 windows.
4. **Deterministic admission control.** An experiment spec is accepted whole or
   rejected with every reason listed. Flag values must lie inside the schema the
   application declared, and the guardrail can't be turned off. This holds
   whoever sends the spec: a person, a script, or an AI planner.
5. **Fail-safe by construction.** If `twigd` dies or hangs (stale heartbeat or a
   failed pulse), the client falls back to its declared safe defaults:
   no supervisor, no experiment.
6. **Valid statistics.** Analysis runs on per-pair differences between blocks,
   not on autocorrelated cycles. It uses a paired t-test plus an always-valid
   mSPRT p-value, and a p99 latency non-inferiority test. A/A runs on the
   target measure the false-positive rate.

7. **Predictive tail guardrail (pWCET on the target).** `twigd` fits a Gumbel
   extreme-value model to the per-window maximum latency of the running variant
   (measurement-based probabilistic WCET, as in MBPTA). It rolls back when the
   *lower* confidence bound of P(window max > budget) exceeds `tail_risk_ppm`,
   which can be **before the first deadline is missed**. It acts only when its
   model checks pass:
   - runs test;
   - lag-1 autocorrelation;
   - GEV shape ξ ≤ 0.2 (light tail);
   - non-zero variance.

   Otherwise it stands down, and the deterministic layer stays in charge.
   Every `tail` event records the model status.
8. **Tamper-evident evidence.** Every event line carries `seq` and `h`, a SHA-256
   chain over all previous lines. Every twigctl reply carries the current
   `{seq, head}`, and the host anchors it in its own hash-chained journal.
   `python3 -m twig verify events.jsonl --device D` detects edited, inserted,
   reordered or deleted events, and a log cut or rewritten after the host saw it.
9. **Sender authorisation.** State-changing commands are accepted only from
   root, twigd's uid, or the `-G` group, checked with `ConnectClientInfo()` on
   the sender's connection.

### What the simulations show (not QNX measurements)

| Question | Result | Source |
|---|---|---|
| Safe variant rolled back? | 0/400 runs (95 % CI 0–0.95 %) | [STATISTICAL_VALIDATION.md](docs/STATISTICAL_VALIDATION.md) |
| Risky variant (true risk 2.3e-3 per window) caught? | 391/400 runs; 329 of them before any deadline miss | same |
| Cost near the threshold | a variant at a third of the risk threshold is rolled back in 34/400 runs (8.5 %) at the default k = 1; k = 2 lowers that to 3/400 but catches only 158/400 risky runs | same |
| Heavy tail (Pareto α = 3) | caught in 206/400 runs within 300 windows: **the main known limitation** | same |
| A/A false-positive rate of the analyser | ≤ 5 % (within CI) for symmetric, skewed-block and drifting A/A cases | same |
| Scenarios A–K (simulated vehicle ECU) | 12/12 PASS on linux-sim | [docs/DEMO_SCENARIOS.md](docs/DEMO_SCENARIOS.md) |

## Status, stated plainly

| Item | State |
|---|---|
| Target code (`target/`) | Written against QNX SDP 8.0 APIs. **Not yet compiled with `qcc`** (needs the licence). It builds `-Werror`-clean with gcc and clang for the Linux simulation, and its tests pass there under ASan/UBSan. |
| TwigBench (`host/twig/bench.py`) | `doctor`, `build`, `run` (local simulation or a QNX target over ssh), `report`, `compare`; 12 scenarios with pass/fail criteria read from the target's own ledger. |
| Host tooling (`host/`) | Standard library only; 82 tests pass (`python3 -m pytest host/tests`). Sarvam and Flagsmith integrations exist but were not re-checked against the live APIs in this pass. |
| QNX numbers | **None are claimed.** They come from `twig bench run all --target root@<qnx>`, with provenance (git commit, binary SHA-256). |
| Findings and fixes | [docs/ENGINEERING_FINDINGS.md](docs/ENGINEERING_FINDINGS.md), each with a status label |

## Try it without QNX (Linux simulation)

```bash
make -C target PLATFORM=linux-sim
```

```bash
make -C target PLATFORM=linux-sim check
```

```bash
cd host && python3 -m twig bench run all --platform linux-sim
```

```bash
python3 -m pytest -q host/tests
```

Every result says `platform: "linux-sim"`. The simulation runs the real
twigd/libtwig code, but it has no priority inheritance, uses the Linux
scheduler and times with `CLOCK_MONOTONIC`, so its timings say nothing about
QNX.

## Host tooling

```bash
cd host && python3 -m twig --target root@<qnx> flags
```

| Command | What it does |
|---|---|
| `plan "is kalman better? kill it fast if it overruns"` | An LLM (Sarvam by default) reads the live flag catalog and the QNX knowledge notes and proposes a spec. **twigd validates it on the target**; on rejection the planner gets every reason and revises. `--rules` plans offline; `--start` runs it. |
| `ask "how do I notify a server without blocking?"` | Q&A grounded in `host/kb/` (curated QNX 8.0 notes, each linked to its QNX docs page). Citations to notes that were not retrieved are flagged. If no LLM is reachable, it returns the retrieved notes. |
| `flagsmith-sync --identity car-17` | Pulls the device's Flagsmith values (`qnx_<flag>` features, segments and percentage splits included) and asks twigd to apply them. twigd refuses anything outside the schema or latched; `--report-refusals` writes refusals back as identity traits so a segment can exclude that device. |
| `analyze events.jsonl --follow` | Live verdicts with always-valid p-values. |
| `report events.jsonl -o report.html [--explain]` | Self-contained HTML dashboard (light and dark mode, hover tooltips, tables). `--explain` adds an LLM narrative that may not change the statistical verdict. |
| `set / config / start / abort / clear / status / fetch` | Thin wrappers over on-target `twigctl`. |

Credentials: `SARVAM_API_KEY` (or `TWIG_LLM_URL` + `TWIG_LLM_KEY` for any
OpenAI-compatible endpoint), `FLAGSMITH_ENVIRONMENT_KEY`.

The rule throughout: **AI proposes, the QNX target decides, statistics judge.**

## Unified console: intent → plan → approve → execute → verify → learn

```bash
cd host
python3 -m twig user add ana --role approver        # prints a token once
TWIG_FLEET=fleet.json python3 -m twig serve          # http://127.0.0.1:8765
python3 -m twig serve --sim 3                        # no hardware: 3 SIMULATED targets
```

Type or speak (English, हिन्दी, தமிழ்): *"is kalman better than ema?"*, *"why was
filter rolled back on car-17?"*, *"roll out filter=kalman"*, *"show live status"*.
Each intent becomes a durable workflow of specialist agents. Every tool call
goes through one policy gateway (signed run-scoped grants, approvals for
anything that touches a target, schema checks, budgets, redaction,
injection flags, kill switch). Results land in a bi-temporal knowledge graph
with provenance. The view is generated from validated components, and every
event is in a hash-chained journal. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
for the design, the known duplication and what was deliberately not built, and
[docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md) for the threat model.

| CLI | |
|---|---|
| `do "INTENT" --as ana [--wait]`, `runs`, `run ID`, `approve ID --as ana`, `cancel`, `resume` | workflows from the terminal |
| `eval all`, `eval --ablate quality`, `eval capture RUN` | intent 14/14, planner 6/6, workflow 7/7 (simulated targets); removing the data-quality step drops workflow to 0.71 |
| `trace RUN --otlp f.json`, `journal verify`, `kg query car-17`, `kg history ...`, `caps`, `kill on` | observability, memory, governance |
| `mcp` with `TWIG_TARGET` set | MCP tools via the gateway; `twig_intent` runs wait for a human |

## Fleet operations: memory, AI SRE, flag debt, gated rollout, MCP

The host side turns single-target experiments into fleet operations. Every
step stays behind twigd: the host proposes, each QNX target decides.

| Command | What it does |
|---|---|
| `memory remember events.jsonl --device car-17` | Learns each experiment's verdict into a local knowledge graph (`~/.twig/memory.json`). Each fact cites the ledger head of the log it came from. A log that fails the hash chain is refused. |
| `memory recall [KEY]`, `decision KEY VALUE`, `improve`, `forget`, `graph` | `decision` gives a fleet verdict for flag=value: `PROVEN`, `BLOCKED` (any guardrail trip vetoes), `CONFLICTING` or `UNPROVEN`. `improve` supersedes stale results and lists devices that disagree. `forget` removes facts by id, flag or device. The LLM planner reads this memory, so it does not re-test settled questions. |
| `incident events.jsonl [--narrate --lang Tamil]` | AI SRE. Rules turn the log into incidents: predictive or reactive rollbacks (with the tail-model numbers), baseline breaches, telemetry loss, client crashes, twigd restarts, and tampered evidence. Each comes with a root cause, the evidence line numbers and next actions. The optional LLM narration can be in any language; line or note citations that the rules did not produce are flagged. |
| `debt --src target/` | Flag-debt worklist built from the C sources, the live catalog and memory: proven variants not yet rolled out, losing variants (with the `file:line` of their code paths), proven flags to hard-code, orphaned and never-tested flags. |
| `rollout KEY VALUE --fleet fleet.json` | Progressive rollout (default stages 1 device, 25 %, 100 %). It starts only if memory says `PROVEN` (`--force` overrides, and the override is audited) and needs a person's approval at each stage. Each device's twigd still enforces its guardrail. If any device's value has been rolled back or its app has gone after the soak, every device changed so far is reverted. All decisions go to a hash-chained `rollout-audit.jsonl`. |
| `mcp [--allow-writes]` | Model Context Protocol server on stdio, so Claude Code, IDEs or other agents can use the target. Read tools are always on. `start`/`set`/`abort` are only offered with `--allow-writes` and still go through twigd admission. `clear` (releases a latch) and `rollout` are never offered to an agent. Every call goes to a hash-chained `mcp-audit.jsonl`. |
| `ask` / `report --explain` with `TWIG_LANG=Hindi` | Answers in the chosen language (Sarvam handles Indian languages), with citations unchanged. |

MCP client config (e.g. `.mcp.json`):

```json
{"mcpServers": {"qnx-twig": {"command": "python3", "args": ["-m", "twig", "--target", "root@qnx", "mcp"], "cwd": "host"}}}
```

### Hackathon category

Entered in **Developer Tooling & Host Tools** (TwigBench and the twig host
tools), with **Best Use of QNX-specific Technologies** as the bonus target.
Not entered in Low-level Software or Robotics & Medical. The claims and the
evidence for each are in [docs/HACKATHON_EVIDENCE.md](docs/HACKATHON_EVIDENCE.md).

## Architecture

```
 QNX 8.0 target
 ┌──────────────────────────────────────────────────────────────────────┐
 │  sensorfuse (SCHED_FIFO 50, 500 Hz)            twigd (one thread)     │
 │  ┌───────────────────────────┐   MsgSend      ┌──────────────────────┐│
 │  │ twig_cycle_begin()  ◄─────┼── REGISTER ───►│ name_attach("twig")  ││
 │  │   seqlock read, 1 atomic  │                │ MsgReceive loop      ││
 │  │ filter = twig_get(...)    │  shm "/twig"   │  • admission control ││
 │  │ ... control law ...       │◄── flags (RO) ─│  • switchback exec.  ││
 │  │ twig_cycle_end()          │                │  • guardrail/rollback││
 │  │   ClockCycles() timing    │  shm "/twig.sN"│  • block statistics  ││
 │  │   window ring (RW) ───────┼───────────────►│                      ││
 │  │   MsgSendPulse WINDOW /   │── pulse (prio ►│ timer_create() →     ││
 │  │   BREACH (non-blocking)   │   inherited)   │  10 ms TICK pulse    ││
 │  └───────────────────────────┘                └──────────┬───────────┘│
 │  twigctl ── MsgSend ── SET / VALIDATE / START / ABORT / CLEAR ┘        │
 └──────────────────────────────────────────────────────────┬───────────┘
                                         events.jsonl (ssh/scp)
                                                            ▼
                                  host/twig_analyze.py → verdict + report
```

### QNX-specific technology used

| QNX facility | Where | Why |
|---|---|---|
| `name_attach()` / `name_open()` | `twigd/twigd.c`, `libtwig/twig.c` | Service discovery without a config file |
| `MsgReceive()` / `MsgReply()` / `MsgError()` | `twigd/twigd.c` | One single-writer server, so no locks |
| `MsgSendPulse()` with sender priority | `libtwig/twig.c` `publish()` | Non-blocking telemetry; the guardrail runs at the RT loop's priority |
| `_PULSE_CODE_DISCONNECT` | `twigd/twigd.c` `main()` | Detects a client that died and reclaims its slot |
| `timer_create()` + `SIGEV_PULSE_INIT` | `twigd/twigd.c` `start_tick_timer()` | Block boundaries and heartbeat as pulses into the same loop |
| `ClockCycles()` + `SYSPAGE_ENTRY(qtime)->cycles_per_sec` | `libtwig/twig.c`, `bench/twigbench.c` | Cycle-accurate per-cycle timing |
| `sched_param.sched_curpriority` | `twigd/twigd.c` `handler_prio()` | Records the inherited priority in every rollback event, as evidence |
| `ConnectClientInfo()` | `twigd/twigd.c` `authorized()` | Kernel-reported sender credentials for state-changing commands |
| `ThreadCtl(_NTO_TCTL_RUNMASK)` | `demo/ecu_thermal.c`, `demo/twigload.c` | CPU pinning for the demo and the interference generator |
| POSIX shm + `SCHED_FIFO` + `clock_nanosleep(TIMER_ABSTIME)` | all | Deterministic periodic loop and zero-copy telemetry |

## Build and run (QNX SDP 8.0)

```bash
source ~/qnx800/qnxsdp-env.sh
```

```bash
make -C target ARCH=x86_64
```

```bash
TARGET=root@<qemu-or-board-ip> ARCH=x86_64 scripts/target-run.sh
```

For a QEMU target, create one with QNX's `mkqnximage` (see `mkqnximage --help`
in your SDP; it ships with SDP 8.0). For a Raspberry Pi, use `ARCH=aarch64le`
and the QNX Everywhere starter image.

On the target, by hand:

```bash
./twigd -o /tmp/events.jsonl &
```

```bash
./sensorfuse -p 50 -b 1500 &
```

```bash
./twigctl start filter ema kalman id=ab1 blocks=30 block_ms=500 washout=50 guard=3
```

```bash
./twigctl status
```

## Everything is live

Nothing has to be rebuilt or restarted to change behaviour:

| What | How, at run time |
|---|---|
| Any application flag (variant, tuning knob) | `twigctl set filter kalman`, `twigctl set ema_alpha 300`, `twigctl set kf_q 80` |
| Guardrail threshold | `twigctl config guard_misses 4` (also per experiment: `guard=`) |
| Warm-up guard and miss budget | `twigctl config warmup_guard 1`, `twigctl config miss_budget 3` (both ≥ 1: cannot be turned off) |
| Who may change state | `twigd -G <gid>` adds a group besides root and twigd's own uid |
| Predictive guardrail | `twigctl config tail_risk_ppm 500`, `tail_k_milli 1500`, `tail_min_windows 16` (`tail_risk_ppm 0` turns prediction off; the miss guardrail stays) |
| twigd heartbeat/scheduler tick | `twigctl config tick_ms 5` (the client's staleness limit and the block-report grace follow it automatically) |
| Experiments | `twigctl start/validate/abort/clear`, with id, blocks, block_ms, washout, guard and seed |
| Live event stream | `twigctl watch` or `twigctl watch rollback block` |
| Live verdict | `python3 host/twig_analyze.py events.jsonl --follow` shows an always-valid p-value and says when it is safe to stop early |
| Statistics policy | `--alpha 0.01 --margin 0.05` |
| Demo scenario | `sensorfuse -n <noise m> -o <outlier prob> -P <period us> -b <budget us>` |
| Benchmark shape | `twigbench -P <period us> -B <budget us> -X <overrun us> -w <window>` |
| Evidence suite | any `TWIG_*` variable, e.g. `TWIG_AA_RUNS=30 TWIG_PRIO=60 scripts/target-run.sh` |

Fixed-size tables (16 flags, 8 clients, 200 blocks) are compile-time on purpose: shared memory and real-time paths must not allocate.

## Evidence

**Simulation evidence (committed):** `docs/evidence/sim/`. It contains the
TwigBench run of scenarios A–K on linux-sim with raw ledgers, the guardrail
studies and the analyser calibration. It is labelled SIMULATION everywhere.

**QNX evidence:** none yet. Two ways to produce it:
- `cd host && python3 -m twig bench run all --target root@<qnx>` (scenarios A–K);
- the original suite below.

`scripts/target-run.sh` runs `scripts/on-target.sh` on the target and copies
back `twigbench.json`, `events.jsonl`, `uname.txt`, `pidin-info.txt`,
`provenance.txt`, and `report.md` (written by the analyser).

| Claim | Measured by | Pass criterion | Result |
|---|---|---|---|
| Safe-point overhead per cycle | `twigbench` overhead (200k cycles, `ClockCycles`) | p99 below 1 % of a 1 ms period | *pending QNX run* |
| Control-plane round trip | `twigbench` MsgSend STATUS ×10k | reported | *pending* |
| Rollback without host | `twigbench` rollback ×50, 1 kHz loop, 2× budget overrun | 50/50 recovered, max ≤ guard + 2 cycles | *pending* |
| Rollback in a real experiment | `rollback_applied.latency_us` for `guard-pf` | trip recorded, experiment aborted, value latched | *pending* |
| Statistical calibration | 10 on-target A/A experiments (`gate` under EMA) | false positives consistent with α = 0.05 | *pending* |
| Detects a real improvement | `ab-kalman` | `SHIP_TREATMENT` | *pending* |
| Unsafe specs refused | `twigctl validate ... blocks=3 block_ms=10 guard=0` | rejected, all reasons listed | *pending* |
| Fail-safe on supervisor loss | kill `twigd` during the Kalman run | client reports fallback to defaults | *pending* |
| Predictive rollback | `tail` + `rollback_applied` with `mode: predictive` on a risky variant | trip with `before_first_miss: true` | *pending* |
| Evidence integrity | `twig verify events.jsonl` | `ok: true` | *pending* |
| No telemetry loss | `drop` / `torn` events | 0 during experiments | *pending* |

## Repository layout

```
target/sim/                  Linux emulation of QNX IPC (PLATFORM=linux-sim; never QNX evidence)
target/demo/ecu_thermal.c    simulated vehicle ECU (battery thermal, 100 Hz): the scenario demo
target/demo/twigload.c       interference generator: CPU bursts, pulse floods
target/tests/unit_test.c     SHA-256 vectors, histogram, schema, protocol layout
target/include/twig/twig.h   contract: shm layout, messages, client API
target/libtwig/twig.c        client library (real-time path)
target/twigd/twigd.c         server: admission, switchback, guardrail, stats
target/twigd/evt.c           on-target Gumbel pWCET fit + runs test
target/twigd/sha256.c        SHA-256 for the hash-chained event ledger
target/tests/evt_test.c      golden-vector test of the EVT fit and its model checks
target/twigctl/twigctl.c     on-target CLI (JSON output)
target/demo/sensorfuse.c     500 Hz radar-fusion loop: ema | kalman | particle
target/bench/twigbench.c     evidence benchmark
scripts/                     deploy + on-target evidence suite
host/twig_analyze.py         block-level statistics and verdicts (stdlib only)
host/twig/                   CLI: target transport, planner, grounded Q&A, Flagsmith sync, HTML report,
                             memory, incident, debt, rollout, mcp, ledger, evt (+ evt_study)
host/twig/bench.py, scenarios.py   TwigBench and scenarios A–K
host/twig/calibration.py     Monte-Carlo calibration of the analyser's tests
host/kb/                     curated QNX 8.0 knowledge notes with doc links
docs/                        ENGINEERING_FINDINGS, TEST_MATRIX, QNX_TARGET_VERIFICATION,
                             STATISTICAL_VALIDATION, SECURITY_MODEL, ARCHITECTURE,
                             DEMO_SCENARIOS, HACKATHON_EVIDENCE; evidence/sim/
docs/codelab.md              30-minute tutorial
docs/demo-script.md          3-minute video script
```

## Licence

Apache-2.0.
