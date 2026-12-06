# comp-B: competitor audit (cloned shallow via anonymous git; `gh api` was 403 "not enabled", so files read from clones in scratchpad)
Clone root: /tmp/claude-0/s/811270053543/scratchpad/B/<repo>. Paths below are repo-relative. All skimmed, not run.

## itulo/resfuzz  (Apache-2.0, 287 files)
- Opened: README.md, docs/TODO-QNX.md, .github/workflows/ci.yml, target/src/exec.c, target/platform/platform_qnx.c, host/resfuzz/triage.py, tree.
- Implemented: stateful RFZ1 testcases, mutator/corpus/minimiser/cmplog, 3 oracles (crash/hang/deadline), host orchestrator (qemu, deploy, triage, report), dictgen, 13 TOML target configs.
- Planned/partial: AI seeds (1.5B model stalled, disclosed); aarch64 not built.
- QNX: C agent + covrt (SanCov via shm /resfuzz_cov_<pid>) on target, MsgSend/TimerTimeout/ClockCycles, dumper cores. Host: Python orchestrator, gdb backtraces. Simulated: Linux mock_rm + stub platform for CI.
- Evidence: TODO-QNX.md is a checked-on-target ledger (A1.. [x]); results/ dirs with real runs (buggy_rm run5; devb-ram, mqueue, pipe, random: 0 crashes).
- CI: ubuntu, `make -C target test` (ASan/UBSan) + pytest host; no QNX in CI.
- Reimplement: (1) MsgSend error classes ESRCH/EBADF/ESRVRFAULT => server gone; TimerTimeout(SEND|REPLY) before MsgSend for hang; (2) ClockCycles per-call latency vs real-time budget = deadline oracle; (3) replay finding on fresh server, delta-minimise server history to short case; dcmd resolver program printing real devctl values on target.
- Gaps: no kernel/syspage fuzz, only resmgr msgs; needs SanCov-built server for coverage; no real CVE found; TCG-only timing.

## mimimoneydev/qnx-chronoscope  (MIT, 72 files)
- Opened: README.md, target/README.md, .github/workflows/ci.yml, chronoscope/{model,kernel,audit,autopilot}.py (headers/structure only), importers.py (def list), tree.
- Implemented (host, stdlib Python 3.11 + tomllib): TOML system model, discrete-event QNX scheduler sim (256 prio, PI on MsgSend, APS, sporadic, SMP runmask), audit with scored findings + qnx_reference, autopilot patch search that re-simulates, importers for traceprinter/slog2info/pidin + reconcile, HTML reports, 69 tests.
- QNX side: target/ C probe, resmgr, mkifs buildfile; README states NOT compiled and NOT run on QNX, no real traceprinter capture included.
- Simulated: everything (traces are synthetic; "reconciliation" verified only vs traceprinter-compatible export).
- Reimplement: (1) deterministic counterfactual fix search (patch set, re-simulate, accept only if KPIs improve); (2) PI rules as documented (boost at send, no revert on reply, FIXED_PRIORITY, AID_PRIORITY clamp) as audit rules; (3) parse traceprinter/pidin into job records and diff vs model.
- Gaps: model fidelity unvalidated against hardware; no on-target data; honest table of unverified claims.

## skye-cqu/qnx-test-farm  (MIT, 22 files)
- Opened: README.md, orchestrator/console.py, tests/runner.sh, tree, LICENSE head.
- Implemented: N parallel QEMU guests, serial-over-TCP driver with TFQ7_* framed markers, host HTTP file server for injection (guest curl), guest runner.sh emits framed JSON, HTML report; tests t_posix, t_msgs (name_attach/MsgSend), t_sched (SchedSet, SCHED_NOAGE), fs_net.sh. Claims 8/8 pass on QEMU 8.2.2 TCG, boot ~7s.
- Planned: aarch64 lane (blocked on BSP), snapshot/restore, AI planner, flaky quarantine.
- Runs: tests on QNX guest; orchestrator on host. Nothing simulated.
- CI: none (.github absent); no unit tests of orchestrator; evidence dir referenced but not in repo.
- Reimplement: (1) framed BEGIN/END markers over serial to avoid prompt parsing; (2) private copy of golden image per instance; (3) guest pulls binaries via curl from host server over SLIRP.
- Gaps: tiny, no tests/CI, no timeouts/crash taxonomy beyond exit code.

