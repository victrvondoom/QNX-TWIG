# Demo scenarios: a simulated software-defined-vehicle ECU

The demo application is `target/demo/ecu_thermal.c`, a battery-thermal
controller for a simulated vehicle ECU. It runs at 100 Hz with a 2 ms
per-cycle budget and 20-cycle telemetry windows, and declares four flags:

| Flag | Type | Default | Meaning |
|---|---|---|---|
| `ctl` | enum `pid`, `mpc` | `pid` | control law; `mpc` is the new feature under test |
| `mpc_horizon` | int 4…50000 | 32 | MPC prediction horizon: the cost knob (≈ 1.3 ms at 3200 on the development VM) |
| `fan_curve` | enum `eco`, `std`, `boost` | `std` | fan policy |
| `telemetry` | bool | false | extra telemetry |

`target/demo/twigload.c` provides interference: CPU bursts, and pulse floods
aimed at twigd. The plant is a thermal model, not a real vehicle. Nothing
here is a claim about a production ECU.

Each scenario is a POSIX `sh` script run **on the target** (or on the Linux
simulation build). It uses only `twigd`, `twigctl`, `ecu_thermal` and
`twigload`, and leaves raw evidence in its output directory:
- `events.jsonl`: twigd's hash-chained ledger;
- `app.out`: the application's exit summary;
- `ctl-*.json`, `final_*.json`: twigctl replies, including the anchored ledger head;
- `uname.txt`, `console.txt`;
- `verdict.json`.

The pass/fail criteria (`host/twig/scenarios.py`) read only that evidence,
so one definition judges both a QNX run and a simulation run. A criterion can
be PASS, FAIL or INCONCLUSIVE (the platform did not reproduce the
precondition). A scenario's verdict is the worst of its criteria.

```bash
make -C target PLATFORM=linux-sim
```

```bash
cd host && python3 -m twig bench run all --platform linux-sim
```

```bash
cd host && python3 -m twig bench run all --target root@<qnx-ip>
```

Use `bench run A C H` for a subset and `bench list` to list the scenarios.
On QNX, build the target first with `make -C target ARCH=<arch>`.

The committed results are in [`docs/evidence/sim/twigbench-linux-sim/`](evidence/sim/twigbench-linux-sim/summary.md),
from commit `434d1af` with
0 dirty files. They are
**SIMULATION, not QNX evidence**. QNX results: *none yet*
(QNX_TARGET_VERIFICATION.md).

## A. Normal operation

**Configuration and stimulus.** Stable baseline ECU workload with known execution characteristics.

**Expected behaviour.** Windows flow continuously, no deadline misses at baseline, no rollbacks, ledger intact.

**Pass/fail criteria**

- telemetry windows flow ✅
- no telemetry loss ✅
- no deadline misses at baseline ✅
- no rollback ✅
- ledger verifies and matches the anchored head ✅

**Command.** `python3 -m twig bench run A [--target HOST]`

**linux-sim result: PASS.** 30 windows, 0 misses, max cycle 17 µs, rollbacks: none. Evidence: [`A/`](evidence/sim/twigbench-linux-sim/A/verdict.json)

**QNX result:** not run.

## B. Feature enablement at a cycle boundary

**Configuration and stimulus.** Enable the optional model-predictive cooling feature while the loop runs.

**Expected behaviour.** The new value is picked up at the next safe point, the feature runs, nothing is rolled back, and the application's view never changes inside a cycle.

**Pass/fail criteria**

- set accepted ✅
- picked up within two periods ✅
- feature ran ✅
- view never changed mid-cycle ✅
- no rollback ✅
- feature still enabled at the end ✅
- ledger verifies ✅

**Command.** `python3 -m twig bench run B [--target HOST]`

**linux-sim result: PASS.** 41 windows, 0 misses, max cycle 760 µs, rollbacks: none. Evidence: [`B/`](evidence/sim/twigbench-linux-sim/B/verdict.json)

**QNX result:** not run.

## C. Gradual performance degradation

