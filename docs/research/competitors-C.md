# comp-C: competitor audit (7 repos)
Method: `gh api` was blocked (HTTP 403, repo not enabled); used add_repo read access + shallow `git clone` of default branch instead. All 7 reachable. Dates in repos are 2026 (QNX Global Hackathon entries). Only files listed under "opened" were read (head/segments, not exhaustively).

## 1. shiran-yu/witness-qnx (74 files)
- opened: README.md, LICENSE, .github/workflows/ci.yml, driver/main.c, agent/witnessd.c (head), host/witness/buildfile.py (head); only grepped def-lists of host/witness/{verify,reference,release}.py
- licence: Apache-2.0 (SPDX headers in C)
- implemented: TPM2 TIS resource manager /dev/tpm0 (driver/main.c, tis.c), witnessd attestation agent (ESYS, AK quote, PolicyAuthorize device key, TCP :7650), host verifier + fleet dashboard + release signing + anti-rollback; planned: real TPM HW, EK cert binding (README Limits)
- QNX: dev-tpm-tis, witness-measure, witnessd, secpol, IFS image (QEMU+OVMF+swtpm, evidence logs in docs/evidence). Host: verifier, reference builder, dashboard. Simulated: TPM (swtpm); replay fixtures for offline demo
- tests/CI: pytest on host + offline fleet replay + tpm2-tools independent cross-check in GH Actions; QNX side not in CI (needs SDP)
- techniques: (a) predict expected file digests from build manifest, no golden device (buildfile.py: hash of host source = on-target hash); (b) verifier names the changed path by diffing measured event log vs predicted; (c) single-threaded resmgr relying on QNX priority-ordered MsgSend queueing, no lock
- gaps: needs TPM/SDK; per-device /etc breaks single reference; boot-time-only measurement; TOFU AK

## 2. Marc-Dvci/Titra (177 files)
- opened: README.md, LICENSE, .github/workflows/tests.yml, qnx/common/rm.c (head), core/src/guard.c (head), qnx/launch/titra-launch.c (head)
- licence: MIT
- implemented: pure-C11 controller core (control, guard, risk trees, baseline, frame), Python bench twin (sim baby/oximeter/blender), QNX resmgrs spo2d/valved/titractl/station/advisor, HAM launcher, secpol per-cot types, llama.cpp /dev/llm with shared-mem sealed weights; claims 23/23 faults, 173 C + 297 Py tests
- QNX: all processes, HAM restarts, secpol, fixed-priority channel, procnto -P, CPU partition (QEMU x86_64). Host: sim baby/oximeter/blender (simulated, stated explicitly), evaluation. No clinical claim
- CI: tests.yml (C core -Werror + tests + coverage; Python lint/format/types/tests random order/coverage/spelling/link check) + CodeQL; QNX fault matrix not in CI
- techniques: (a) same C core compiled for host sim and QNX target (differential trust); (b) per-instance secpol types so controller N reaches only driver N + check_policy.py linter of the policy; (c) heartbeat = progress, not liveness (HAM kill on stall); guard with min/max/slew/fallback-floor check as a small pure function
- gaps: needs SDK/QEMU/3.7GB model; simulated sensors only; claims tables hard to audit independently

## 3. angelraph/elvrek (186 files)
- opened: README.md, QNX.md, LICENSE, .github/workflows/test.yml, tests/fault_suite.sh (head), src/core/elv_cancel.c, src/qnx/elv_advice_gate.c (head), docs/TIMING.md, RESULTS.md (grep), docs/results/qnx-fault-suite-all-pass-1.txt (head)
- licence: Apache-2.0
- implemented: 1 ms SCHED_FIFO-60 control loop (timer pulse, ClockCycles missed-tick accounting, catch-up ticks), plant stand-in w/ HW watchdog + force limit, supervisor, advice gate, classifier w/ procmgr_ability lock, NLMS compression-artifact canceller, 12-case on-target fault suite; secpol was drafted then later enforced (QNX.md has a stale "superseded draft" section)
- QNX: elvrekd, elv-plant, elv-super, advice-gate, SLM xml, secpol, tracelogger runs. Host: scenarios, ECG eval, web/video tooling. Simulated: piston/chest = physics plant; no real hardware
- CI: GH Actions runs host safety scenarios, host-procs smoke, requirements-trace regen, A/B model; QNX fault suite is manual, results committed as raw txt (run history incl. failed runs). Timing numbers redacted per hackathon licence 4.6(i)
- techniques: (a) channel inherits creator's secpol type, so put advice on a separate gate process/type; (b) fault_suite.sh pattern: PASS/FAIL per case, waits on controller tick count not wall clock, TYPES=1 toggles secpol; (c) kernel-trace work-per-tick analysis (tracecheck.py) under quiet vs priority storm
- gaps: 12 fault cases only; timing claims withheld; heavy non-QNX web/video bulk

