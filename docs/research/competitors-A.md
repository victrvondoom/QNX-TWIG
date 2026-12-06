# comp-A: competitor audit (read via shallow git clone through the session proxy; `gh api` was blocked 403 for these repos, so git clone of default branch was used instead). All 6 reachable.
Date 2026-12-06. Only files listed under "Opened" were actually read.

## 1. thegoodengineers/qnx-porter (branch main, 2930 files, mostly generated results/ports)
- Opened: README.md, LICENSE, docs/LIMITATIONS.md, qnx_porter/{linuxisms,hang,crash}.py, .github/workflows/test.yml; listed tests/ (26 files), qnx_porter/ sizes (~3.7k lines py).
- Licence: Apache-2.0. CI: pytest + pyflakes + CLI smoke on ubuntu (host only; no QNX in CI).
- Implemented: qcc cross-build loop, rule-based Linux-ism fixes (one patch per change), LLM patch step kept only if qcc rebuild passes, Rust crates, crash/hang diagnosis, RT latency bench, MCP server, SARIF, selftest/replay.
- Planned/absent: real hardware (none), QNX 7.x, newer pins (2024 pins published only), 19 libs register no tests, 5 build-only.
- QNX vs host: builds+tests run on QNX 8.0 in QEMU (x86_64 KVM; aarch64 emulated) over ssh; host does patching/orchestration; `selftest`/`replay` simulate (host compiler / committed records).
- Techniques: (1) header->identifier-pattern->replacement-hint rule table for Linux-isms (epoll, eventfd, endian.h, sys/X.h aliases, removed itoa); (2) hang watcher: background shell snapshots `pidin -F "%a %b %N %J %B %K"` + `tracelogger -s 2` N s before test timeout, writes to file not ssh, summarised host-side via traceprinter; (3) crash path: collect dumper `.core` from /data/var/dumper, backtrace with SDP gdb, auto-fix printf("%s",NULL).
- Gaps: heavy (needs SDP+qcc+QEMU), results are 2024 pins, no stdlib-only core, ssh-quirk workarounds (QNX sh `case` parse, fd inheritance) worth copying as lessons.

## 2. DmitriyTopka/qnx-blueprint (branch main, 231 files)
- Opened: README.md (head, Limits), LICENSE, blueprint/{secpol,kev,ipc}.py (headers), .github/workflows/ci.yml; listed tests/ (19 test files + 45 recorded data files), blueprint/ sizes (~4.1k lines py).
- Licence: Apache-2.0. CI: unittest on recorded traces, ubuntu+windows, replays all demo scenarios, PyPI clean-install matrix incl. macOS.
- Implemented: YAML architecture contract; .kev parser; MsgSend/Receive/Reply reconstruction; checks (forbidden edges, latency budgets, cycles, trace-loss, trace-mode); contract -> QNX secpol channel-connect policy and policy-vs-contract compare; `init` from healthy trace; record over ssh with fault injection; JUnit, Perfetto, MCP, HTML report.
- Experimental/limited: priority-inversion check (few real systems), QEMU timing inflated, whole trace in memory, needs `tracelogger -w`, blocked-before-trace reads need pidin.
- QNX vs host: trace capture + secure-image enforcement on QEMU x86_64 and aarch64; analysis pure-Python on any host (stdlib-ish, no SDP).
- Techniques: (1) pure-python .kev reader (text header to TRACE_HEADER_END, 16-byte LE events, CB/CC/CE multipart assembled per CPU); (2) per-CPU "last RUNNING thread" attribution for kernel-call events, rebuilding channel/connection/txn graph from ChannelCreate/ConnectAttach/MsgSend/Receive/Reply; (3) fail-closed secpol parser + contract->policy generation; trace-loss detection from buffer sequence gaps.
- Gaps: no live pidin/state snapshot beyond demo, no core/crash, no porting; strongest overlap with any trace-analysis feature we build.

## 3. suganthikannan093-hue/qnxray (branch main, 89 files)
- Opened: README.md, LICENSE, cli/qnxray/{analyze,trace,pidin}.py, agent/qnxray-resmgr.c (head); listed cli/tests (test_ai, test_core), repo tree.
- Licence: MIT. CI: none (no .github dir); badge claims "15 unit tests".
- Implemented: pidin/agent//dev/qnxray snapshot sources, priority-inversion heuristic (SEND/REPLY/MUTEX blocked on lower-prio owner + mid-prio RUNNING thread), traceprinter text parser -> per-CPU timeline, AI/offline explain, `fix --verify` (qcc rebuild + rerun, 3.2 s -> 0.5 s), VS Code extension, CI exit codes 0/1/2/3. ~950 lines py + 2 small C files.
- Planned (README Roadmap): hardware validation, mutex inversion via PRIO_INHERIT, multi-CPU lanes, .kev import, generic latency probe.
- QNX vs host: live capture/verify on QEMU target; `--target mock` simulates with hand-written fixtures; pidin.py itself says its fixtures are "hand-written ... not captured" (parser unvalidated vs real 8.0 output).
- Techniques: (1) tiny on-target C agent emitting JSON snapshot from /proc + devctl; (2) resmgr at /dev/qnxray giving each open() its own snapshot buffer via extended OCB; (3) inversion = blocked waiter + owner max prio < waiter + third thread in between runnable, plus exit-code CI gate.
- Gaps: heuristic only, thin tests, no CI, AI-dependent narrative, claims unverified from repo alone.