**Configuration and stimulus.** Raise the MPC horizon step by step so the deadline margin shrinks.

**Expected behaviour.** The target rolls the feature back on its own once the risk is too high (predictive or deterministic layer), restores pid, and refuses to re-enable the tripped value.

**Pass/fail criteria**

- feature rolled back by the target ✅
- pid restored ✅
- tripped value cannot be re-applied ✅
- no telemetry loss ✅
- ledger verifies ✅

**Command.** `python3 -m twig bench run C [--target HOST]`

**linux-sim result: PASS.** 86 windows, 1 misses, max cycle 2953 µs, rollbacks: ctl by warmup, mpc_horizon by warmup. Evidence: [`C/`](evidence/sim/twigbench-linux-sim/C/verdict.json)

**QNX result:** not run.

## D. Burst interference

**Configuration and stimulus.** A higher-priority competing process pinned to the ECU's CPU runs 3 ms bursts every 20 ms while the feature computes for about 1 ms per cycle.

**Expected behaviour.** Bursts that land inside a cycle's compute phase show up as deadline misses; once they exceed the miss budget the deterministic layer rolls the optional feature back. (Bursts that only delay a cycle's start are release jitter, which twig does not measure.)

**Pass/fail criteria**

- interference reproduced ✅
- feature protected ✅
- no telemetry loss ✅
- ledger verifies ✅

**Command.** `python3 -m twig bench run D [--target HOST]`

**linux-sim result: PASS.** 57 windows, 1 misses, max cycle 3985 µs, rollbacks: ctl by warmup, mpc_horizon by warmup. Evidence: [`D/`](evidence/sim/twigbench-linux-sim/D/verdict.json)

**QNX result:** not run.

## E. Heavy-tail stress

**Configuration and stimulus.** The MPC solver's effort becomes Pareto-distributed (shape 1.8): rare, very long cycles.

**Expected behaviour.** The predictive model reports a heavy tail (or dependence) and does not act on a Gumbel fit outside its domain; the deterministic layers roll the feature back.

**Pass/fail criteria**

- predictive layer acts only with a valid model ✅
- feature protected ✅
- ledger verifies ✅

**Command.** `python3 -m twig bench run E [--target HOST]`

**linux-sim result: PASS.** 76 windows, 3 misses, max cycle 3455 µs, rollbacks: ctl by budget, mpc_horizon by budget. Evidence: [`E/`](evidence/sim/twigbench-linux-sim/E/verdict.json)

**QNX result:** not run.

## F. Supervisor failure (twigd killed)

**Configuration and stimulus.** SIGKILL twigd while a non-default configuration is live.

**Expected behaviour.** The application detects the loss without blocking, reverts every flag to its declared default, and keeps running.

**Pass/fail criteria**

- fell back to declared defaults ✅
- loop kept running ✅

**Command.** `python3 -m twig bench run F [--target HOST]`

**linux-sim result: PASS.** 13 windows, 0 misses, max cycle 23 µs, rollbacks: none. Evidence: [`F/`](evidence/sim/twigbench-linux-sim/F/verdict.json)

**QNX result:** not run.

## F2. Supervisor hang (twigd stopped)

**Configuration and stimulus.** SIGSTOP twigd: it is alive but no longer serves.

**Expected behaviour.** Its heartbeat goes stale and the application falls back to declared defaults.

**Pass/fail criteria**

- fell back to declared defaults ✅
- loop kept running ✅

**Command.** `python3 -m twig bench run F2 [--target HOST]`

**linux-sim result: PASS.** 16 windows, 0 misses, max cycle 30 µs, rollbacks: none. Evidence: [`F2/`](evidence/sim/twigbench-linux-sim/F2/verdict.json)

**QNX result:** not run.

## G. IPC pressure

**Configuration and stimulus.** A rogue local process floods twigd's channel with forged telemetry pulses.

**Expected behaviour.** Forged pulses are rejected (they do not come from a registered client), the ledger stays bounded, the ECU's telemetry keeps flowing and twigd keeps answering commands.

