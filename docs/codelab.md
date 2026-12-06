# Codelab: add live, guarded A/B experiments to a QNX 8.0 control loop

**Time:** about 30 minutes, plus 15 for a QNX virtual machine if you have no
board. **You need:** QNX SDP 8.0 (free non-commercial licence), a QNX 8.0
target (a QEMU image made with `mkqnximage`, as in step 0, or a Raspberry Pi),
and ssh access to it. **You will build:** a 500 Hz loop whose filter you can switch
live, A/B test with valid statistics, and that rolls itself back when a
variant overruns its deadline.

**Grounding.** Every step runs on QNX. The outputs quoted below come from
real runs on QNX 8.0 virtual machines, x86_64 under QEMU/KVM and aarch64le
under QEMU (emulated ARM), committed in [`evidence/qnx/`](evidence/qnx/) and
marked **QNX VM**. A virtual machine is a real QNX system but not hardware, so
your timings will differ. Outputs from the Linux simulation are marked
**SIMULATION**.

## 0. Get a QNX 8.0 target in 15 minutes (no board needed)

These are the steps that produced the committed QNX evidence, on Ubuntu 24.04
under WSL2 on Windows. Any Linux host with SDP 8.0 works the same way.

1. Install SDP 8.0 with the QNX Software Center. For an ARM virtual machine,
   also install `com.qnx.qnx800.target.qemuvirt` (it provides
   `startup-qemu-virt`) and `com.qnx.qnx800.target.driver.virtio.devb`
   (it provides `devb-virtio`; without it the image boots but cannot mount its
   disk). In the Software Center, filter the **Available** tab by
   `Virtualization Drivers` to find the second one.
2. Install QEMU on the host:

   ```bash
   sudo apt install -y qemu-system-x86 qemu-system-arm qemu-utils bridge-utils net-tools
   ```

3. Build and boot the image. x86_64 uses KVM when `/dev/kvm` exists, so it is
   fast; aarch64le is fully emulated, so it is slow but shows the ARM build:

   ```bash
   source ~/qnx800/qnxsdp-env.sh && mkdir -p ~/qnxvm && cd ~/qnxvm && mkqnximage --type=qemu --arch=x86_64 --ssh-ident=$HOME/.ssh/id_ed25519.pub --run
   ```

   For ARM use `~/qnxvm-arm` and `--arch=aarch64le`.
4. If the VM gets a `169.254.x.x` address, the host has no DHCP server on the
   bridge (`dnsmasq` is not installed). Give it a fixed address on the QNX
   console, in the bridge's subnet (here `br0` was `172.31.1.1/24`):

   ```bash
   ifconfig vtnet0 172.31.1.2 netmask 255.255.255.0
   ```

5. From the host, check that ssh works with your key:

   ```bash
   ssh root@172.31.1.2 uname -a
   ```

   **QNX VM:** `QNX noname 8.0.0 2026/10/30-09:09:47EDT x86pc x86_64`, and
   for ARM `... QEMU_virt aarch64le`.

To stop a VM, run `pkill -f qemu-system-x86_64` (or `qemu-system-aarch64`) on
the host.

---

## 0b. Fast path: the whole codelab in one command

If you only want the result, this builds, deploys, runs steps 3, 7, 8 and 11
on the target and collects the evidence:

```bash
source ~/qnx800/qnxsdp-env.sh
```

```bash
TARGET=root@<target> ARCH=x86_64 scripts/evidence.sh
```

No QNX yet? Run `scripts/evidence.sh` with no `TARGET` to rehearse on Linux
(SIMULATION). The steps below do the same thing by hand, so you see each
part.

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

First, size a particle filter that needs about twice the budget **on this
board**. Boards differ, so a fixed number would not reliably overrun:

```bash
PF=$(./sensorfuse -b 1500 -H 200) && echo $PF
```

The calibration details go to stderr. The particle count goes to stdout.

```bash
./twigctl set pf_particles $PF
```

