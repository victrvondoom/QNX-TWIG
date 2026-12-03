# QNX-Twig

**Live, guarded A/B experiments for QNX 8.0 real-time loops.**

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
   per-cycle budget, the client sends a breach pulse. `twigd` handles it at the
   *client's* priority (QNX pulse priority inheritance), rolls the flag back, and
   records the bad value so it can't be re-applied until an operator clears it.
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
   (measurement-based probabilistic WCET, as in MBPTA), checks independence with
   a Wald–Wolfowitz runs test, and rolls back when the *lower* confidence bound
   of P(window max > budget) exceeds `tail_risk_ppm`. The guardrail can act
   **before the first deadline is missed** instead of after `guard` misses.
   Rollback events record `mode: "predictive"` and `before_first_miss`.
8. **Tamper-evident evidence.** Every event line carries `h`, a SHA-256 chain
   over all previous lines. `python3 -m twig verify events.jsonl` detects any
   edited, inserted, reordered or deleted event; `--head H` also detects a cut-off tail.

### Predictive guardrail: simulation study (not a QNX measurement)

`python3 -m twig.evt_study --runs 400` (in `host/`) runs the same trip rule as
`target/twigd/evt.c` on synthetic latency streams: 400 runs × 400 windows of 50
cycles, 1.5 ms budget, defaults `tail_risk_ppm=1000`, `tail_k_milli=1000`,
`tail_min_windows=12`.

| Variant | Runs with a real miss | Predictive trips | Trip before first miss | Median lead |
|---|---|---|---|---|
| risky: 600 µs + Exp(90 µs) | 241/400 | 396/400 | 327/400 | 6 888 cycles |
| safe: 600 µs + Exp(60 µs) | 1/400 | 1/400 | 1/400 | – |
| heavy tail: Pareto α=3 (outside Gumbel domain) | 397/400 | 399/400 | 108/400 | 3 636 cycles |

Limits: Gumbel assumes a light tail, so heavy-tailed variants are caught later
(the miss-count guardrail still applies); the runs test only rejects obvious
dependence. The C fit is checked against the Python twin with golden vectors
(`target/tests/evt_test.c`, `host/tests/test_host.py`).

## Status, stated plainly

| Item | State |
|---|---|
| Target code (`target/`) | Written against QNX SDP 8.0 APIs only. Not yet compiled with `qcc`: the SDP needs a myQNX licence that this repo's CI does not have. |
| Host tooling (`host/`) | Implemented, standard library only; 67 tests pass (43 host + 24 system/acceptance) (`python3 -m pytest host/tests`). Sarvam planner/Q&A and the Flagsmith read path were checked live against the real APIs, with a stand-in twigctl in place of the target. |
| Numbers | **None are claimed yet.** Every figure in [Evidence](#evidence) comes from `scripts/target-run.sh` running on a QNX 8.0 target, along with a provenance file (git commit and binary SHA-256 hashes). |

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
event is in a hash-chained journal. See [docs/architecture.md](docs/architecture.md)
for the design and the 15-track map, including what was deliberately not built.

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

### Which hackathon themes this covers

QNX-Twig was extended with the themes from the WeMakeDevs archive that fit a QNX
real-time target. Themes outside that domain (weddings, contact apps, climate
monitoring, generative UI, video agents) are deliberately left out.

| Archive theme | Where |
|---|---|
| Feature flags, A/B experiments, experiment-driven rollout, safe progressive deployment, automated incident rollback | switchback experiments in twigd, `rollout` |
| Stale-flag detection, flag-debt elimination | `debt` |
| Human-approved rollouts and agents, audit trails | rollout stage approval, MCP write gating, hash-chained ledgers |
| AI SRE, root-cause investigation, observability, self-healing | `incident`, on-target predictive and reactive guardrails |
| Agent memory (remember, recall, improve, forget), knowledge graph | `memory` |
| MCP tools, agent harness, sandboxed and secure tool access | `mcp` |
| RAG over docs with citations | `ask` (BM25 over `host/kb/`, citation checking) |
| Multilingual AI | `--lang` / `TWIG_LANG` |
| Open-source engineering, CI, docs | Apache-2.0, GitHub Actions, codelab |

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
target/include/twig/twig.h   contract: shm layout, messages, client API
target/libtwig/twig.c        client library (real-time path)
target/twigd/twigd.c         server: admission, switchback, guardrail, stats
target/twigd/evt.c           on-target Gumbel pWCET fit + runs test
target/twigd/sha256.c        SHA-256 for the hash-chained event ledger
target/tests/evt_test.c      golden-vector test (run on target)
target/twigctl/twigctl.c     on-target CLI (JSON output)
target/demo/sensorfuse.c     500 Hz radar-fusion loop: ema | kalman | particle
target/bench/twigbench.c     evidence benchmark
scripts/                     deploy + on-target evidence suite
host/twig_analyze.py         block-level statistics and verdicts (stdlib only)
host/twig/                   CLI: target transport, planner, grounded Q&A, Flagsmith sync, HTML report,
                             memory, incident, debt, rollout, mcp, ledger, evt (+ evt_study)
host/kb/                     curated QNX 8.0 knowledge notes with doc links
docs/codelab.md              30-minute tutorial
docs/demo-script.md          3-minute video script
```

## Licence

Apache-2.0.
