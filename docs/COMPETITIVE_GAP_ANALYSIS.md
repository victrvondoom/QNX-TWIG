# Competitive gap analysis

Method: three read-only audits of the competitor repositories, each from a shallow clone of the default branch
(`qnx-studio` for Forze), reading the files listed in `docs/research/competitors-{A,B,C}.md`. Those files name
exactly which files were opened; files that were only listed were not read. No competitor code, text or assets
were copied: every module below is an independent implementation of the *idea*. `gh api` was refused for these
repositories, so nothing was read from GitHub's API; Forze's `analyze.ts`/`rtprobe.ts` and qnx-porter's tests were
not read in full (see the research files).

Baseline before this work (`pytest host/tests`): 225 passed, 4 skipped. After: 247 passed + 4 skipped, then 251 passed on a rerun
(see `docs/VERIFICATION_REPORT.md`).

## What TWIG already had (preserved untouched)
Target-side switchback experiments with guardrail and rollback (C, QNX 8.0 verified x86_64 and emulated aarch64le),
hash-chained ledger with host anchoring, Gumbel tail-risk early warning, `twig why` kernel-trace root cause for deadline
misses, CI gate (SARIF/JUnit), TWIG Exchange capsules, MCP, workflow engine, approvals.

## Matrix
Status: **Done** = implemented and tested here. **Partial** = implemented in reduced form. **Missing** = not built.
"QNX-verified" is stated per row; nothing new in this work was run on a QNX target (no SDP in this environment).

| Competitor idea | TWIG module | Status | Verified on |
|---|---|---|---|
| qnx-porter: Linux-ism rules, per-change reviewable fixes, RT hazard scan | `portability.py` (14 rules, preprocessor-aware, safe build-flag fixes, SARIF) | Partial: no auto-patch/rebuild loop, no LLM patches, no port catalogue, no on-QNX test runs | host unit tests; qcc probe is coded but SKIPPED (no qcc) |
| Forze: preprocessor/comment/string-aware scanner, readiness score | `portability.py` | Partial: score is ours; no 21-rule parity, no rtprobe | host |
| Blueprint: contract, IPC reconstruction, secpol generate/compare, fail-closed | `contract.py`, `ipc.py` | Partial: JSON contract; no `.kev` binary reader (reads traceprinter text); secpol syntax is a **draft subset not validated with secpolcompile** | real QNX `trace.txt.gz` (ipc), host tests |
| Replygate / DeltaX: IPC chains, causal chain with event refs, INCONCLUSIVE | `ipc.py` (line refs, unanswered, nested), Flight Deck causal chain | Partial: no baseline-vs-candidate trace diff, no adaptive selector | real QNX trace (committed evidence) |
| QNXray: pidin snapshots, inversion, crash/gdb, fix-and-verify | existing `twig why` + model inversion audit | Missing: pidin agent, core/gdb, auto fix-verify | n/a |
| RTCollector: lock-free preallocated telemetry | existing target ring buffers (`/twig.sN`) | Missing: new collector, overhead benchmark | n/a |
| ResFuzz | none | Missing (fuzzer not started; campaign engine covers model faults only) | n/a |
| Chronoscope: deterministic scheduler model, audit, autopilot | `schedmodel.py` | Partial: FIFO/RR, SMP runmask, message priority inheritance on/off, servers. **No** SPORADIC, APS, ISR/IST, mutex protocols, MAD/CUSUM | host; MODEL only |
| Test Farm / Buildfile Studio | none | Missing | n/a |
| QNX-PLC / Titra / Elvrek: supervisor, safe state | `faults.py` supervisor FSM + checker; vehicle contract (arbiter vs advisory) | Partial: model only; no target-side watchdog/COIDDEATH code added | host; MODEL |
| Veille: exhaustive finite-state check, independent impls, counterexample | `faults.check_supervisor` | Partial: 2 independent Python impls, exhaustive to depth 3 (strided sample to 4); not C11 | host |
| Ephemeral-V2V: expiring target-validated permits | `lease.py` | Partial: **host reference verifier only**; target (C) enforcement not implemented | host |
| Witness: build/artifact provenance | `provenance.py` (hashes, git, toolchain, SPDX-lite) | Partial: no TPM, no attestation (manifest says `hardware_attestation: false`) | host |
| Patchbay: virtual device faults | `faults.py` catalogue (sensor faults only as FSM inputs) | Missing: no virtual I2C/SPI, no DDK | n/a |
| UCI bench | existing TwigBench | Not extended | n/a |
| QNX-PLC 3D plant | **Flight Deck** | Done (see `FLIGHT_DECK.md`) | headless Chromium |

## Where TWIG goes beyond them
One workspace joins: real QNX ledger + kernel trace → causal chain with file/line references → 3D replay with a
provenance badge derived from the data → guardrail rollback → deterministic model for "what if" → reproducible fault
package → hash-verified manifest. The competitors cover one stage each; none ties a target-side rollback to the
trace cause in a single replayable view.
