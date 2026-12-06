# QNX-Twig architecture

Two halves:
- the **target** (C, QNX 8.0): guarded experiments and rollback inside the
  real-time loop, with no host in the loop;
- the **host** (Python, standard library only): TwigBench, analysis and the
  operations console.

The target is the authority. The host proposes, measures and records.

## Repository map

```
target/include/twig/twig.h   the contract: shm layout, messages, client API
target/libtwig/twig.c        client library (the real-time path)
target/twigd/twigd.c         supervisor: admission, switchback, guardrail, ledger, auth
target/twigd/evt.c           predictive tail-risk early warning (Gumbel fit + model checks)
target/twigctl/twigctl.c     on-target CLI (JSON replies carrying {seq, head})
target/demo/sensorfuse.c     500 Hz radar fusion: ema | kalman | particle (-H calibration)
target/demo/ecu_thermal.c    simulated vehicle ECU for scenarios A–K and T; twigload.c interference
target/bench/twigbench.c     overhead, MsgSend round trip, on-target rollback benchmark
target/sim/                  Linux emulation of QNX IPC (linux-sim; never QNX evidence)
target/tests/                C unit tests: SHA-256, histogram, schema, EVT fit
scripts/evidence.sh          one command: build, deploy, demo, collect, verify, report
host/twig/gate.py, action.yml, scripts/ci-gate.sh   the CI gate: evidence -> pass/fail, SARIF, JUnit (docs/CI_GATE.md)
scripts/demo.sh              the three-minute demo, run on the target
host/twig/bench.py, scenarios.py   TwigBench and scenarios A–K, T
host/twig/kev.py, target/include/twig/trace.h   kernel-trace markers and `twig why` (docs/KERNEL_TRACE.md)
host/twig_analyze.py         block-level statistics and verdicts
host/twig/                   verify, report, evt twin, studies, plus the supporting host tools
host/twig/capsule.py, exchange.py, share.py, assistant.py   TWIG Exchange (docs/EXCHANGE.md)
scripts/ui-exchange-check.sh browser check of the Exchange console (headless Chromium)
scripts/screenshots.sh       screenshot tour of every console dashboard (docs/screenshots/)
docs/evidence/sim/           committed SIMULATION evidence
```

## Target (`target/`)

```
 application (SCHED_FIFO)                     twigd (one thread, single writer)
 twig_cycle_begin()  ── seqlock read ──────── shm /twig: flags, gen, per-client guard
   flags fixed for the whole cycle            MsgReceive loop:
 ... control law ...                            REGISTER (schema)  SET/START/ABORT/CLEAR/CONFIG
 twig_cycle_end()                                 (sender creds via ConnectClientInfo)
   ClockCycles() → window ring (shm /twig.sN)   TICK pulse (timer_create): blocks, heartbeat,
   MsgSendPulse WINDOW / BREACH ─────────────►    drain rings, switchback, guardrail
                                                ledger: events.jsonl, SHA-256 chain + seq
```

- **Safe points.** Flag values change only at `twig_cycle_begin()`; a cycle never
  sees a mid-cycle change (scenarios B and I).
- **Switchback experiments.** Randomised pairs of blocks, washout excluded from
  statistics, admission control over the whole spec.
- **Two-layer guardrail** on every window of a non-default configuration:
  1. *deterministic* (always on): window guard, warm-up guard, sliding miss budget;
  2. *predictive tail-risk early warning* (optional): a Gumbel fit to recent
     window maxima, used only when its model checks pass (independence, light
     tail, variance). It may roll back before the first miss. It is not a
     certified WCET bound (STATISTICAL_VALIDATION.md).

  A rollback restores safe values at the next safe point and latches the bad
  values. STATISTICAL_VALIDATION.md has the trip rules and their measured rates.
- **Fail-safe.** A client falls back to its declared defaults when twigd dies or
  hangs (stale heartbeat or failed pulse; `EAGAIN` is not failure).
- **Evidence.** Each ledger line carries `seq` and `h`. Each reply carries
  `ledger {seq, head}` for the host to anchor.

### Platforms

