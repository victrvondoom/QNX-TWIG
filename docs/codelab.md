# Codelab: add live, guarded A/B experiments to a QNX 8.0 control loop

**Time:** about 30 minutes. **You need:** QNX SDP 8.0 (free non-commercial licence),
a QNX 8.0 target (QEMU image made with `mkqnximage`, or a Raspberry Pi), and
ssh access to it. **You will build:** a 500 Hz loop whose filter you can switch
live, A/B test with valid statistics, and that rolls itself back when a
variant overruns its deadline.

---

## 1. Build for the target

```bash
source ~/qnx800/qnxsdp-env.sh
```

```bash
make -C target ARCH=x86_64
```

Use `ARCH=aarch64le` for a Raspberry Pi. You get `twigd`, `twigctl`,
`sensorfuse`, `twigbench` and `libtwig.a` in `target/build/<arch>/`.

## 2. Copy to the target and start the server

```bash
scp target/build/x86_64/* root@<target>:/tmp/twig/
```

On the target:

```bash
cd /tmp/twig && ./twigd -o /tmp/twig-events.jsonl &
```

`twigd` calls `name_attach("twig")`, so it appears under `/dev/name/local/twig`.
It creates the read-only flag table `/dev/shmem/twig` and starts a 10 ms
timer that sends pulses into its own `MsgReceive()` loop.

## 3. Run the real-time loop

```bash
./sensorfuse -p 50 -b 1500 &
```

```bash
./twigctl clients
```

```bash
./twigctl flags
```

`sensorfuse` runs at `SCHED_FIFO` priority 50 with a 1500 µs per-cycle budget.
It registered five flags with their schema: `filter`, `pf_particles`, `gate`,
`ema_alpha` and `kf_q`. Read the declaration at the top of
`target/demo/sensorfuse.c`: **the application owns the schema**, and nothing
outside it can ever be set.

## 4. Add Twig to your own loop (the whole API)

```c
#include <twig/twig.h>

static const twig_decl_t FLAGS[] = {
    { .key = "mode", .type = TWIG_ENUM, .nvariants = 2, .def = 0,
      .variants = { "classic", "fast" } },
};

twig_app_t app = { .app = "myloop", .period_ns = 1000000, .budget_ns = 300000,
                   .window_cycles = 50, .nflags = 1, .flags = FLAGS };
twig_t *t = twig_open(&app);              /* at init: MsgSend REGISTER */

for (;;) {
    twig_cycle_begin(t);                   /* safe point: 1 atomic load  */
    if (twig_get(t, 0) == 1) fast(); else classic();
    twig_metric(t, error * error);         /* optional quality metric    */
    twig_cycle_end(t);                     /* ClockCycles timing         */
    clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);
}
```

Link with `target/build/<arch>/libtwig.a`. In the cycle, no call blocks and
nothing allocates. When a telemetry window closes, the library sends one
`MsgSendPulse()`, which never waits for `twigd`.

## 5. Change a value live

```bash
./twigctl set filter kalman
```

```bash
./twigctl set ema_alpha 300
```

The change takes effect at the next `twig_cycle_begin()`, never in the middle
of a cycle. In a second shell, watch it:

```bash
./twigctl watch set window
```

## 6. Try to break it (admission control)

```bash
./twigctl validate filter ema lstm
```

```bash
./twigctl validate filter ema kalman blocks=3 block_ms=10 guard=0
```

Both are refused, and every reason is listed. These checks are C code inside
`twigd`. A person, a script or an AI planner gets exactly the same answer.

## 7. Run an A/B experiment

```bash
./twigctl set filter ema
```

```bash
./twigctl start filter ema kalman id=ab1 blocks=30 block_ms=500 washout=50 guard=3
```

`twigd` builds 15 pairs of 500 ms blocks; each pair is CT or TC, chosen by a
seeded random draw. Block boundaries come from its timer pulse. The first 50
cycles after every switch are excluded from the statistics, but never from
the guardrail.

On the host, watch the verdict form live:

```bash
scp root@<target>:/tmp/twig-events.jsonl . && python3 host/twig_analyze.py twig-events.jsonl --follow
```

The always-valid p-value tells you when it's safe to stop early.

## 8. Watch the guardrail work

```bash
./twigctl set pf_particles 50000
```

```bash
./twigctl start filter ema particle id=bad blocks=10 block_ms=500 guard=3
```

The particle filter overruns the 1500 µs budget. After 3 misses in a window,
the client sends a BREACH pulse. `twigd` handles it at priority 50 (pulse
priority inheritance), sets `filter` back to `ema`, latches `particle` and
aborts the experiment. The `rollback` event records `handler_prio`. The
`rollback_applied` event records `latency_us`, measured from the first missed
deadline until the loop runs the safe variant again. Try to re-run it:

```bash
./twigctl set filter particle
```

This is refused until you run `./twigctl clear filter`.

## 9. Kill the supervisor

```bash
./twigctl clear filter && ./twigctl set filter kalman && slay twigd
```

Within one window, `sensorfuse` reports that it fell back to its declared
defaults: no supervisor, no experiment.

## 10. Let an AI plan the experiment (host)

```bash
cd host && python3 -m twig --target root@<target> plan "is kalman better than what runs now? kill it fast if it overruns"
```

The planner (Sarvam by default) sees the live flag catalog and QNX knowledge
notes, and proposes a spec. `twigd` validates it **on the target**. If
rejected, the planner gets the reasons and revises. Add `--rules` to plan
offline without an LLM, and `--start` to run the accepted spec.

## 11. Report

```bash
python3 -m twig report twig-events.jsonl -o report.html
```

The report is a single self-contained HTML page: per-window p99 coloured by
arm, rollback markers, per-block metric bars, verdicts and guardrail events.
