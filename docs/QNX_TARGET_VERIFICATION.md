# QNX target verification

**Status: BLOCKED.** No QNX SDP 8.0 licence, `qcc` or QNX system was
available. Nothing in this repository has been compiled with `qcc` or run on
QNX. Every target-side result so far comes from the Linux simulation build
and is labelled `linux-sim`.

This page is the checklist that turns "FIXED BUT NOT TARGET-VERIFIED" into
"FIXED AND VERIFIED ON QNX". Each step is automated. A person only has to
provide the licence and a machine.

## 1. Build with qcc

```bash
source ~/qnx800/qnxsdp-env.sh
```

```bash
make -C target ARCH=x86_64
```

For a Raspberry Pi 4, use `ARCH=aarch64le` instead.

Warnings are enabled but not fatal for the QNX build, so the first build
shows every warning instead of stopping at one. The QNX-specific code paths have not been
compiled yet, so the first build may need small fixes in:
- `twigd.c` `authorized()`: the `struct _client_info` / `_cred_info` field names;
- `handler_prio()`: `sched_curpriority`;
- the `SIGEV_PULSE_INIT` arguments;
- `name_open` flags.

Record any change as a finding.

## 2. A target

- **QEMU/x86_64**: build an image with `mkqnximage`, which ships with SDP 8.0
  (`mkqnximage --help`). Enable ssh, and copy nothing: TwigBench copies the
  binaries itself.
- **Raspberry Pi 4**: use the QNX Everywhere image with ssh enabled.

You need root over ssh with key authentication (`ssh -o BatchMode=yes root@<ip> true` must succeed).

## 3. The demo evidence package (one command)

```bash
TARGET=root@<ip> ARCH=x86_64 scripts/evidence.sh
```

This builds with `qcc` into `build.log`. It copies twigd, twigctl,
sensorfuse, twigbench and `scripts/demo.sh` to `/tmp/twig-evidence` on the
target and runs the demo there. It then fetches the output into
`results/evidence-qnx-<stamp>/` and adds:
- `ledger.json`: the `twig verify` result plus the anchor check;
- `report.md` and `report.html`;
- `provenance.txt`: commit, modified files, compiler, binary SHA-256.

The README lists every file. The rehearsal of the same package on linux-sim
is committed in `docs/evidence/sim/demo-linux-sim/` for comparison.

Check, in order:
1. `provenance.txt` has `platform=qnx` and `git_dirty_files=0`.
2. `uname.txt` says QNX and `pidin-info.txt` is real.
3. In `events.jsonl`, the `guard-pf` `rollback` event has `handler_prio`
   equal to `TWIG_PRIO` (50). This is the pulse priority-inheritance check.
   On linux-sim it is 0.
4. `report.md` shows `ab-kalman` with a verdict and `guard-pf` as
   `REJECT_TREATMENT_GUARDRAIL`, with its rollback latency.
5. `ledger.json` has `"ok": true, "anchored": true`.

If the particle filter does not overrun on a fast board, raise
`TWIG_OVER_PCT`, for example `TWIG_OVER_PCT=300 TARGET=... scripts/evidence.sh`.
The calibration it used is in `calibration.jsonl`.

## 4. Run the scenarios on QNX

```bash
cd host && python3 -m twig bench doctor --target root@<ip>
```

```bash
cd host && python3 -m twig bench run all --target root@<ip> --arch x86_64
```

TwigBench copies the QNX binaries and scenario scripts to `/tmp/twigbench` on
the target, runs them there, and copies the raw evidence back to
`results/twigbench/qnx-<stamp>/`. Every result records the platform reported
by twigd itself (`twigd_start.platform`), so a QNX run cannot be mistaken for
a simulation run or the other way round.

Compare against the simulation:

```bash
cd host && python3 -m twig bench compare results/twigbench/qnx-<stamp> ../docs/evidence/sim/twigbench-linux-sim
```

## 5. What a QNX run must show (and the simulation cannot)

| Check | Why only QNX can show it | Evidence |
|---|---|---|
| Rollback runs at the client's priority | Pulse priority inheritance does not exist in the simulation | `rollback.handler_prio` equals the application's priority (scenario H, `TWIG_PRIO`) |
| Cycle timing from `ClockCycles()` | The simulation uses `CLOCK_MONOTONIC` | window `max_ns` and `p99_ns`; twigbench overhead |
| Interference reproduces under SCHED_FIFO | Linux in a VM preempts differently | scenario D misses; `twigload -p` priorities above and below the application |
| Pulse pool exhaustion behaves as assumed (EAGAIN) | The simulation maps it to socket backpressure | scenario G, `pulses_dropped` |
| `ConnectClientInfo` returns the right euid | Emulated with SO_PEERCRED | scenario K needs another uid on the target (`su`/`setuid` helper; the scenario reports INCONCLUSIVE otherwise) |
| `_PULSE_CODE_DISCONNECT` on client death | Emulated from socket EOF | scenario J |
| Safe-point overhead | Timing is platform-specific | `twigbench -o out.json` (old suite: `scripts/target-run.sh`) |

## 6. The original evidence suite

`scripts/target-run.sh` runs the sensorfuse-based suite
(`scripts/on-target.sh`): A/A calibration runs, the Kalman A/B, a guardrail
trip and twigbench. It still works and complements TwigBench:

```bash
TARGET=root@<ip> ARCH=x86_64 scripts/target-run.sh
```

## 7. Result log

| Date | Target | SDP | Build | Scenarios | Evidence |
|---|---|---|---|---|---|
| – | – | – | not built | not run | – |