| `PLATFORM` | Build | Purpose |
|---|---|---|
| `qnx` (default) | `qcc -Vgcc_nto$(ARCH)` | the product. Built with SDP 8.0.6 for x86_64 and aarch64le and run on QNX 8.0 virtual machines (`docs/evidence/qnx/`); the aarch64le one is emulated, not hardware. |
| `linux-sim` | gcc/clang + `target/sim/qnxsim.c` | development, CI and scenario logic tests. Emulates name_attach/MsgSend/MsgReceive/MsgReply/MsgError/pulses/disconnect/timer pulses/ConnectClientInfo with AF_UNIX SOCK_SEQPACKET sockets. No priority inheritance, Linux scheduling, `CLOCK_MONOTONIC` for `ClockCycles()`. Every event says `platform: "linux-sim"`. |

The same source files build for both. The simulation is reached only through
`#include <sys/neutrino.h>` and the other QNX headers, which `target/sim/include/`
supplies under linux-sim. twigd and libtwig contain no platform conditionals
except the platform label. The demo programs also branch for CPU pinning:
`ThreadCtl(_NTO_TCTL_RUNMASK)` on QNX, `sched_setaffinity` on Linux.

## Host: one loop, one store, one gateway

The host side runs every operation (experiments, investigations, rollouts,
status checks, flag-debt audits, questions) through the same loop:

```
INTENT → CONTEXT → PLAN → AUTHORIZE → EXECUTE → VERIFY → PRESENT → LEARN
 text/voice  KG+memory  procedure   gateway    skills→twigd  verifier  generative  KG, memory,
 EN/HI/TA    GraphRAG   (DAG of     grants,    (QNX target   agent,    UI from     procedures,
 MCP, CLI               agent steps) approvals  decides)     data gate  schemas     evals
```

The target side is unchanged: twigd's admission control, latch, deadline
guardrail and on-target ledger remain the last line of defence. Nothing on the
host can bypass them.

## Components (all in `host/twig/`, Python standard library only)