```bash
./twigctl start filter ema particle id=bad blocks=10 block_ms=500 guard=3
```

The particle filter overruns the 1500 µs budget, and the client sends a
BREACH pulse. A new configuration is in *warm-up* for its first 12 windows,
and during warm-up a single miss is enough; after that, `guard=3` misses in
one window are. `twigd` handles the pulse at priority 50 (pulse priority
inheritance). It restores `filter=ema` and the `pf_particles` default, latches
the bad values and aborts the experiment. Look at the two events:

```bash
grep -E '"ev":"rollback(_applied)?"' /tmp/twig-events.jsonl
```

- `rollback` has `mode` (`warmup`, `window`, `budget` or `predictive`) and
  `handler_prio`. On QNX `handler_prio` should be 50: that is the
  priority-inheritance evidence.
- `rollback_applied` has `latency_us`, from the first missed deadline until
  the loop runs the safe variant again.

**QNX VM (x86_64):** `guard-pf` was rejected by the guardrail with a rollback
latency of 3 679 µs, and `handler_prio` was **50** in all 52 rollback events:
pulse priority inheritance at work. **QNX VM (aarch64le, emulated):** the same
verdict, `handler_prio` 50, latency 4 500.7 µs (an emulated CPU, so the
number says nothing about ARM hardware). Files:
[`demo-qnx-x86_64-qemu/`](evidence/qnx/demo-qnx-x86_64-qemu/) and
[`demo-qnx-aarch64le-qemu/`](evidence/qnx/demo-qnx-aarch64le-qemu/).

**SIMULATION** rehearsal, for comparison: 47 580 particles, `mode: warmup`,
`latency_us` 2396.9. `handler_prio` was 0, because linux-sim has no priority
inheritance.

Try to re-run it:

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

```bash
python3 -m twig verify twig-events.jsonl
```

checks the hash chain of the whole log.

## 12. Share your result with another engineer (TWIG Exchange)

Package the experiment, with its on-target evidence, as one file:

```bash
cd host && python3 -m twig exchange preview ../twig-events.jsonl --exp ab-kalman
```

```bash
cd host && python3 -m twig exchange create ../twig-events.jsonl --exp ab-kalman --publisher your-handle
```

The preview lists every field that leaves your machine. Local paths, hosts,
IPs and secrets are removed from your text. Raw per-window telemetry stays
out unless you pass `--include-raw`.

Your colleague checks and imports the file. Nothing runs:

```bash
python3 -m twig exchange verify tc1-XXXX.twig-capsule.json
```

```bash
python3 -m twig exchange import tc1-XXXX.twig-capsule.json
```

The verdict is recomputed from the disclosed ledger events, and the platform
(QNX or simulation) is read from the ledger. To find out whether it holds on
their own target:

```bash
python3 -m twig exchange compat latest --device default
```

```bash
python3 -m twig exchange reproduce latest --as ana
```

The reproduction is an ordinary run: its start waits for an approver, and
twigd's admission control and guardrail decide. Only a local result is local
evidence ([EXCHANGE.md](EXCHANGE.md)).

## 13. Checklist: did you really run it on QNX?

| Step | Evidence | File in `scripts/evidence.sh` output |
|---|---|---|
| 1 | qcc build | `build.log`, `provenance.txt` (`platform=qnx`, compiler) |
| 2 | QNX target | `uname.txt`, `pidin-info.txt` |
| 3–5 | the loop runs, flags change only at safe points | `events.jsonl` (`client`, `set`, `window`) |
| 7 | an A/B verdict | `report.md` row `ab-kalman` |
| 8 | the rollback, handled at the loop's priority | `events.jsonl` `rollback.handler_prio`, `rollback_applied.latency_us`; `report.md` |
| 8 | the latch | `console.txt`, step 5 refusal |
| 11 | ledger integrity | `ledger.json` (`ok`, `anchored`) |
| – | cost of the safe points | `twigbench.json` |

