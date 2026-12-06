# The demo on QNX 8.0 for ARM (aarch64le, emulated in QEMU)

**This is QNX evidence for the ARM build.** The target code was compiled with
`qcc` (`gcc_ntoaarch64le` 12.2.0, SDP 8.0.6) and run on QNX 8.0.0 for
aarch64le (`QNX noname 8.0.0 2026/10/30 QEMU_virt aarch64le`). The QNX system
is a virtual machine built with `mkqnximage --type=qemu --arch=aarch64le` and
run by QEMU's `virt` board with an emulated Cortex-A57 (2 CPUs, 1 GB).

**It is not a hardware board, and the ARM CPU is emulated** (QEMU TCG on an
x86 PC, no KVM). It shows that the same source builds for ARM and that the
mechanisms work on QNX for ARM. **Its timing numbers mean nothing for real ARM
hardware**: an emulated CPU is many times slower and much noisier than a real
one (the `MsgSend` round trip here is about 50 times the x86 VM's).

Produced on 2026-12-06 from commit `5fb819a`, 0 modified files, with:

    source ~/qnx800/qnxsdp-env.sh
    TARGET=root@<vm-ip> ARCH=aarch64le scripts/judge.sh --no-browser

The scorecard for this run is in [`../scorecard-aarch64le/`](../scorecard-aarch64le/):
**15 PASS, 0 FAIL, 1 SKIPPED (browser, by `--no-browser`), 0 BLOCKED**.

## What it shows

| Check | Result | Where |
|---|---|---|
| Builds with `qcc` for ARM | `gcc_ntoaarch64le` 12.2.0, **0 warnings**, no code changes needed | `build.log`, `provenance.txt` |
| Runs on QNX for ARM | `uname` says QNX 8.0.0 `aarch64le`; `pidin info` shows 2 Cortex-A57 CPUs | `uname.txt`, `pidin-info.txt` |
| Rollback runs at the application's priority (pulse priority inheritance) | `handler_prio` is **50** (= `TWIG_PRIO`) in all 52 rollback events, including sensorfuse's `filter` rollback (seq 1349) | `events.jsonl` |
| The guardrail rejects the unsafe treatment | `guard-pf`: **REJECT_TREATMENT_GUARDRAIL**, then latched ("treatment previously tripped the guardrail") | `report.md`, `console.txt` |
| On-target rollback | 50/50 timed trials succeeded | `twigbench.json` |
| Timing from `ClockCycles()` | `cycles_per_sec` 62 500 000 (the ARM generic timer of QEMU's `virt` board) | `twigbench.json` |
| The ledger is intact | 1 362 events, 1 chain, anchored, head `8b58eaa8…`; re-verified independently, and an edited copy is detected | `ledger.json`, `../scorecard-aarch64le/SCORECARD.md` |

## Numbers (emulated ARM: not meaningful for hardware)

| | QNX 8.0 aarch64le, emulated | QNX 8.0 x86_64, QEMU/KVM |
|---|---|---|
| Safe-point overhead p50 / p99 | 240 ns / 6 096 ns | 21 ns / 464 ns |
| `MsgSend` round trip p50 / p99 | 103 µs / 342 µs | 1.9 µs / 42.8 µs |
| Rollback, twigbench, p50 / max | 2 519 µs / 2 871 µs (50/50) | 1 594 µs / 1 674 µs (50/50) |
| `ab-kalman` (ema → kalman, 10 pairs) | metric −57.0 %, p = 0.029; **BETTER_BUT_LATENCY_UNPROVEN** | metric −65.4 %, p = 0.0022; same verdict |

## Not shown

- **Hardware.** No ARM board was used; a Raspberry Pi 4 or a Graviton
  instance running QNX is the next step for real ARM timings.
- **Scenarios A–K** were not run on the ARM VM (they ran on the x86_64 VM).

## Redaction

In the text logs (`build.log`, `provenance.txt` and the scorecard's `*.log`)
the author's home directory was replaced by `$HOME`. Nothing else was
changed: `events.jsonl` is byte-for-byte as fetched from the target, and the
binary SHA-256 values in `provenance.txt` are as recorded. The scorecard's
`tampered-events.jsonl` (a deliberately edited copy) is not committed, as for
the x86_64 run.