| Module | Role |
|---|---|
| `store.py` | One SQLite store (WAL) with numbered, additive migrations; `backup`. |
| `journal.py` | Shared event model. Every user, agent, tool, approval, dataset and policy decision is one hash-chained event (same chain rule as twigd's ledger; `twig journal verify`). Feeds the live stream. |
| `security.py` | Action-control plane: agent identities, HMAC-signed run-scoped grants with expiry and call budgets, role allowlists, `never_agents`, approval-required tools, input/output schema validation, rate limits, timeouts, secret redaction, prompt-injection flagging of untrusted output, kill switch. Policy is data (`$TWIG_POLICY`); an override can only narrow agent permissions. |
| `kg.py` | Temporal knowledge graph. Bi-temporal edges (valid_at/invalid_at, created_at/expired_at), entity resolution with aliases and merge, invalidation instead of overwrite, late-arriving facts, corrections, scoped (tenant) retrieval, retention and forgetting, GraphRAG context with fact citations. |
| `memory.py` | Fleet experiment verdicts (PROVEN/BLOCKED/CONFLICTING/UNPROVEN), kept from the previous step. |
| `datasets.py` | Acquisition fabric for target logs: hash chain, schema, schema drift, completeness, duplicates, staleness, quality score, lineage into the KG, human review below the gate or on drift. |
| `skills.py` | Versioned skill registry: purpose, input/output schemas, write flag, untrusted-output flag, timeout, crash reconciliation, eval suites. Plugins (`$TWIG_PLUGINS`) must be named `plugin.*` and get no permissions of their own. |
| `workflow.py` | Intent classifier (EN/HI/TA) and versioned procedures, plus the durable engine: DAG with parallel steps, persisted transitions, retries with backoff, dead-letter queue, polling without threads, human approval and review checkpoints, compensation (automatic rollout revert), cancellation (revokes grants), crash resume with idempotent reconciliation, procedural learning. |
| `telemetry.py` | OpenTelemetry GenAI span names (`invoke_workflow`, `invoke_agent`, `execute_tool`, `gen_ai.*` attributes); OTLP/JSON export to a file or `$OTEL_EXPORTER_OTLP_ENDPOINT`. |
| `evals.py` + `host/evals/*.json` | Intent, planner and end-to-end workflow suites scored on outcomes and trajectories; ablation (remove a step, measure the drop); failure-to-test capture; regression detection across recorded runs. |
| `ui.py` + `server.py` + `web/` | Generative UI from a fixed, validated component catalogue; HTTP API with role checks, 409 on approval races, PII scrubbing, CSP; live event stream; presence; comments; voice (Web Speech API, en-IN/hi-IN/ta-IN, barge-in, two-step spoken approval). |
| `mcp.py` | MCP server: read-only skills through the gateway (`structuredContent`, untrusted output marked), and `twig_intent`, which creates a run whose consequential steps wait for a human. |
| `sim.py` | Simulated twigd for tests, evals and demos (a Python stand-in for twigctl replies, distinct from the C linux-sim build). Labelled as simulation everywhere it is used. |
| `bench.py` + `scenarios.py` | TwigBench: `doctor`, `build`, `list`, `run` (linux-sim locally, or a QNX target over ssh), `report`, `compare`. Scenarios A–K are shell scripts run on the target; their criteria read only the evidence they leave. |
| `evt.py`, `evt_study.py`, `calibration.py` | Python twin of the on-target EVT fit; ground-truth Monte-Carlo of the guardrail; calibration of the analyser's tests. |
| `capsule.py` | TWIG Exchange capsule format v1: canonical digest, selective disclosure of a ledger slice, slice verification, re-derivation through `twig_analyze`, platform from the chain, privacy scrub, schema validation. Pure data; no code is ever loaded from a capsule. |
| `exchange.py` | Create, import (with equivocation detection), inspect, search, compare, compatibility, reproduce and attest. Trust lifecycle stored locally (migration 4); imported verdicts never enter `memory.json`; KG facts are episodic and sourced `capsule:<id>`. |
| `share.py` | Transports: file, and GitHub Gist over stdlib `urllib` (allowlisted hosts, explicit visibility, read-back verification, `TWIG_GITHUB_TOKEN` only). |
| `assistant.py` | Deterministic EN/HI/TA dialogue manager for Exchange: read-only intents answer, consequential ones become person-bound, single-use, expiring pending actions. |
| `gate.py` | CI gate (`twig gate`): re-verifies ledgers and anchors, reads the platform from the ledger, recomputes experiment and scenario verdicts with `twig_analyze` and TwigBench's criteria, applies a JSON policy; exit 0/1/2, SARIF 2.1.0, JUnit, JSON (docs/CI_GATE.md). |
| `kev.py` | `twig why`: parses traceprinter text of a QNX kernel trace, rebuilds each CPU's run timeline, and attributes every missed cycle (marked by libtwig with a user string event) to the threads that ran instead of the loop; ties twigd's rollback markers to their ledger lines by seq and hash (docs/KERNEL_TRACE.md). Checked on synthetic traces and one real QNX 8.0 trace (scenario T). |
| `ledger.py` | The one hash-chain rule, shared by twigd's ledger checks, the journal and `AuditLog` files; `verify`, `contains`. |

## Supporting capabilities

These host features support the core (guarded experiments on the target).
None of them can change a target without passing twigd's admission control.

| Capability | State | Where |
|---|---|---|
| Experiment memory and temporal knowledge graph (provenance, validity intervals, GraphRAG context with citations) | built, tested on simulated targets | `kg.py`, `memory.py` |
| Durable multi-agent workflows (planner, executor, verifier, data, monitor; approvals, retries, dead letters, crash resume) | built, tested on simulated targets | `workflow.py` |
| Policy gateway for agents and MCP (signed run-scoped grants, role allowlists, schema checks, redaction, injection flags, kill switch) | built | `security.py`, `mcp.py` |
| Ingestion of target logs with quality gates (hash chain, schema drift, completeness) | built | `datasets.py` |
| Observability and evals (OpenTelemetry GenAI spans, outcome and trajectory evals, ablation) | built | `telemetry.py`, `evals.py` |
| Web console with generated views and voice (browser speech, English, Hindi, Tamil) | built; the Exchange views and their voice path are browser-checked (`scripts/ui-exchange-check.sh`); the older run views are not | `ui.py`, `server.py`, `web/` |
| Gated fleet rollout with automatic revert | built | `rollout.py`, workflow rollout procedure |
| TWIG Exchange: evidence-carrying capsules, recipient-local trust, guarded reproduction, voice assistant | built; browser-checked; Gist mock-tested only | `capsule.py`, `exchange.py`, `share.py`, `assistant.py`, `web/exchange.js` |

Deliberately not built: web scraping, Kubernetes, server-side audio
streaming, email/calendar connectors, A2A. None of them serves a real-time
control product.

### Pages: landing, sign-in, console

`server.py` serves pages only from its `PAGES` table: `/` (`landing.html`),
`/login` (`login.html`) and `/console` (`console.html`); everything else
under `web/` is a `.js` or `.css` asset by exact name, and `/index.html`
redirects to `/console`. The console page is static and holds no data. The
gate is the API: every `/api/` route except `/api/health` (a count of
targets, no names) and `/api/procedures` (the shape of each procedure, no
arguments) needs a token. `web/session.js` decides only where a browser
goes: the console sends a visitor without an accepted token to `/login`,
which stores a token only after `/api/me` accepted it, and returns to a
`next` address that can only be a console view. `web/dom.js` is the one DOM
builder (text only, no `innerHTML`) all three pages share.

### Cast, command palette, contrast

`cast.py` reads the most recent journal events the user may see (the same
per-run visibility as the stream) and counts *characters* (people, agents,
the engine, the target, tooling), *handoffs* (consecutive events of one run
by different actors; a `target.*` tool call adds a hop to the target) and a
*balance* (AI actions, people's decisions, calls that reached the target,
statistics verdicts). `GET /api/cast?run=ID` returns one run's recorded
story for replay. Nothing is estimated: every figure is a count of journal
events. `web/cast.js` draws them and sparks each real stream event;
`web/palette.js` (Ctrl/⌘K) only navigates and pre-fills questions, so the
approval gate is untouched. High contrast is a token override on
`html[data-contrast=more]`, defaulting to `prefers-contrast: more`.

## Acceptance criteria → tests (`host/tests/test_system.py`)

1 end-to-end workflow · 2 provenance retrieval · 3 permission-controlled agents ·
4 crash resume without a double start · 5 approval for sensitive actions ·
6 untrusted target data flagged, cannot act · 7 acquisition errors detected ·
8 repeatable evals and ablation · 9 UI built from real state · 10 voice and text
share runs · 11 gated, reversible rollouts · 12 collaboration conflicts, scopes,
four-eyes · 13 traces and journal · 14 retries, dead letters, visible failures ·
15 the earlier host tests still pass. Since then: `test_hardening.py`, `test_bench.py`,
`test_evt_c.py`, `test_exchange.py`, `test_cast.py`, `test_pages.py`, `test_gate.py`, `test_kev.py`, `test_docs.py` (264 tests in total, TEST_MATRIX.md).

## Known duplication (not consolidated)

These are deliberate choices for now. Each pair works, and each is tested.

| Duplicate | Why both exist | Risk | Direction |
|---|---|---|---|
| `twig mcp` standalone (direct to twigctl) and system mode (through the gateway) | Standalone needs no store and works on a bare laptop | Standalone `--allow-writes` has no host approval step; twigd admission still applies | Make system mode the only write path |
| `twig rollout` CLI (`rollout.py`, `rollout-audit.jsonl`) and the workflow rollout procedure | The CLI predates the engine | Two audit trails for one kind of action | Have the CLI create a workflow run |
| `memory.json` (`memory.py`) and the KG (`kg.py`) | Memory is the CLI's verdict store; the KG is the console's | The two can disagree | KG as the single store; memory as a view |
| Three hash-chained logs: twigd ledger, host journal, `AuditLog` files | Different writers and machines | None to integrity: one chain rule (`ledger.py`), each verifiable | Keep; anchor all into the journal |

## Honest limits

- The target C has run on QNX only in a QEMU/KVM virtual machine (QNX 8.0):
  the demo and scenarios A–K (`docs/evidence/qnx/`). Every workflow test still
  runs against `sim.py`, and no QNX hardware has been used (QNX_TARGET_VERIFICATION.md).
- Voice relies on the browser's speech engine (Chrome/Edge). Hindi and Tamil
  quality depends on the voices installed.
- Intent classification is keyword-based, so it is deterministic and testable
  but not open-ended. The LLM planner handles free-form experiment requests
  when a key is configured.
