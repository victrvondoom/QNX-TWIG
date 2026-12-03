# QNX-Twig architecture: one loop, one store, one gateway

QNX-Twig started as guarded A/B experiments inside QNX real-time loops. The
host side now runs every operation (experiments, investigations, rollouts,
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
| `sim.py` | Simulated twigd for tests, evals and demos. Labelled as simulation everywhere it is used. |

## The 15 tracks mapped onto this product

| # | Track | State | Where |
|---|---|---|---|
| 01 | Temporal KG, persistent intelligence, GraphRAG | **Built** | `kg.py`. Episodic, semantic, procedural and temporal memory kinds; working memory is the run's step results. Provenance, confidence, scope, owner, retention on every fact. |
| 02 | Multi-agent workforce, durable orchestration | **Built** | `workflow.py`. Research, planner, executor, verifier, data, monitor, optimizer, security and presenter agents, each with its own grant; structured step results only. A2A is not implemented: MCP is the interoperability surface. |
| 03 | Secure agent OS, MCP governance | **Built** | `security.py`, `mcp.py`. |
| 04 | Self-healing data acquisition | **Built for this domain** | `datasets.py`. The "sources" are QNX targets' event logs, not websites. Web scraping was not added: it has no role in a real-time control product. |
| 05 | Data intelligence fabric and governance | **Built** | lineage in the KG, quality scores, scopes, retention GC, PII scrubbing of human text. |
| 06 | Observability, evaluation, improvement | **Built** | `telemetry.py`, `evals.py`, `System.metrics()`, procedure success rates. |
| 07 | Generative UI | **Built** | `ui.py`, `web/`. |
| 08 | Multilingual voice | **Built (browser speech)** | Web Speech API for speech-to-text and text-to-speech, Sarvam LLM for Hindi and Tamil answers. Not full-duplex audio streaming on the server. |
| 09 | Feature intelligence, experimentation | **Core product** | twigd switchback experiments, predictive guardrail, evidence-gated staged rollouts with automatic revert, and per-user/role/org capabilities with percentage rollout (`system.Capabilities`). |
| 10 | Environmental and resource systems | **Not built** | No honest connection to this product and no real data source. |
| 11 | Personal and enterprise automation | **Partial** | Tenancy scopes and approval queues exist. Email/calendar connectors were not added (no relevant workflow). |
| 12 | Collaboration | **Built** | Shared runs, approvals with conflict detection and optional four-eyes rule, comments, presence, live activity. |
| 13 | Cloud-native backend | **Right-sized** | Durable worker, idempotent steps, DLQ, migrations, health endpoint, backup. No Kubernetes: one process and SQLite fit the workload. |
| 14 | Reusable skills, developer ecosystem | **Built** | Skill registry with schemas and evals, plugin loader, CLI, CI, MCP. |
| 15 | Multimodal research | **Not built** | No video, image or audio sources in this domain. Timestamped evidence and cross-source conflict detection exist for event logs and KG facts. |

## Acceptance criteria → tests (`host/tests/test_system.py`)

1 end-to-end workflow · 2 provenance retrieval · 3 permission-controlled agents ·
4 crash resume without a double start · 5 approval for sensitive actions ·
6 untrusted target data flagged, cannot act · 7 acquisition errors detected ·
8 repeatable evals and ablation · 9 UI built from real state · 10 voice and text
share runs · 11 gated, reversible rollouts · 12 collaboration conflicts, scopes,
four-eyes · 13 traces and journal · 14 retries, dead letters, visible failures ·
15 the previous 43 tests still pass.

## Honest limits

- No QNX hardware was available to the author: every workflow test runs
  against `sim.py`. The target code still needs `qcc` and a board.
- Voice relies on the browser's speech engine (Chrome/Edge). Hindi and Tamil
  quality depends on the voices installed.
- Intent classification is keyword-based, so it is deterministic and testable
  but not open-ended. The LLM planner handles free-form experiment requests
  when a key is configured.