## 4. Tradoooo/veille (192 files; French)
- opened: README.md, LICENSE, .github/workflows/ci-qnx.yml, core/src/proof.c (head), target/rm/rm_chain.c (head), docs/LIMITS.md (head), tests/differential.py (head), preuve/qnx80/README.md
- licence: MIT
- implemented: C11 core (chain, state, alarm, proof, signal) + independent stdlib-Python twin; exhaustive exploration of 4800 failure states with bound check + counterexample; /dev/veille resmgr; E2 prio-inheritance / E3 tick regularity / E4 silent-sensor watchdog probes; MIT-BIH ECG replay in guest; 6 codelab chapters; site generator
- QNX: veille-rm, veille-sim, bench/probe binaries, kernel trace logs (preuve/qnx80/*.log, QEMU/KVM). Host: proof twin, replay, site. Simulated: sensors/bus faults are modelled states; ECG is real PhysioNet data replayed. E2 only "observed behaviourally" (LIMITS.md says so)
- CI: self-hosted runner (veille-worker) ci.yml + ci-qnx.yml (skips if no SDP; checks ELF interpreter ldqnx-64.so.2) + budget guard; make test/sanitize/lint (<500 lines/file, <50 lines/fn)
- techniques: (a) twin implementation C vs stdlib Python + byte-for-byte differential test; (b) enumerate fault-state product space and emit replayable counterexample; (c) raw per-run logs with uname/exit code + sha256 of kernel trace, plus an explicit limits doc
- gaps: model-based bound is on a chosen model, not the kernel; mixed FR/EN; repo heavy with media/site

## 5. jiarong0423/ephemeral-v2v-qnx (306 files)
- opened: README.md (head), LICENSE, KNOWN_LIMITATIONS.md (head), docs/QNX_EVIDENCE_TABLE.md (head), j24c/qnx_target/src/v2v_ttl_resmgr.c (head), j24c/qnx_target/src/v2v_supervisor.c (head), j24c/qnx_target/Makefile (head)
- licence: MIT
- implemented: /dev/v2v_ttl resmgr w/ 300 ms TTL sweep (20 ms pulse), order-independent give-way arbiter, ECDSA-signed frames, 3-car process sim, Rust staticlib vs C differential, secpol, slm boot order, CPU-offline/TimerDelegate probes (QNX 8.0.6, aarch64le QEMU TCG); planned/missing: real radio, fleet CA, vehicle dynamics (all simulated)
- QNX: resmgr, supervisor (plain posix_spawn respawn, says it is NOT HAM), secpol, slm, serial logs w/ procnto hash check. Host: sims, scenario generators, visualizer, Rust port
- CI: none (.github absent); `make test` host-only (114 checks) plus committed serial logs and SHA256SUMS
- techniques: (a) decision as pure function of the frame SET, so arrival order cannot change result (test by replaying reversed order); (b) bind id to (pid,uid) + per-process id quota + TTL expiry as slot-free; (c) run registry TSV + hash-chained boot ledger tying each claim to a log
- gaps: sprawling (j23/j24/g23 forks of same sources), no CI, extremely long Makefile flag matrix, claims hard to verify without reading logs

## 6. DeltaX-Kairos/deltax-qnx-trace (42 files)
- opened: README.md (head), LICENSE, qnx_workload/ipc_deadline_probe.c (head), deltax_trace/witness.py (head), tests/test_witness.py (head)
- licence: MIT
- implemented: C probe (MsgSend/Receive/Reply, modes healthy/delayed/contention/mixed, bounded same-CPU contender via ThreadCtl runmask, user trace markers); Python stdlib investigator: schema, fixed read-only diagnostic menu, selectors (local/adaptive/hosted DeltaX Evaluate), offline thread-state witness verifier + narrow traceprinter parser; judge HTML demo. traceprinter parser admits it is NOT proven vs real guest exports; unit-test traces are fabricated; judge fixtures are "sanitized projections" of lab runs
- QNX: only the one C probe (x86_64/ARM64 build, QEMU x86_64 guest, tracelogger by hand). Host: everything else. Simulated: nearly all test inputs
- CI: none; `python3 -m unittest discover` documented
- techniques: (a) verify a diagnosis by checking thread-state intervals (THREPLY/THRECEIVE/THNANOSLEEP vs THREADY) against deadline from traceprinter lines; (b) cap fault injection (<=250 ms contender, <=500 iters) and mark cycles with trace user events; (c) keep line refs from decoded trace into the report
- gaps: little QNX code, hosted selector needs external service/key, parser unvalidated on native output

## 7. fithriyah9/qnx-uci-bench (23 files)
- opened: README.md, LICENSE, src/timing.h, host/bench.py (head), qnx/Makefile.qnx (head), scripts/fifo-series.py (head)
- licence: MIT
- implemented: C99 UCI chess engine as deterministic fixed-node workload, ClockCycles + syspage cycles_per_sec timing, runtime SCHED_FIFO toggle, perft self-test, host bench.py (p50/p95/p99/max/jitter/deadline misses, JSON+HTML), serial-console bridge to QNX QSTI guest, FIFO on/off A/B series, 15-min codelab
- QNX: engine binary in QEMU x86_64 guest (in-guest cycles); host-observed QNX numbers are under TCG (README admits they measure the emulator, not QNX). Host: bench, bridge, reports. No Linux-vs-QNX OS comparison claimed as valid
- CI: none; scripts/selftest.sh perft check; evidence/ holds logs+reports
- techniques: (a) fixed-work queries so latency spread = scheduling noise, report p99-p50 jitter; (b) record both CLOCK_MONOTONIC and ClockCycles/cps in one line and cross-check them; (c) stdio-over-serial bridge to drive a guest binary from a host tool
- gaps: unrelated workload (chess), n=20 samples, no tracelogger/kernel view, no CI, only 1 vCPU TCG evidence
