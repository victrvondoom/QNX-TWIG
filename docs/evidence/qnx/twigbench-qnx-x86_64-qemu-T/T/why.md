# Why did the deadline miss? (kernel trace)

Trace: 83069 events on 2 CPU(s), 3593482827 cycles/s, sysname `QNX`, 1 unparsed lines ignored, 4 TWIG markers.

Ledger: hash chain verifies (50 events).

**1 deadline miss(es) in the trace; first explained: root cause: pid 757785 (twigload) tid 1 prio 60 ran 3.02 ms of the 4.31 ms cycle (budget 2.00 ms) while the loop (prio 40) was ready**

## Miss 1: ecu_thermal window 6 cycle 6 (gen 2), CPU 0
- root cause (preemption): pid 757785 (twigload) tid 1 prio 60 ran 3.02 ms of the 4.31 ms cycle (budget 2.00 ms) while the loop (prio 40) was ready
- loop: pid 725016 (ecu_thermal) tid 1 prio 40; ran 1.28 ms, other states {"READY": 3053868}, trace coverage 1.0
- interrupts on CPU 0 in the cycle: 0.00 ms; loop kernel calls: {"SCHED_GET": 1}

| Thread | Priority | Ran in the cycle | While the loop was ready |
|---|---|---|---|
| pid 757785 (twigload) tid 1 | 60 | 3.02 ms | 3.02 ms |
| pid 1 (procnto-smp-instr) tid 5 | 254 | 0.02 ms | 0.02 ms |

- ledger: window seq 11 h f4e162cbf1de3141… records 1 miss(es)
- followed by rollback seq 12 h 26de91341ee162c6… (ctl, warmup)

## Rollback markers
- rollback ecu_thermal ctl mode warmup seq 12 h 26de91341ee162c6 — ledger line matches
- rollback ecu_thermal mpc_horizon mode warmup seq 13 h bfd9f3b70c7d51ce — ledger line matches
- applied ecu_thermal  mode - seq 15 h c0b82575ddce5aae — ledger line matches
