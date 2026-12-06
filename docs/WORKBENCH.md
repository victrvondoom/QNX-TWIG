# Engineering workbench commands

All stdlib Python; run from `host/` as `python3 -m twig ...`.

| Command | Does | Provenance of output |
|---|---|---|
| `port PATH [--sarif] [--linux-macro M] [--fix] [--fail-under N]` | Portability/RT-readiness scan. Comments, strings and branches that cannot compile on QNX (`__linux__`) are skipped; undecidable `#if` → low confidence. `--fix` applies only build-flag removals. Findings stay `unverified` unless qcc confirms (`verify_with_qcc`). | static |
| `ipc TRACE.txt[.gz]` | MsgSend→Receive→Reply reconstruction: reply latency, queue wait, server hold, nested, unanswered, two-way pairs; every transaction lists its trace line numbers. | trace |
| `contract show|check|policy|compare` | Contract vs observed IPC edges; generate a **draft** secpol fragment; compare with an existing policy. Unknown policy syntax → `INCONCLUSIVE` (exit 2), never PASS. | trace / static |
| `sched [--fault F] [--autopilot]` | Deterministic scheduling model + audit; bounded priority search with `keep_above` constraints. Result status `MODEL_ONLY_UNVERIFIED`. Not a kernel emulator: no ISR/IST, mutexes, APS, SPORADIC. | **model** |
| `faults [spec.json]` | Fault campaign on the model: expect `detect` (audit must flag it) or `tolerate`; replay package with sha256, `replay_matches()` re-runs it. | **model** |
| `check-supervisor [--depth N]` | Exhaustive check of a safety-supervisor FSM (advisor never reaches actuator; lost heartbeat ⇒ zero output; SAFE latched), two independent implementations compared; counterexample on failure. | model |
| `prov ARTIFACT... [--platform P] [--spdx] [--verify M.json]` | Manifest: sha256 per artifact, commit/dirty, toolchain, SPDX-lite; `claims.qnx_target_evidence` only if platform is `qnx`. | host |
| `deck --list | SOURCE` | Emit a Flight Deck replay document. | per source |

`lease.py` (expiring HMAC authorization leases) is a library with tests; no CLI and **no target-side enforcement yet**.
