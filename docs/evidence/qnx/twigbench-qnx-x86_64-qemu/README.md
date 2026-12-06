# QNX evidence: scenarios A–K on QNX 8.0 (x86_64, QEMU/KVM virtual machine)

**This is QNX evidence, from a virtual machine, not a board.** TwigBench
built the target code with `qcc` (SDP 8.0.6), copied it to the same QNX 8.0.0
VM as the demo (`../README.md`), ran each scenario there and fetched the raw
evidence back. Produced on 2026-12-06 by the author with:

    cd host && python3 -m twig bench run all --target root@<vm-ip> --arch x86_64

from commit `a017b5e` with 0 modified files. Every scenario's `uname.txt`
says QNX 8.0.0, and twigd itself reports `platform: qnx` in each ledger.

**10 PASS, 0 FAIL, 2 INCONCLUSIVE.** Each scenario's ledger was re-verified
independently after the run (12/12 intact hash chains). `summary.md` has every
criterion with its evidence.

| | Result on QNX | Note |
|---|---|---|
| A, B, C, D, F, F2, G, H, I, J | **PASS** | |
| H: rollback with no host in the loop | **PASS** | the rollbacks ran at `handler_prio` **40**, the ECU application's own priority, through pulse priority inheritance (in the linux-sim run it is 0) |
| G: IPC pressure | **PASS** | 400 000 forged pulses rejected, coalesced into 401 ledger lines; twigd answered 5/5 status calls during the flood |
| D: burst interference | **PASS** | the interference caused a deadline miss under SCHED_FIFO and the warm-up layer rolled back |
| E: heavy-tail stress | **INCONCLUSIVE** | the heavy tail caused 1 miss in 64 windows, below the miss budget, so no rollback was required and none happened. The predictive layer saw `heavy_tail` (ξ up to 0.49) and correctly did not act on it. This is the documented limit of finding T2: rare misses inside the budget are allowed |
| K: command authorisation | **INCONCLUSIVE** here; **PASS** on re-run | the scenario could not switch to another uid on QNX (it only knew Linux's `setpriv`). After the fix (`on -u` on QNX) it was re-run alone and passed: [`../twigbench-qnx-x86_64-qemu-K-rerun/`](../twigbench-qnx-x86_64-qemu-K-rerun/) |

The timings are those of a virtual machine and are indicative only.

In the text logs the author's home directory was replaced by `$HOME`; the
ledgers (`*/events.jsonl`) are byte-for-byte as fetched. `summary.md` records
the compiler as the first line of `qcc -V` ("targets available in …"); the
build was `gcc_ntox86_64` 12.2.0, as in the demo's `build.log`. That recording
bug is fixed (finding Q4).
