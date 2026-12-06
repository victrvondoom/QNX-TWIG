# Why did the deadline miss? Kernel-trace root cause (scenario T)

TWIG already **detects** a threatened deadline, **rolls back** on the target and
**records** it in a hash-chained ledger. This layer adds **explain**: when a
cycle misses its deadline on QNX, a QNX kernel trace shows which threads ran
on the loop's CPU instead of the loop, at what priority, for how long, and
whether the loop was preempted (READY) or blocked (for example in SEND/REPLY,
which is IPC). The explanation is tied to the ledger line by `seq` and hash.

> **Status, stated plainly.** The target code compiles `-Werror` with gcc and
> clang on **linux-sim**, where `TraceEvent()` is a no-op stub. The parser
> and the attribution are tested on **synthetic** traceprinter text written
> by hand from the QNX documentation. **No real QNX kernel trace has been
> captured or parsed yet**, and the QNX branch of the C code has **not been
> compiled with `qcc`** (no SDP was available while it was written). Until
> scenario T runs on a QNX target, nothing here is QNX evidence.

## How it works

1. **Markers in the trace (target C).** `target/include/twig/trace.h` defines
   three QNX user event codes and the exact strings:

   | Code | Written by | When | String |
   |---|---|---|---|
   | 410 `TWIG_TRACE_MISS` | libtwig, **in the loop thread** | `twig_cycle_end()` measured a cycle over budget | `twig miss app=… win=… cyc=… gen=… dur_ns=… budget_ns=… prio=…` |
   | 411 `TWIG_TRACE_ROLLBACK` | twigd | right after the `rollback` ledger line is written | `twig rollback app=… key=… from=… to=… mode=… win=… gen=… seq=… h=<16 hex>` |
   | 412 `TWIG_TRACE_APPLIED` | twigd | right after the `rollback_applied` ledger line | `twig applied app=… gen=… latency_us=… seq=… h=<16 hex>` |

   Each is one `TraceEvent(_NTO_TRACE_INSERTUSRSTREVENT, code, str)`. They
   run only on the miss and rollback paths: a cycle that meets its deadline
   does no extra work. (A treatment that overruns every cycle pays one
   `snprintf` and one non-blocking kernel call per missed cycle until the
   guardrail rolls it back.) The codes are checked against the SDP's own
   `_NTO_TRACE_USERFIRST`/`_NTO_TRACE_USERLAST` with a `_Static_assert` in
   `libtwig/twig.c`, because the docs do not state those values. If the
   SDP's `<sys/trace.h>` lacks `_NTO_TRACE_INSERTUSRSTREVENT` or the range
   names, the markers compile away (`TWIG_HAVE_KTRACE` 0) rather than break
   the build, so the verified QNX demo cannot be lost to this feature; scenario
   T then reports that no markers were found. Both builds are checked on
   linux-sim. `target/tests/unit_test.c` checks the exact strings.

