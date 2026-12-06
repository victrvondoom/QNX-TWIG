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

## Phase II: Evidence Spine, investigation, build engineering

| Command | Does | Provenance |
|---|---|---|
| `run manifest|register|verify|events|investigate|list PATH` | `twig.run/1` manifest (wraps the TwigBench provenance block, ledger verification, trace hash, binaries, QNX release); `verify` re-derives it and reports tampering; `events` is one time-ordered list of ledger + kernel-trace items, each with provenance and a source reference, trace placed on the ledger clock from TWIG markers (alignment spread reported, never guessed); `investigate` = deterministic causal verdict per miss. | qnx-qemu / qnx-target / linux-sim, from the data |
| `build detect|plan|run [ROOT] --arch x86_64|aarch64le` | SDP/tool detection, build-system detection (make, cmake; CMake gets a generated QNX toolchain file), diagnostics parser with QNX hints. Status is `BLOCKED` without qcc, `BUILT_HOST_NOT_QNX` for a host compiler, `BUILT_QNX` only with qcc + `QNX_TARGET`. A build is never "executed on QNX". | build |
| `image BUILDFILE [--search DIR] [--budget N]` | mkifs buildfile audit (subset parser; unsupported syntax ⇒ INCONCLUSIVE): missing bootstrap/script, missing sources, world-writable perms, ELF machine vs `virtual=`, duplicates, size budget, unclosed blocks. mkifs acceptance itself is not checked. | static |

Provenance classes: `qnx-qemu` (QNX run inside QEMU: not a hardware or vehicle timing guarantee), `qnx-target`
(platform qnx, not known to be emulated; whether it is hardware is not inferred), `linux-sim`, `model`. The Flight Deck
badge and the manifest use the same class.

Investigator causes: `overrun`, `preemption` (with a configuration hint when the culprit outranks the loop), `ipc_server`,
`nested_wait`, `blocked`, `interrupt`; each has measured ns, share of the excess and trace references; fewer than 25 %
explained or < 90 % trace coverage ⇒ `INCONCLUSIVE`. No language model is involved.

API (signed-in): `/api/deck/manifest|investigate|events?source=ev:<id>`; ids come from `/api/deck/sources`, never paths.
