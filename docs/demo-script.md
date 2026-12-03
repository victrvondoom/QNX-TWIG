# 3-minute demo video script

Record on a QNX 8.0 target (QEMU or Raspberry Pi). Use three panes: target
shell, `twigctl watch`, and the host browser. Everything shown must be live.

| Time | Screen | Say |
|---|---|---|
| 0:00–0:15 | Title, then `uname -a` on the target showing QNX 8.0 | "Choosing which version of real-time code to ship usually means guessing offline. QNX-Twig measures it live, inside the running loop, and rolls back anything that misses its deadline." |
| 0:15–0:35 | `./twigd &`, `./sensorfuse -p 50 -b 1500 &`, `./twigctl flags` | "A 500 Hz SCHED_FIFO radar-fusion loop. It declares its own flags and safe values. twigd is a single-threaded MsgReceive server found via name_attach." |
| 0:35–0:55 | `./twigctl set filter kalman` while `twigctl watch set window` scrolls | "Flags change only at a cycle boundary, and cost one atomic load when nothing changes." |
| 0:55–1:15 | `python3 -m twig plan "..."` showing a rejection, revision and acceptance | "An AI planner proposes the experiment. The authority is C code on the target: it rejected the first spec and listed why." |
| 1:15–1:45 | `twigctl start filter ema kalman ...` and `twig_analyze --follow` | "Paired switchback blocks driven by a QNX timer pulse. The always-valid p-value says when we can stop early: Kalman wins on tracking error, and p99 latency is non-inferior." |
| 1:45–2:20 | `twigctl start filter ema particle ...` with `twigctl watch rollback` | "A variant that blows the 1.5 ms budget. The breach pulse is handled at the loop's own priority, and the value is rolled back and latched. Here is the measured rollback latency." |
| 2:20–2:40 | `slay twigd`; `sensorfuse` log shows the fallback | "Kill the supervisor, and the loop falls back to its declared safe defaults." |
| 2:40–3:00 | Open `report.html`; show `twigbench.json` and `provenance.txt` | "All numbers come from twigbench on this target, with the commit and binary hashes recorded." |
