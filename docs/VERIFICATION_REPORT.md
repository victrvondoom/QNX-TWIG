# Verification report (workbench + Flight Deck)

Environment: Linux container, Python 3.13, Node 22, headless Chromium (SwiftShader). **No QNX SDP, no qcc, no QEMU
QNX image, no target.** Nothing added here was executed on QNX.

| Check | Class | Evidence |
|---|---|---|
| Baseline `pytest host/tests` before changes | PASS | 225 passed, 4 skipped |
| `pytest host/tests` after changes | PASS | 251 passed in a later full run; an earlier run was 247 passed, 4 skipped (22 new in `test_workbench.py`; doc counts updated; the 4 skips did not skip the second time, cause not investigated) |
| `scripts/judge.sh --no-browser --no-tests` | PASS | 13 PASS, 0 FAIL, 2 SKIPPED, 1 BLOCKED (real-QNX row, needs SDP) |
| Flight Deck in headless Chromium (`scripts/flightdeck-check.sh`) | PASS | 10 assertions: QNX badge, ledger chain, miss → causal chain names `twigload`, rollback banner, 5 views, compare, MODEL badge, 0 console errors. Screenshots were inspected; this exposed and fixed a real bug (budget overwritten by a later `client` event) |
| Shared UI: landing, console and Flight Deck (`flightdeck-check.sh` 16 assertions, `ui-exchange-check.sh`) | PASS | nav/landing list from `/api/modules`; console → Flight Deck; 0 console errors |
| IPC reconstruction on the committed QNX 8.0 trace | PASS (QNX data, host analysis) | 1360 transactions, 117 nested, 7 unanswered |
| Portability scanner on `target/` | PASS (static) | 0 errors with `QNXSIM` declared Linux-only; undeclared → low-confidence findings |
| qcc probe of scanner rules | SKIPPED | no qcc; findings stay `unverified` |
| Scheduling model, fault campaigns, supervisor checker | SIMULATION | deterministic, labelled `model` everywhere |
| Lease verifier | PASS (host reference) | target-side enforcement NOT implemented |
| QNX build/run, AArch64, QEMU matrix, secpolcompile of generated policy | BLOCKED | needs SDP/target |
| Live target observation in Flight Deck | NOT IMPLEMENTED | replay only |

Not built (see COMPETITIVE_GAP_ANALYSIS.md): resource-manager fuzzer, buildfile/image audit, test farm, virtual I2C/SPI,
software TPM, telemetry collector with overhead benchmark, pidin/crash agent, MCP tools and agents for the new modules,
target-side C changes (watchdog, COIDDEATH, lease enforcement). Phase 1 and the host half of Phase 2 are done; Phases 3–4
are partial, model-only.

## Phase II additions

| Check | Class | Evidence |
|---|---|---|
| Baseline at start | PASS | in sync with `origin` (0d76d68); 251 tests passed; no qcc, no QEMU, no mkifs, no SDK in this environment |
| `pytest host/tests` | PASS | 264 passed (13 new: spine, investigator, lanes, build, buildfile, API) |
| Manifest/tamper detection | PASS | modified ledger line and replaced trace both reported; corrupt gzip no longer crashes (found by a test) |
| Investigator on the committed QNX 8.0 (QEMU) trace | PASS | DIAGNOSED: `twigload` preemption, 100 % of excess, config hint (culprit prio 60 > loop 40); an earlier bug (names file not found in a subdirectory) was caught by a test |
| Flight Deck browser check | PASS | 20 assertions incl. QEMU badge, investigator chain, real kernel-trace lanes, manifest panel |
| qcc cross-build, mkifs image build, QEMU boot/run, aarch64 execution | BLOCKED | needs the SDP and images; `twig build run` returns BLOCKED, not success |
| `.kev` binary reader, live capture, resource-manager fuzzing, QEMU test farm, MCP tools for new modules, CI action integration | NOT DONE | |
| Badge correction | FIXED | QNX-in-QEMU runs were labelled "QNX TARGET DATA"; now "QNX 8.0 IN QEMU (not hardware)" |