## backburner036-prog/qnx-buildfile-studio  (Apache-2.0, 68 files)
- Opened: README.md, scripts/qnx-build.mjs (head), src/validator/rules.ts (rule docs R01-R28), tree.
- Implemented: TS/React/Vite web app; tokenizer+parser; 28 validator rules; safe autofix (R01,R06,R27); --analyze (host size, gzip estimate, ELF e_machine check R28, mkifs-style file search); mkifs wrapper; 188 tests (vitest) claimed.
- Real runs claimed: 4 samples built by mkifs, booted in QEMU -kernel; networking/driver samples: vtnet0 not up (pci-server issue, disclosed).
- Host only for analysis; mkifs/QEMU need SDP. No CI (.github absent).
- Reimplement (in Python): (1) buildfile lint rules (single bracket group, unknown attrs, dup target paths, missing host file, boot block count, wrong-CPU ELF); (2) mkifs search-path resolution (MKIFS_PATH, QNX_TARGET/$PROCESSOR subdirs) to size the image pre-build; (3) ELF e_machine check, 62=x86-64.
- Gaps: no image introspection post-mkifs (dumpifs), no runtime check; requires Node.

## bartoszmilewski-engineeringsupport/qnx-plc  (MIT + THIRD_PARTY_NOTICES, 89 files)
- Opened: README.md, Makefile, src/common/supervise.h, src/common/plc_shm.h, src/common/plc_access.c (head), src/iomgr/main.c (grep), image/secpol-plc.txt (grep), tree.
- Implemented (claimed done, with numbers): scan (timer pulse, SCHED_FIFO, jitter), /dev/plc/io resmgr with watchdog and safe-state on client death, plant sim, supervisor w/ exp-backoff+crash-loop give-up via procmgr_event_notify_add, web HMI, Modbus TCP, secpol type enforcement (10/10 attacks refused), load test (0 late scans, trace-verified), boot 4.2 s.
- Runs on QNX (qcc, -lsecpol, resmgr); host builds run only pure-C unit tests (11 test files, `make test`). Sim plant is simulated by design.
- CI: none; tests Makefile-run.
- Reimplement: (1) restart policy as pure C no-OS-call module testable on host (supervise.h); (2) seqlock shm ring writer with no syscalls for RT-to-observer telemetry; (3) resmgr watchdog pulse above scan prio, drop outputs on close_ocb/hang, per-op permission checked against secpol.
- Gaps: not a dev tool; no fuzz of Modbus; hung-iomgr window ~220 ms disclosed.

## Marc-Dvci/Patchbay  (MIT, 111 files)
- Opened: README.md, .github/workflows/tests.yml, driver/core/pb_vring.c (head), driver/qnx/pb_vpci.c (head), patchbay/faults.py (head), docs/results/fault_matrix.md, tree.
- Implemented: DDK I2C and SPI master drivers over virtio PCI (split ring, INTx, deadlines); Python vhost-user backend simulating BNO055/SHT3x/MCP3008; fault injection (nak/unplug/corrupt/stuck/delay/error, seeded); fault matrix 16/16 against unmodified QNX samples; web patch panel; recorded replay mode.
- QNX: i2c-virtio/spi-virtio/pb_vpci in guest (qcc, libi2c-master, libio-spi, libpci). Host: Python back end, QEMU 11.1.3 vhost-user. C core also built on host and tested vs independent Python device.
- CI: strong (ruff, mypy, ASan/UBSan C tests, Playwright+axe, mutation check, shellcheck, CodeQL); QNX build not in CI.
- Reimplement: (1) portable C core with no OS calls + host shim, cross-tested vs Python model; (2) seeded fault plan with narrow targeting and "next transfer after clear" verification; (3) record JSONL session and replay it for no-QNX demos.
- Gaps: needs QEMU vhost-user-i2c/spi, heavy; two buses only; aarch64 claimed buildable, not shown.
