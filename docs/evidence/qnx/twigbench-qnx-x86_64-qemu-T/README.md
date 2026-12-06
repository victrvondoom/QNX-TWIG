# Scenario T on QNX 8.0: why did the deadline miss? (kernel trace)

**QNX evidence.** Built with `qcc` (`gcc_ntox86_64` 12.2.0, SDP 8.0.6) and run
on QNX 8.0.0 x86_64 in a QEMU/KVM virtual machine (`T/uname.txt`), on
2026-12-06, from commit `82e532d` (the author's checkout reported 1 modified
file, not identified). A virtual machine, **not a hardware board**.

    python3 -m twig bench run T --target root@<vm-ip> --arch x86_64

## What happened

`ecu_thermal` (100 Hz, SCHED_FIFO priority 40, 2 ms budget) ran its MPC
feature while `twigload` ran 3 ms CPU bursts at priority 60 on the same CPU,
and `tracelogger` recorded the QNX kernel trace (`T/trace.kev`, printed by
`traceprinter` into `T/trace.txt.gz`).

- One cycle missed its deadline: **4.31 ms** against a 2 ms budget.
- libtwig wrote a user string event into the kernel trace on that miss, and
  twigd wrote one after each rollback ledger line and after the rollback was
  applied (`USREVENT` 410, 411, 411, 412: grep `twig` in the trace).
- The guardrail rolled `ctl` and `mpc_horizon` back on the target (ledger
  seq 12 and 13); the safe values were running 5.7 ms after the miss.
- **`twig why` names the cause:** `pid 757785 (twigload) tid 1 prio 60 ran
  3.02 ms of the 4.31 ms cycle (budget 2.00 ms) while the loop (prio 40) was
  ready.` The loop itself ran 1.28 ms. [`T/why.md`](T/why.md)
- Each rollback marker in the trace names its ledger line by `seq` and hash
  prefix, and all three match; the ledger verifies and is anchored.

The 3.02 ms was also recomputed independently of `twig why`, with a 20-line
script over the raw `THRUNNING` lines of CPU 0 in the missed cycle:
twigload 3.021 ms, ecu_thermal 1.277 ms, procnto 0.016 ms.

## As run, and re-judged: read this

The run itself reported **FAIL** (`as-run-summary.json`,
`T/as-run-verdict.json`, `T/as-run-why.*`): "no miss marker in the trace".
The markers were there. The parser had been written from the documentation's
one example (`USREVENT:EVENT:12 STR:"My Event"`) and did not accept the real
line, which pads the fields and appends the string's words:

    t:0xd2a641e08c CPU:00 USREVENT        :EVENT:410          STR:"twig miss app=ecu_thermal win=6 ...", d0:0x67697774 d1:...

After the fix (`host/twig/kev.py`, `_USR_STR`), the same files were judged
again on the host with the same criteria (`bench.collect` + `bench.judge`):
**PASS**, in `summary.json`, `T/verdict.json` and `T/why.*`. Nothing from the
target was changed. `host/tests/test_kev.py` now reads this trace and fails
with the old parser.

## Files

`T/trace.kev` is the raw kernel trace: open it in the Momentics System
Profiler to check the attribution yourself. `T/trace.txt.gz` is
`traceprinter -n` of it (gzipped; `twig why` reads it as is). `T/pids.txt`
names the three processes. In `as-run-summary.json` the author's home
directory was replaced by `$HOME`.