## 4. Arham-Begani/Forze_IDE (branch qnx-studio; forze-suite/packages/qnx/)
- Opened: packages/qnx/README.md, src/{rules,target,cli,toolchain}.ts (partial), assets/forze-rt-probe.c (head), root LICENSE, .github/workflows/{qnx-sdp,ci}.yml (head); listed test/ (4 files), examples/. Rest of the IDE not audited.
- Licence: MIT (repo root). CI: ci.yml runs package unit tests+typecheck; qnx-sdp.yml installs SDP on a runner (secrets-based myQNX login), verify-rules/build/QEMU boot (manual/path-triggered).
- Implemented: 21 Linux-ism regex rules each with a C probe compiled by real qcc (`verify-rules`), readiness score 0-100, safe `--fix` rewrites, SARIF, qcc error explainer, pidin/slog2info parsers over ssh, deploy+run, SCHED_FIFO periodic-wakeup latency probe (p50/p99/p99.9/max, histogram, loaded).
- Planned/unclear: AI-drafted fixes depend on Forze AI service; Pi 5 target claimed but not evidenced in files I read.
- QNX vs host: scan/explain/parsers are host TS; build, target probe, RT probe run on real qcc/QEMU; TS (Node 22), not stdlib Python.
- Techniques: (1) rule-validation-by-compiler: every rule ships a minimal probe that must fail under qcc, so rules are only "error" if QNX rejects them; (2) RT probe: SCHED_FIFO thread, clock_nanosleep TIMER_ABSTIME, ClockPeriod/SYSPAGE read, lower-prio SCHED_RR spinners, one JSON line out; (3) one-shot ssh script with `@@section` markers parsed host-side (pidin + slog2info).
- Gaps: shallow regex line matching, comment-stripped lines only; small test set (~300 lines).

## 5. Basekick-Labs/rtcollector-qnx (branch main, 102 files)
- Opened: README.md (head), LICENSE, src/core/ring.c (head), src/qnx/cpu.c (head), src/core/sched.h (grep), .github/workflows/ci.yml (head); listed tests/ (13 C tests + shell), src sizes (~8.5k lines C).
- Licence: Apache-2.0 (+NOTICE, vendored libyaml 0.2.5 with licence). CI: host build on ubuntu+macOS, clang-format, cppcheck, ASan+UBSan, TSan on ring; QNX build only locally.
- Implemented: C collector with YAML config, inputs (internal, cpu, mem, processes, trace via dlopen of libtracelog/libtraceparser, app metrics via resmgr), lock-free multi-output ring, outputs stdout/Arc (msgpack+zstd+HTTP)/MQTT codec, scheduler, release scripts. "Pre-alpha".
- QNX vs host: QNX inputs run on Pi 4 aarch64 and x86_64 QEMU; core+outputs unit-tested on macOS/Linux; QNX-only files are cpu/mem/processes/trace/rmgr.
- Techniques: (1) per-core CPU % from procnto idle threads: ClockTime(ClockId(1,tid)) for tids 1..ncpu, no root and no message to procnto; (2) RT-safe ring: power-of-2 buffer, pre-touch every page at init, atomic head/tail, per-output claims; (3) dlopen optional QNX libs so the binary runs without them and reports input "unavailable", plus qnx-validate.sh cross-checking against pidin/CPU hog.
- Gaps: telemetry only (no analysis/diagnosis), CPU hotplug unhandled, needs libcurl/zstd, out of scope for stdlib-Python tool except ideas.

## 6. Automationbot24x7/replygate (branch main, 36 files)
- Opened: README.md, LICENSE, .github/workflows/replygate.yml, tool/replygate/{analyze,capture,mapper}.py (heads), README Limits; listed tool/tests/test_scenarios.py, examples/traces (9 real .kev), tool/ sizes (~940 lines py).
- Licence: Apache-2.0. CI: unittest on committed real traces + baseline PASS + candidate gate (demo meant to fail, continue-on-error), ubuntu, no QNX needed.
- Implemented: `check` (TOML rules must_not_wait_on / may_wait_on, min_requests, budget_us, baseline compare; exit 0/1/2/3), `map` (per server: hold time, nested waits, two-way waits, starter allowlist TOML), `capture` (ssh: tracelogger -w around scenario, scp back), HTML+JSON report, codelab, brake C fixture.
- Limits (stated): hand-off replies make INCONCLUSIVE, mutex/condvar waits not followed, only wide-mode x86_64 verified, aarch64 not.
- QNX vs host: traces recorded on QNX 8.0 (QEMU x86_64); analysis stdlib Python 3.11 on host; no simulation.
- Techniques: (1) reply-path model: nested sync send by the thread holding a request before its reply = forbidden wait (queue time and pulses excluded); (2) INCONCLUSIVE tri-state instead of false PASS on dropped buffers/cut-off requests/hand-off; (3) `map` auto-generates a starter allowlist contract that freezes current behaviour.
- Gaps: narrow (one defect class), no secpol, no porting, no crash/hang; closest in spirit to blueprint, both share kev-parse approach we can implement independently.

## Cross-cutting notes
- All six: QEMU or hosted only (rtcollector also Pi 4, qnxray/Forze claim Pi). None in-repo prove on-device results beyond their own docs.
- Common core we can reimplement stdlib-only: .kev reader + message-passing graph, pidin parser, Linux-ism rule table, tri-state (PASS/FAIL/INCONCLUSIVE) verdicts, ssh capture wrapper.
