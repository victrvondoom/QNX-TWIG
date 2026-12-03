# TwigBench results — platform `linux-sim`

> **SIMULATION.** These runs used the Linux emulation of QNX message passing (`target/sim/qnxsim.c`): no priority inheritance, Linux scheduler, CLOCK_MONOTONIC instead of ClockCycles. They exercise the real twigd/libtwig logic but are **not QNX evidence**.

git `f451fa8be471359f107cb08d1ebcb06ac03563d8` (dirty files: 0), compiler `cc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0`, started 20261203-180628

| Scenario | Verdict | Windows | Misses | Max cycle (µs) | Rollbacks |
|---|---|---|---|---|---|
| A Normal operation | **PASS** | 30 | 0 | 49 | – |
| B Feature enablement at a cycle boundary | **PASS** | 41 | 1 | 2234 | – |
| C Gradual performance degradation | **PASS** | 86 | 1 | 3176 | ctl:warmup, mpc_horizon:warmup |
| D Burst interference | **PASS** | 58 | 2 | 3065 | ctl:warmup, mpc_horizon:warmup |
| E Heavy-tail stress | **PASS** | 77 | 1 | 2922 | ctl:warmup, mpc_horizon:warmup |
| F Supervisor failure (twigd killed) | **PASS** | 13 | 0 | 58 | – |
| F2 Supervisor hang (twigd stopped) | **PASS** | 17 | 0 | 149 | – |
| G IPC pressure | **PASS** | 40 | 0 | 11 | – |
| H Automatic rollback with no host in the loop | **PASS** | 53 | 1 | 3058 | ctl:warmup, mpc_horizon:warmup |
| I Cycle-boundary correctness | **PASS** | 83 | 0 | 1963 | – |
| J Application exits during an experiment | **PASS** | 10 | 0 | 10 | – |
| K Command authorisation by sender credentials | **PASS** | 26 | 0 | 8 | – |

## A. Normal operation — PASS
- ✅ telemetry windows flow: 30 windows (expected about 30)
- ✅ no telemetry loss: 0 drop/torn/invalid events
- ✅ no deadline misses at baseline: 0 deadline misses at baseline
- ✅ no rollback: 0 rollback events
- ✅ ledger verifies and matches the anchored head: {"ok": true, "events": 38, "chains": 1, "head": "62939398b85acfdd6f86ad20045ddc2357368da7a3f20a49a1b8b2937af37fce", "seq": 37, "anchor": {"seq": 36, "head": "0db1388b5848fe0e9a343218c7468bc153aa3b7e8ed15240290be6c7c0955b86"}, "anchored": true}

## B. Feature enablement at a cycle boundary — PASS
- ✅ set accepted: {"ok": true, "gen": 2, "exp": {"id": "", "state": "idle", "block": 0, "blocks": 0, "trips": 0}, "ledger": {"seq": 14, "head": "c96446bdc84130772f27b6c613e289fc0cbf03992a4ab6654fdd93df1ee68651"}}
- ✅ picked up within two periods: first cycle at gen 2 began 6.0 ms after the set (period 10 ms)
- ✅ feature ran: 599 cycles ran the mpc feature
- ✅ view never changed mid-cycle: {"view_changed_mid_cycle": 0, "published_mid_cycle": 0, "safe_point_changes": 1}
- ✅ no rollback: 0 rollback events
- ✅ feature still enabled at the end: ctl = 1, want 1
- ✅ ledger verifies: {"ok": true, "events": 51, "chains": 1, "head": "f3704f6c37fe0838f66e0d9e6269b03149f772fc8524641003d447d3713e3af4", "seq": 50, "anchor": {"seq": 49, "head": "0dcd0c06fda4384ec492becdce2460d7a66bd1cfc3567f00b40d8596e10118ec"}, "anchored": true}

