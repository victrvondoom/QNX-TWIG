# Host tools (supporting capabilities)

The core of QNX-Twig is on the target: `twigd`, `libtwig` and the guardrail
(see the [README](../README.md)). Everything on this page runs on a
developer's machine and **only proposes**: each QNX target's twigd validates
every change, and nothing here can bypass its admission control, latch or
guardrail.

The rule throughout: **AI proposes, the QNX target decides, statistics judge.**

Live integration status: the Sarvam (LLM) and Flagsmith paths exist and have
tests against simulated targets, but were **not re-checked against the live
APIs** in the latest pass. All console and agent tests run against
`host/twig/sim.py`, a simulated twigd.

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

## TWIG Exchange (share, import, compare, reproduce)

| Command (`python3 -m twig exchange ...`) | What it does |
|---|---|
| `preview EVENTS --exp ID` / `create EVENTS --exp ID [--publisher P --title T --include-raw --no-evidence --environment qemu\|board\|vm\|linux-sim]` | Show exactly what would be shared, then seal a capsule and write `<id>.twig-capsule.json`. Nothing is sent. |
| `verify FILE` | Check a capsule (digest, chain, re-derivation, platform) without importing it. |
| `import FILE \| GIST_URL` | Check and store someone's capsule as IMPORTED. Never runs anything. |
| `list`, `inspect ID`, `explain ID`, `search WORDS [--flag F --source S]` | Read. |
| `compare A B` | Dimension-by-dimension comparability, with an explanation. |
| `compat ID --device D`, `plan ID` | What your installation is missing; the reproduction checklist. |
| `reproduce ID --as NAME [--device D]` | Create a `reproduce` run; its start waits for an approver. |
| `publish ID --visibility unlisted\|public --yes` | GitHub Gist (needs `TWIG_GITHUB_TOKEN`). Unlisted is **not private**. Without `--yes` it only shows what would happen. |
| `providers` | Which transports are configured. |

Details: [EXCHANGE.md](EXCHANGE.md).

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
event is in a hash-chained journal. See [docs/ARCHITECTURE.md](ARCHITECTURE.md)
for the design, the known duplication and what was deliberately not built, and
[docs/SECURITY_MODEL.md](SECURITY_MODEL.md) for the threat model.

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

## Everything is live (target run-time configuration)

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