**Pass/fail criteria**

- forged pulses rejected ✅
- ledger growth bounded ✅
- twigd responsive during the flood ✅
- ECU telemetry kept flowing ✅
- no telemetry loss ✅
- ledger verifies ✅

**Command.** `python3 -m twig bench run G [--target HOST]`

**linux-sim result: PASS.** 40 windows, 0 misses, max cycle 12 µs, rollbacks: none. Evidence: [`G/`](evidence/sim/twigbench-linux-sim/G/verdict.json)

**QNX result:** not run.

## H. Automatic rollback with no host in the loop

**Configuration and stimulus.** Start a pid-vs-mpc switchback experiment where mpc overruns the budget, then issue no further command.

**Expected behaviour.** twigd detects the overrun, rolls back on the target, aborts the experiment, latches the value; no host command appears in the ledger between start and rollback.

**Pass/fail criteria**

- experiment admitted ✅
- no host command before the rollback ✅
- rolled back, experiment aborted ✅
- pid restored ✅
- tripped treatment refused afterwards ✅
- ledger verifies ✅

**Command.** `python3 -m twig bench run H [--target HOST]`

**linux-sim result: PASS.** 52 windows, 1 misses, max cycle 2332 µs, rollbacks: ctl by warmup, mpc_horizon by warmup. Evidence: [`H/`](evidence/sim/twigbench-linux-sim/H/verdict.json)

**QNX result:** not run.

## I. Cycle-boundary correctness

**Configuration and stimulus.** Flip a flag 300 times as fast as twigctl can while the loop runs a 0.6 ms compute phase.

**Expected behaviour.** twigd publishes new generations in the middle of cycles, yet the application's view of its flags never changes inside a cycle (only at twig_cycle_begin). The guardrail is not under test here: warmup_guard and miss_budget are raised so one isolated deadline miss caused by host preemption (common on a shared Linux VM) cannot roll back and confound the result.

**Pass/fail criteria**

- view never changed mid-cycle ✅
- mid-cycle publication observed ✅
- safe points picked the changes up ✅
- no rollback ✅
- ledger verifies ✅

**Command.** `python3 -m twig bench run I [--target HOST]`

**linux-sim result: PASS.** 89 windows, 2 misses, max cycle 3443 µs, rollbacks: none. Evidence: [`I/`](evidence/sim/twigbench-linux-sim/I/verdict.json)

**QNX result:** not run.

## J. Application exits during an experiment

**Configuration and stimulus.** Start an experiment, then kill the application that owns the flag.

**Expected behaviour.** twigd sees the disconnect, ends the experiment as aborted with the reason recorded, and does not keep alternating a flag that no application reads.

**Pass/fail criteria**

- experiment started ✅
- aborted on application exit ✅
- ledger verifies ✅

**Command.** `python3 -m twig bench run J [--target HOST]`

**linux-sim result: PASS.** 9 windows, 0 misses, max cycle 12 µs, rollbacks: none. Evidence: [`J/`](evidence/sim/twigbench-linux-sim/J/verdict.json)

**QNX result:** not run.

## K. Command authorisation by sender credentials

**Configuration and stimulus.** A process running as another, unprivileged user tries to change a flag and to release a latch.

**Expected behaviour.** twigd checks the sender's kernel-reported credentials (ConnectClientInfo on QNX; SO_PEERCRED in the simulation): state-changing commands from other users are refused with EPERM and logged, read-only STATUS stays available, and the owner's commands still work.

**Pass/fail criteria**

- other user's set refused ✅
- other user's clear refused ✅
- other user's status allowed ✅
- refusal logged with the sender's uid ✅
- owner's set accepted ✅
- ledger verifies ✅

**Command.** `python3 -m twig bench run K [--target HOST]`

**linux-sim result: PASS.** 26 windows, 0 misses, max cycle 29 µs, rollbacks: none. Evidence: [`K/`](evidence/sim/twigbench-linux-sim/K/verdict.json)

**QNX result:** not run.