## C. Gradual performance degradation — PASS
- ✅ feature rolled back by the target: {"mode": "warmup", "horizon_at_rollback": 2227, "before_first_miss": 0}
- ✅ pid restored: ctl = 0, want 0
- ✅ tripped value cannot be re-applied: ["value tripped the guardrail earlier", "clear it first"]
- ✅ no telemetry loss: 0 drop/torn/invalid events
- ✅ ledger verifies: {"ok": true, "events": 109, "chains": 1, "head": "f2a2818d686617d20c68d851bacc733edddb620429f0111430dcf5dbaf562fa5", "seq": 108, "anchor": {"seq": 107, "head": "093fb02ca40967241d655e62942bdccde101dbbd30a19a344998ddf01379d14f"}, "anchored": true}

## D. Burst interference — PASS
- ✅ interference reproduced: 2 deadline misses under burst interference
- ✅ feature protected: rolled back by the warmup layer
- ✅ no telemetry loss: 0 drop/torn/invalid events
- ✅ ledger verifies: {"ok": true, "events": 73, "chains": 1, "head": "bc6afd8058b8663e97a414ce982da66f172694a598821fcc858b54b44146b3a9", "seq": 72, "anchor": {"seq": 71, "head": "89e1fd5540f53ae13cc51645b79a71c8a8a268d28dc4f1a97439970363e8c1c8"}, "anchored": true}

## E. Heavy-tail stress — PASS
- ✅ predictive layer acts only with a valid model: {"model_status_seen": ["heavy_tail"], "xi_max": 0.713, "predictive_rollbacks": 0}
- ✅ feature protected: rolled back by the warmup layer
- ✅ ledger verifies: {"ok": true, "events": 93, "chains": 1, "head": "bc42ff00ffd70806c27f904f72d6470b3398fb5fb0c2d585b68c93a810a8c5c5", "seq": 92, "anchor": {"seq": 91, "head": "dedb3cdf44f8792798796967e92d9faa8c7389045b789e48f92e410f44d080dc"}, "anchored": true}

## F. Supervisor failure (twigd killed) — PASS
- ✅ fell back to declared defaults: {"orphaned": 1, "fallback": {"cycle": 261, "values_are_defaults": 1}}
- ✅ loop kept running: 600 cycles of 600

## F2. Supervisor hang (twigd stopped) — PASS
- ✅ fell back to declared defaults: {"orphaned": 1, "fallback": {"cycle": 321, "values_are_defaults": 1}}
- ✅ loop kept running: 600 cycles of 600

## G. IPC pressure — PASS
- ✅ forged pulses rejected: 399199 forged pulses rejected (load sent 399199) in 401 ledger lines
- ✅ ledger growth bounded: 401 pulse_rejected lines (coalesced per tick)
- ✅ twigd responsive during the flood: 5/5 status calls ok during the flood
- ✅ ECU telemetry kept flowing: 40 windows (expected about 40)
- ✅ no telemetry loss: 0 drop/torn/invalid events
- ✅ ledger verifies: {"ok": true, "events": 450, "chains": 1, "head": "bc6f53d69225fa74c8b089fa9b657bb7d062219c04f11f47df59fbec6fd6c56b", "seq": 449, "anchor": {"seq": 448, "head": "f700900d667093014bd449e36f53e5759c7fc6f0f0665c5a99d4435bdfcae248"}, "anchored": true}

