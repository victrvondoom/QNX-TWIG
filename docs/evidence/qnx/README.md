# QNX evidence: the demo on QNX 8.0 (x86_64, QEMU/KVM virtual machine)

**This is QNX evidence.** The target code was compiled with `qcc` from QNX
SDP 8.0.6 and run on QNX 8.0.0 (`QNX noname 8.0.0 2026/10/30 x86pc x86_64`).
The QNX system is a virtual machine built with `mkqnximage --type=qemu` and
run under QEMU with KVM on a Windows PC (WSL2, AMD CPU, 2 virtual CPUs, 1 GB).
**It is not a hardware board.** The timing numbers are therefore those of a
virtualised QNX: they show that the mechanism works on QNX, not what latency a
real ECU would see.

Produced on 2026-12-06 by the author with:

    source ~/qnx800/qnxsdp-env.sh
    TARGET=root@<vm-ip> ARCH=x86_64 scripts/judge.sh --no-browser

from commit `321e461` with 0 modified files (`provenance.txt`).

| Folder | What it is |
|---|---|
| [`demo-qnx-x86_64-qemu/`](demo-qnx-x86_64-qemu/) | the evidence package `scripts/evidence.sh` fetched back from the QNX target, unchanged except as noted below |
| [`twigbench-qnx-x86_64-qemu/`](twigbench-qnx-x86_64-qemu/) | scenarios A–K on the same VM: **10 PASS, 0 FAIL, 2 INCONCLUSIVE** (E: heavy tail stayed inside the miss budget; K: could not switch uid) |
| [`twigbench-qnx-x86_64-qemu-K-rerun/`](twigbench-qnx-x86_64-qemu-K-rerun/) | scenario K re-run after its QNX fix: **PASS** (another uid's commands refused, as reported by `ConnectClientInfo()`) |
| [`demo-qnx-aarch64le-qemu/`](demo-qnx-aarch64le-qemu/) | **the same demo built for ARM** (`qcc` `gcc_ntoaarch64le`, 0 warnings) and run on QNX 8.0 aarch64le in QEMU's `virt` board with an **emulated** Cortex-A57: all checks pass, `handler_prio` 50 on all 52 rollbacks. Emulated CPU, so its timings mean nothing for hardware |
| [`scorecard-aarch64le/`](scorecard-aarch64le/) | the scorecard for the ARM run: **15 PASS, 0 FAIL, 1 SKIPPED (browser), 0 BLOCKED** |
| [`twigbench-qnx-x86_64-qemu-T/`](twigbench-qnx-x86_64-qemu-T/) | scenario T, **kernel-trace root cause**: the QNX kernel trace names `twigload` (priority 60, 3.02 ms of the 4.31 ms missed cycle) as the cause; **PASS** after a parser fix, FAIL as run (both committed, explained in its README) |
| [`scorecard/`](scorecard/) | `scripts/judge.sh`'s scorecard for that run (**15 PASS, 0 FAIL, 1 SKIPPED (browser, by `--no-browser`), 0 BLOCKED**) and its logs |

## What only QNX could show, and what it shows

| Check (from [QNX_TARGET_VERIFICATION.md](../../QNX_TARGET_VERIFICATION.md)) | Result | Where |
|---|---|---|
| Builds with `qcc` | `gcc_ntox86_64` 12.2.0, **0 warnings** (the first build needed two fixes, both committed: `msg_t` clashed with QNX's own type, and a signed/unsigned compare) | `demo-qnx-x86_64-qemu/build.log` |
| Runs on QNX | `uname` says QNX 8.0.0; `pidin info` is real | `uname.txt`, `pidin-info.txt` |
| Rollback runs at the application's priority (pulse priority inheritance) | `handler_prio` is **50** (= `TWIG_PRIO`) in all 52 rollback events, including the `guard-pf` rollbacks (seq 1855, 1856). On linux-sim it is 0. | `events.jsonl` |
| The guardrail rejects the unsafe treatment on the target | `guard-pf`: **REJECT_TREATMENT_GUARDRAIL**; a new experiment with it is refused ("treatment previously tripped the guardrail") | `report.md`, `console.txt` |
| Timing from `ClockCycles()` | `cycles_per_sec` 3 410 763 460 (the host CPU's clock), not the simulation's 1 000 000 000 | `twigbench.json` |
| The ledger is intact | hash chain of 1 875 events, 1 chain, anchored, head `08b03013…`; also re-verified independently of the demo, and an edited copy is detected | `ledger.json`, `scorecard/SCORECARD.md` |

## Numbers (virtualised QNX: indicative only)

| | QNX 8.0 in QEMU/KVM | linux-sim, for comparison |
|---|---|---|
| Safe-point overhead p50 / p99 | 21 ns / 464 ns | 134 ns / 1 587 ns |
| `MsgSend` round trip p50 / p99 | 1.9 µs / 42.8 µs | 31.6 µs / 74.7 µs |
| Rollback, twigbench (first miss → safe variant running), p50 / max | 1 594 µs / 1 674 µs (50/50 trials succeeded) | see `docs/evidence/sim/demo-linux-sim/` |
| Rollback, sensorfuse `guard-pf` | 3 679 µs | |
| `ab-kalman` (ema → kalman, 10 pairs) | metric −65.4 %, p = 0.0022; p99 6.2 → 6.1 µs; verdict **BETTER_BUT_LATENCY_UNPROVEN** (latency not proven within the margin, so not shipped) | |

## Not shown by this run

- **Hardware.** No board was used; a Raspberry Pi or other target is the next step.
- **Scenarios A–K** were run separately: see [`twigbench-qnx-x86_64-qemu/`](twigbench-qnx-x86_64-qemu/).
- **aarch64**: built and run later the same day on an emulated ARM VM: see [`demo-qnx-aarch64le-qemu/`](demo-qnx-aarch64le-qemu/).
- **A/A calibration** runs were not part of this package.

## Redaction

In the text logs (`build.log`, `provenance.txt` and `scorecard/*.log`) the
author's home directory was replaced by `$HOME`. Nothing else was changed:
`events.jsonl`, the file the hash chain covers, is byte-for-byte as fetched
from the target, and the binary SHA-256 values in `provenance.txt` are as
recorded.

The scorecard's `ab-kalman` row says "not proven on a simulation". That
wording was a scorecard bug: the package is from QNX. It was fixed after this
run (commit `af940a8`), and the scorecard is kept exactly as it was printed.
