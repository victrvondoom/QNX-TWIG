# 3-minute demo video script

Record on a QNX 8.0 target (a QEMU image made with `mkqnximage`, or a
Raspberry Pi). A recording made on linux-sim must say "SIMULATION" on screen
for the whole video.

The video follows `scripts/demo.sh`, so what is shown is exactly what the
evidence package records. Use three panes:
- the target shell running the demo;
- on the target, `TWIG_EVENTS=/tmp/twig-evidence/out/events.jsonl twigctl watch rollback rollback_applied set exp_start exp_end`;
- the host.

Run it with:

```bash
TARGET=root@<ip> ARCH=x86_64 scripts/evidence.sh
```

You can also run the steps of `demo.sh` by hand on the target.

## Recording checklist (QNX virtual machine on a Windows PC)

This is the setup that produced the committed QNX evidence
([codelab step 0](codelab.md#0-get-a-qnx-80-target-in-15-minutes-no-board-needed)).

1. Boot the x86_64 VM (KVM, so the timings are sensible) and set its address
   on the QNX console: `ifconfig vtnet0 172.31.1.2 netmask 255.255.255.0`.
2. Open three windows side by side: the QNX console, an ssh session to the
   target for the watch pane, and the Ubuntu host for `scripts/evidence.sh`.
3. Say once, on screen or aloud: "QNX 8.0 in a virtual machine, not a hardware
   board". The video must not suggest a board.
4. Keep it under 3 minutes and upload it to YouTube as public or unlisted,
   as the Devpost rules require.

| Time | Screen | Say |
|---|---|---|
| 0:00–0:15 | `uname -a` and `pidin info` on the target | "A new algorithm is pushed into a running real-time loop on QNX 8.0. It will blow its deadline. Watch the QNX target take it back out by itself, and prove it." |
| 0:15–0:40 | Step 1: twigd starts, then `sensorfuse -p 50 -P 2000 -b 1500`, `twigctl clients`, `twigctl flags`, and the twigbench summary | "This is a 500 Hz SCHED_FIFO radar-fusion loop with a 1.5 ms budget. It declares its own flags and safe values. twigd is a single-threaded MsgReceive server, found with name_attach. The safe-point check costs this much per cycle: here are twigbench's numbers on this board." |
| 0:40–1:20 | Step 2: `twigctl start filter ema kalman id=ab-kalman blocks=20 block_ms=500 washout=50`, with the watch pane showing the block switches | "EMA against Kalman, in randomised paired switchback blocks. A QNX timer pulse drives the block boundaries, and a flag only changes between two cycles." Then show the `ab-kalman` row of `report.md`: "The tracking error, the p-value, the always-valid p-value, and p99 latency for both arms. The verdict comes from statistics, not from a person." |
| 1:20–1:50 | Step 3: `sensorfuse -b 1500 -H 200` prints a particle count; `twigctl set pf_particles N`; `twigctl start filter ema particle id=guard-pf ...` | "A particle filter, sized on this board to need twice the cycle budget. From now on the script sends no command." |
| 1:50–2:25 | Step 4: the watch pane shows `rollback` (mode `warmup`), `exp_end` aborted, and `rollback_applied` with `latency_us` | "The first treatment cycle missed its deadline. twigd rolled it back at the next safe point, on the target, with no host involved. The rollback was handled at priority 50, the loop's own priority, through pulse priority inheritance: `handler_prio` shows it. And here is the measured time from the miss to the safe variant running." |
| 2:25–2:45 | Step 5: `twigctl validate filter ema particle ...` is refused with its reason | "The bad value is latched. Nothing can re-apply it, whether a person, a script or an AI planner, until an operator clears it." |
| 2:45–3:00 | On the host: `ledger.json` (`ok`, `anchored`), `report.html` (before and after), `provenance.txt` | "Every event is in a hash-chained ledger, which the host verifies against the head twigd reported. The report and the commit and binary hashes come from this run." |

## Optional segment: TWIG Exchange (host, about 40 s)

Record it after the main video, or as a separate clip. Unless the capsule was
made from a QNX run, the screen must say SIMULATION.

| Screen | Say |
|---|---|
| Console → **Exchange**: "share my last experiment" (typed or spoken); the preview; **Confirm** | "The result leaves as a capsule that carries its own ledger evidence. You see exactly what is shared before anything is created." |
| On a second installation: **Import**, then the capsule page with its badge, trust ladder and *Separate questions* | "The recipient's console recomputes the verdict from the evidence and reads the platform from the ledger. It says plainly what is checked and what cannot be proven." |
| Edit one number in the file and import it again: refused | "Change a number and the capsule is refused." |
| **Check compatibility** → **Reproduce** → the approval card | "Reproducing it is an ordinary guarded run: it waits for an approver, and the target's own guardrail decides. Knowledge travels; safety authority stays local." |