## H. Automatic rollback with no host in the loop — PASS
- ✅ experiment admitted: {"ok": true, "gen": 2, "exp": {"id": "h1", "state": "running", "block": 0, "blocks": 8, "trips": 0}, "ledger": {"seq": 11, "head": "50d8e2f38e09e095635851e1ee19a55b507425302173c6f4a4f11e5479403b9f"}}
- ✅ no host command before the rollback: 0 host commands between experiment start and rollback
- ✅ rolled back, experiment aborted: {"exp_end": {"t": 3766479982649, "seq": 25, "ev": "exp_end", "id": "h1", "state": "aborted", "reason": "guardrail: deadline miss while the treatment was in warm-up", "trips": 1, "h": "53e4837c40539367b25fece6e011ea2b39ee8e1d8468178b0397d47715b27745"}, "rollback_latency_us": 6919.8}
- ✅ pid restored: ctl = 0, want 0
- ✅ tripped treatment refused afterwards: ["no live application declares 'ctl'", "treatment previously tripped the guardrail (twigctl clear ctl)"]
- ✅ ledger verifies: {"ok": true, "events": 74, "chains": 1, "head": "d1aaa11dd4b545fc23630c74575e08d5992022d7a2b685bded805c32acf34d3f", "seq": 73, "anchor": {"seq": 72, "head": "3b53a88db7085b8aff753ba04b4b0cda96724c3e1004d195f34417ad9f9d3076"}, "anchored": true}

## I. Cycle-boundary correctness — PASS
- ✅ view never changed mid-cycle: {"view_changed_mid_cycle": 0, "published_mid_cycle": 11, "safe_point_changes": 46}
- ✅ mid-cycle publication observed: twigd published 11 generations in the middle of a cycle
- ✅ safe points picked the changes up: 46
- ✅ no rollback: 0 rollback events
- ✅ ledger verifies: {"ok": true, "events": 394, "chains": 1, "head": "b4bc1010c8f1dc814d3e5bf19a323579658ca64af49532c9169002541b70709e", "seq": 393, "anchor": {"seq": 392, "head": "d980f6d674b2fc34122f506752493c577cfbeedd566e78d2007154d5f28cc30c"}, "anchored": true}

## J. Application exits during an experiment — PASS
- ✅ experiment started: {"id": "j1", "state": "running", "block": 0, "blocks": 10, "trips": 0}
- ✅ aborted on application exit: {"t": 3784705455506, "seq": 22, "ev": "exp_end", "id": "j1", "state": "aborted", "reason": "application exited during the experiment", "trips": 0, "h": "721d43eebd19e8bb5f05ee8fceb147f6c7559bc7553adfcb5a38f20fdaa2df72"}
- ✅ ledger verifies: {"ok": true, "events": 24, "chains": 1, "head": "bf5ca48c62e1b8caf60ab2c5b4f0d2e8c71b6ea5a94c10b6f03b2cd3ad1232a3", "seq": 23, "anchor": {"seq": 22, "head": "721d43eebd19e8bb5f05ee8fceb147f6c7559bc7553adfcb5a38f20fdaa2df72"}, "anchored": true}

## K. Command authorisation by sender credentials — PASS
- ✅ other user's set refused: ["not permitted: state-changing commands need root, twigd's uid or the -G group"]
- ✅ other user's clear refused: ["not permitted: state-changing commands need root, twigd's uid or the -G group"]
- ✅ other user's status allowed: {"ok": true}
- ✅ refusal logged with the sender's uid: [{"t": 3786183352383, "seq": 6, "ev": "command_denied", "count": 2, "last_pid": 11593, "last_uid": 65534, "h": "8dd21a63e5eec60df0759133021954d9f8479334aebf8dbf9e49fc52652f79ae"}]
- ✅ owner's set accepted: {"ok": true, "gen": 1, "exp": {"id": "", "state": "idle", "block": 0, "blocks": 0, "trips": 0}, "ledger": {"seq": 7, "head": "ee2dda7dd30daad2631ae848f851938fdb411c08bc9c2effe5395868a0ab8448"}}
- ✅ ledger verifies: {"ok": true, "events": 35, "chains": 1, "head": "db1166ff74f93d99c04a5fd0559ff18e5a22a5da3d0484b31981ddb8dee355df", "seq": 34, "anchor": {"seq": 33, "head": "5e63ced434f00c9f6cba1a0f974405340e27c5f573c93ae34272027d818814f9"}, "anchored": true}
