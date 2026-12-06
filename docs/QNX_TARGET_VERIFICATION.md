# QNX target verification

**Status: steps 1–4 done on a QNX 8.0 virtual machine; no hardware.** On 2026-12-06 the target code was built with `qcc` (SDP 8.0.6,
x86_64, 0 warnings) and the demo ran on QNX 8.0 in a QEMU/KVM virtual machine.
Every check in step 3 passed, and scenarios A–K (step 4) gave 11 PASS,
0 FAIL, 1 INCONCLUSIVE (K after a re-run). The same day the code was built for
aarch64le (0 warnings) and the demo passed every step-3 check on an emulated
ARM QNX VM. The evidence is committed in
[`docs/evidence/qnx/`](evidence/qnx/) and logged in section 7. Nothing has run
on a hardware board.
Every other target-side result comes from the Linux simulation build and is
labelled `linux-sim`.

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

Warnings are enabled but not fatal for the QNX build, so a build shows every
warning instead of stopping at one. The first build (SDP 8.0.6) needed two
fixes, recorded as findings Q1 and Q2 in ENGINEERING_FINDINGS.md: `msg_t`
clashed with QNX's own type, and a signed/unsigned compare. The QNX-specific
paths (`_client_info`, `sched_curpriority`, `SIGEV_PULSE_INIT`, `name_open`)
compiled as written. Record any further change as a finding.

## 2. A target

- **QEMU/x86_64**: build an image with `mkqnximage`, which ships with SDP 8.0
  (`mkqnximage --help`). Enable ssh, and copy nothing: TwigBench copies the
  binaries itself. What worked for the first run (WSL2 Ubuntu 24.04 on
  Windows):

  ```bash
  mkdir -p ~/qnxvm && cd ~/qnxvm && mkqnximage --type=qemu --arch=x86_64 --ssh-ident=$HOME/.ssh/id_ed25519.pub --run
  ```

  The VM did not get an address by DHCP there (it fell back to
  169.254.x.x). The host bridge `br0` was 172.31.1.1/24, so a fixed address
  was set on the QNX console, and must be set again after each boot:

  ```bash
  ifconfig vtnet0 172.31.1.2 netmask 255.255.255.0
  ```
- **QEMU/aarch64le (emulated ARM)**: the same with `--arch=aarch64le`. It
  needs two more SDP packages from the QNX Software Center:
  `com.qnx.qnx800.target.qemuvirt` (for `startup-qemu-virt`) and
  `com.qnx.qnx800.target.driver.virtio.devb` (for `devb-virtio`; without it
  the image boots but cannot mount `/dev/hd0`). The ARM CPU is emulated, so
  this shows the ARM build working on QNX, not ARM timings.

  ```bash
  mkdir -p ~/qnxvm-arm && cd ~/qnxvm-arm && mkqnximage --type=qemu --arch=aarch64le --ssh-ident=$HOME/.ssh/id_ed25519.pub --run
  ```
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
| 2026-12-06 | QNX 8.0.0 (`2026/10/30` build), x86_64, QEMU/KVM virtual machine made with `mkqnximage`, 2 vCPUs, 1 GB; host WSL2 on Windows, AMD CPU at 3.41 GHz | 8.0.6 (qcc `gcc_ntox86_64` 12.2.0) | pass, 0 warnings, after fixes Q1 and Q2 (commit `321e461`) | demo: all step-3 checks pass (`handler_prio` 50 on all 52 rollbacks; `guard-pf` REJECT_TREATMENT_GUARDRAIL and latched; ledger ok and anchored); scorecard 15 PASS, 0 FAIL, 0 BLOCKED. Scenarios A–K (commit `a017b5e`): 10 PASS, 0 FAIL, 2 INCONCLUSIVE (E: 1 miss in 64 windows, inside the budget; K: no uid switch on QNX). K re-run after the fix (commit `d03a994`): PASS, another uid refused (`last_uid` 65534). Scenario H: `handler_prio` 40 = the ECU's priority | [`docs/evidence/qnx/`](evidence/qnx/) |
| 2026-12-06 | QNX 8.0.0 (`2026/10/30` build), **aarch64le**, QEMU `virt` board with an emulated Cortex-A57 (TCG, no KVM) made with `mkqnximage --arch=aarch64le`, 2 CPUs, 1 GB; same host | 8.0.6 (qcc `gcc_ntoaarch64le` 12.2.0) | pass, 0 warnings, no changes (commit `5fb819a`) | demo: all step-3 checks pass (`handler_prio` 50 on all 52 rollbacks; `guard-pf` REJECT_TREATMENT_GUARDRAIL and latched; ledger ok and anchored, 1 362 events); scorecard 15 PASS, 0 FAIL, 0 BLOCKED. Emulated CPU: timings not meaningful. Scenarios not run on this VM | [`docs/evidence/qnx/demo-qnx-aarch64le-qemu/`](evidence/qnx/demo-qnx-aarch64le-qemu/) |
| 2026-12-06 | QNX 8.0.0, x86_64, the QEMU/KVM VM above | 8.0.6 (qcc `gcc_ntox86_64` 12.2.0) | pass, no errors, with the kernel-trace markers (commit `82e532d`) | scenario T: kernel trace recorded with `tracelogger -w`, 4 TWIG markers in it; as run FAIL (parser did not accept the real `USREVENT` line), re-judged PASS after the fix: `twigload` prio 60 ran 3.02 ms of the 4.31 ms missed cycle while the loop (prio 40) was ready, confirmed by an independent count | [`docs/evidence/qnx/twigbench-qnx-x86_64-qemu-T/`](evidence/qnx/twigbench-qnx-x86_64-qemu-T/) |