2. **Capture (scenario T, `host/twig/scenarios.py`).** On QNX the script
   starts `tracelogger` in the background, runs `ecu_thermal` with the MPC
   feature at about 50 % of the budget and `twigload` (priority 60, 3 ms
   bursts, pinned to the loop's CPU, the stimulus of scenario D), lets the
   guardrail roll back, waits for `tracelogger` to finish and prints the
   trace with `traceprinter`. It leaves `trace.kev`, `trace.txt`,
   `trace.out` (which tools ran, exit codes), `pids.txt` (pid and name of
   twigd, the ECU and the load, from the shell's `$!`) next to the usual
   evidence. TwigBench then writes `why.json` and `why.md`.

3. **Attribution (`host/twig/kev.py`, `python3 -m twig why`).** For each miss
   marker, the missed cycle ran over `[t − dur_ns, t]` on the CPU that wrote
   the marker (`dur_ns` and the trace timestamps both come from
   `ClockCycles()`). The loop is the thread running on that CPU at `t`. The
   parser rebuilds each CPU's run timeline from `THREAD :THRUNNING` events (a
   thread runs until the next THRUNNING on that CPU), the loop's own state
   intervals (READY, SEND, REPLY, …), interrupt time and the loop's kernel
   calls inside the window, and ranks the other threads by the time they ran
   while the loop was READY. The cause is one of:
   - `preemption`: e.g. `pid 4200 (twigload) tid 1 prio 60 ran 3.10 ms of the 4.50 ms cycle (budget 2.00 ms) while the loop (prio 40) was ready`;
   - `overrun`: the loop itself ran longer than the budget (the treatment's own work);
   - `blocked`: the loop was blocked, e.g. `blocked in IPC (REPLY)`;
   - `undetermined`: the trace does not cover at least 90 % of the cycle, or nothing in it explains the miss.

   With `--events events.jsonl`, each miss is tied to the ledger `window`
   line with the same `app` and window id (and the rollback that followed),
   each rollback marker to the ledger line with its `seq` whose hash starts
   with the marker's `h`, and the chain is verified. Unknown lines are
   counted and ignored, never guessed at.

On linux-sim there is no kernel trace: the script records
`skipped: no kernel trace here` and the four trace criteria of T are
INCONCLUSIVE (`kernel trace needs QNX`). The scenario can never PASS off
QNX: the platform is read from twigd's own `twigd_start` event, and a test
runs the script's trace branch with stand-in tools on linux-sim to check that
it still stays INCONCLUSIVE.

## Commands on QNX

With the SDP environment sourced on the host and a QNX 8.0 target reachable
over ssh as root (tracelogger must run as root):

```bash
source ~/qnx800/qnxsdp-env.sh
cd host
python3 -m twig bench build --platform qnx --arch x86_64
python3 -m twig bench doctor --target root@<qnx-ip>       # "trace_tools": what the SDP has for the target
python3 -m twig bench run T --target root@<qnx-ip> --arch x86_64
```

`bench run` copies `tracelogger` and `traceprinter` from
`$QNX_TARGET/<arch>/{usr/sbin,usr/bin,sbin,bin}` when the SDP has them (an
image made with `mkqnximage` may not); the script prefers the target's own.
If the target has no `traceprinter`, `trace.kev` comes back and TwigBench
tries a host `traceprinter` (`$QNX_HOST/usr/bin` or `PATH`). Then:

```bash
D=../results/twigbench/qnx-<stamp>/T
python3 -m twig why $D/trace.txt --events $D/events.jsonl --names $D/pids.txt --markdown
```

By hand on the target (what the script runs):

```sh
tracelogger -w -n 0 -s 9 -f /tmp/trace.kev &     # wide events, no buffer limit, 9 s
# ... run the loop and the load ...
wait
traceprinter -n -f /tmp/trace.kev -o /tmp/trace.txt
```

Open `trace.kev` in the Momentics IDE System Profiler as an independent check
of what `twig why` reports: this is the first thing to do with the first
real trace.

## Verified, and not verified

| | Status |
|---|---|
| Target builds `-Werror` with gcc and clang, and with ASan/UBSan, on linux-sim; `make check` passes, including the marker strings | **verified on host** |
| QNX branch of the C code (`TraceEvent`, `<sys/trace.h>`, user code range) | **not compiled**: written against the QNX 8.0 docs only; `qcc` was not available |
| Parser and attribution | **tested on synthetic fixtures** (`host/tests/test_kev.py`): documented example lines, preemption, overrun, IPC blocking, partial coverage, junk lines, 32-bit timestamp wrap, ledger ties |
| Scenario T on linux-sim | runs; **INCONCLUSIVE** by design |
| Scenario T on QNX, a real `.kev`, real `traceprinter` output | **not done** |

Uncertainties the first QNX run must settle:
- the numeric user event range (the `_Static_assert` will say at compile time);
- that user string events are recorded by `tracelogger` in its default mode
  without extra class setup, and how long a string may be;
- the exact `traceprinter` text of a user string event in 8.0 (the docs'
  example is `USREVENT:EVENT:12 STR:"My Event"`), of wide-mode thread events
  (the docs list `pid, tid, priority, policy` but not their labels; the
  parser accepts `prio:`, `priority:` or `pri:`, otherwise priority is
  "unknown" except the loop's own, which its marker carries), and of thread
  name events;
- that `-n 0` with `-s 9` logs for 9 s, and whether linear mode drops events
  with the default 64 buffers on a busy target;
- that a preempted thread gets a THREADY event (the READY/blocked split
  relies on it; without state events the report says so);
- where the SDP keeps `tracelogger`/`traceprinter` for the target, and
  whether it has a host `traceprinter`;
- the timestamp base: the parser assumes `t:` is the low 32 bits of
  `ClockCycles()` (with the high bits from `CONTROL :TIME`) and that
  `TRACE_CYCLES_PER_SEC` converts it, as for `dur_ns`.

## Sources (QNX 8.0 documentation, qnx.com/developers/docs/8.0)

- `TraceEvent()`: `com.qnx.doc.neutrino.lib_ref/topic/t/traceevent.html`
- User class `_NTO_TRACE_USER`: `com.qnx.doc.sat/topic/events_User_class.html`
- Proactive tracing (user events, traceprinter example): `com.qnx.doc.neutrino.sys_arch/topic/trace_PROACTIVE.html`
- `tracelogger`: `com.qnx.doc.neutrino.utilities/topic/t/tracelogger.html`
- `traceprinter`: `com.qnx.doc.neutrino.utilities/topic/t/traceprinter.html`
- Using traceprinter and interpreting the output: `com.qnx.doc.sat/topic/datainterpretation_Using_traceprinter.html`
- Thread class events: `com.qnx.doc.sat/topic/events_Thread_class.html`
- Event data in fast and wide modes: `com.qnx.doc.sat/topic/kercall_table_Events.html`
