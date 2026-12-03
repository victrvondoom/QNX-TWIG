# TwigBench results — platform `linux-sim`

> **SIMULATION.** These runs used the Linux emulation of QNX message passing (`target/sim/qnxsim.c`): no priority inheritance, Linux scheduler, CLOCK_MONOTONIC instead of ClockCycles. They exercise the real twigd/libtwig logic but are **not QNX evidence**.

git `434d1af54e83b4beeb26ef9a9553ffbab3b96fa4` (dirty files: 0), compiler `cc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0`, started 20261203-174707

| Scenario | Verdict | Windows | Misses | Max cycle (µs) | Rollbacks |
|---|---|---|---|---|---|
| A Normal operation | **PASS** | 30 | 0 | 17 | – |
| B Feature enablement at a cycle boundary | **PASS** | 41 | 0 | 760 | – |
| C Gradual performance degradation | **PASS** | 86 | 1 | 2953 | ctl:warmup, mpc_horizon:warmup |
| D Burst interference | **PASS** | 57 | 1 | 3985 | ctl:warmup, mpc_horizon:warmup |
| E Heavy-tail stress | **PASS** | 76 | 3 | 3455 | ctl:budget, mpc_horizon:budget |
| F Supervisor failure (twigd killed) | **PASS** | 13 | 0 | 23 | – |
| F2 Supervisor hang (twigd stopped) | **PASS** | 16 | 0 | 30 | – |
| G IPC pressure | **PASS** | 40 | 0 | 12 | – |
| H Automatic rollback with no host in the loop | **PASS** | 52 | 1 | 2332 | ctl:warmup, mpc_horizon:warmup |
| I Cycle-boundary correctness | **PASS** | 89 | 2 | 3443 | – |
| J Application exits during an experiment | **PASS** | 9 | 0 | 12 | – |
| K Command authorisation by sender credentials | **PASS** | 26 | 0 | 29 | – |

## A. Normal operation — PASS
- ✅ telemetry windows flow: 30 windows (expected about 30)
- ✅ no telemetry loss: 0 drop/torn/invalid events
- ✅ no deadline misses at baseline: 0 deadline misses at baseline
- ✅ no rollback: 0 rollback events
- ✅ ledger verifies and matches the anchored head: {"ok": true, "events": 38, "chains": 1, "head": "6f9d8159ff5db86b88b3e64580376263357053443e70a17ce53f1918d328106d", "seq": 37, "anchor": {"seq": 36, "head": "62393d95522a873ada27ec2c293768a5103f9099a9970e5bf4f26e3c86af1a22"}, "anchored": true}

## B. Feature enablement at a cycle boundary — PASS
- ✅ set accepted: {"ok": true, "gen": 2, "exp": {"id": "", "state": "idle", "block": 0, "blocks": 0, "trips": 0}, "ledger": {"seq": 14, "head": "e5520034648b1164a67f38242bef3b6db5e51ae7d33e8361b05d3f80fb67ccb8"}}
- ✅ picked up within two periods: first cycle at gen 2 began 3.3 ms after the set (period 10 ms)
- ✅ feature ran: 599 cycles ran the mpc feature
- ✅ view never changed mid-cycle: {"view_changed_mid_cycle": 0, "published_mid_cycle": 0, "safe_point_changes": 1}
- ✅ no rollback: 0 rollback events
- ✅ feature still enabled at the end: ctl = 1, want 1
- ✅ ledger verifies: {"ok": true, "events": 51, "chains": 1, "head": "ec655b028fcb4581c37613fe60d2c831daa57a60daed263e4050ae215a5c8c70", "seq": 50, "anchor": {"seq": 49, "head": "49fb8b565176bc2e2a8cc811ae04ae7c37a499827e2dd43ee3526ef670c9fc84"}, "anchored": true}

## C. Gradual performance degradation — PASS
- ✅ feature rolled back by the target: {"mode": "warmup", "horizon_at_rollback": 2800, "before_first_miss": 0}
- ✅ pid restored: ctl = 0, want 0
- ✅ tripped value cannot be re-applied: ["value tripped the guardrail earlier", "clear it first"]
- ✅ no telemetry loss: 0 drop/torn/invalid events
- ✅ ledger verifies: {"ok": true, "events": 109, "chains": 1, "head": "be9156a10a6ff98fb7ae8fd2f69ddbdabfcacbf91538ad495c2982e09cad4fc9", "seq": 108, "anchor": {"seq": 107, "head": "f38ce75f837b524357b58e5415c20f8db3488163d91bf6e04cb0f79e43ea3e97"}, "anchored": true}

## D. Burst interference — PASS
- ✅ interference reproduced: 1 deadline misses under burst interference
- ✅ feature protected: rolled back by the warmup layer
- ✅ no telemetry loss: 0 drop/torn/invalid events
- ✅ ledger verifies: {"ok": true, "events": 71, "chains": 1, "head": "6f6a991dd710a660ca483b3bc9343861ebe753d817c6ae49b852a6863e86cc6a", "seq": 70, "anchor": {"seq": 69, "head": "61eefd3256087aa223cfa3e7b3bd47f64f6989653ee9b15a01fc61bbe99c7fc0"}, "anchored": true}

## E. Heavy-tail stress — PASS
- ✅ predictive layer acts only with a valid model: {"model_status_seen": ["dependent", "heavy_tail"], "xi_max": 0.796, "predictive_rollbacks": 0}
- ✅ feature protected: rolled back by the budget layer
- ✅ ledger verifies: {"ok": true, "events": 92, "chains": 1, "head": "488ffa527089efe046106f2d38bd1367826d7b84dab737664073c7d393efb581", "seq": 91, "anchor": {"seq": 90, "head": "1c76c59a73e4803a3eb0caebe66207a0361455e9a589c8b884d205728dce41f4"}, "anchored": true}

## F. Supervisor failure (twigd killed) — PASS
- ✅ fell back to declared defaults: {"orphaned": 1, "fallback": {"cycle": 261, "values_are_defaults": 1}}
- ✅ loop kept running: 600 cycles of 600

## F2. Supervisor hang (twigd stopped) — PASS
- ✅ fell back to declared defaults: {"orphaned": 1, "fallback": {"cycle": 301, "values_are_defaults": 1}}
- ✅ loop kept running: 600 cycles of 600

## G. IPC pressure — PASS
- ✅ forged pulses rejected: 398093 forged pulses rejected (load sent 398093) in 401 ledger lines
- ✅ ledger growth bounded: 401 pulse_rejected lines (coalesced per tick)
- ✅ twigd responsive during the flood: 5/5 status calls ok during the flood
- ✅ ECU telemetry kept flowing: 40 windows (expected about 40)
- ✅ no telemetry loss: 0 drop/torn/invalid events
- ✅ ledger verifies: {"ok": true, "events": 450, "chains": 1, "head": "9947369041be121b91ba8ba7283765728dce3f5fd8f489a49bbdfd3eac47652d", "seq": 449, "anchor": {"seq": 448, "head": "5a5a4b1ce2ae4c585db654c40737f77fb2da5919a0c4f7982edd05c18a931550"}, "anchored": true}

## H. Automatic rollback with no host in the loop — PASS
- ✅ experiment admitted: {"ok": true, "gen": 2, "exp": {"id": "h1", "state": "running", "block": 0, "blocks": 8, "trips": 0}, "ledger": {"seq": 11, "head": "b73eea4dd568f63c536f0345b202d1f28619bbc5fda587b8c34e7112485a8664"}}
- ✅ no host command before the rollback: 0 host commands between experiment start and rollback
- ✅ rolled back, experiment aborted: {"exp_end": {"t": 2604787349470, "seq": 24, "ev": "exp_end", "id": "h1", "state": "aborted", "reason": "guardrail: deadline miss while the treatment was in warm-up", "trips": 1, "h": "44fd2630a857bd1240cb3b44c6e18632672382eafc0bdc8c26698a800058f4e6"}, "rollback_latency_us": 7594.8}
- ✅ pid restored: ctl = 0, want 0
- ✅ tripped treatment refused afterwards: ["no live application declares 'ctl'", "treatment previously tripped the guardrail (twigctl clear ctl)"]
- ✅ ledger verifies: {"ok": true, "events": 73, "chains": 1, "head": "e2d42f17eb6f174fc9ba2c7b945665b289d65e3f8eade745d869ef5051f22332", "seq": 72, "anchor": {"seq": 71, "head": "98732029b7145939437600fa85430f4b813ea750d34c29f87f4cd818e0d2e5c6"}, "anchored": true}

## I. Cycle-boundary correctness — PASS
- ✅ view never changed mid-cycle: {"view_changed_mid_cycle": 0, "published_mid_cycle": 7, "safe_point_changes": 52}
- ✅ mid-cycle publication observed: twigd published 7 generations in the middle of a cycle
- ✅ safe points picked the changes up: 52
- ✅ no rollback: 0 rollback events
- ✅ ledger verifies: {"ok": true, "events": 400, "chains": 1, "head": "50da880ba189cfa0d99455e1684745e16256185fdfa4bf6c84de811b22454dc1", "seq": 399, "anchor": {"seq": 398, "head": "afbc287c6126d3cd90db1ef73d789486dd88b3a3800d714bd473b684de9c0d76"}, "anchored": true}

## J. Application exits during an experiment — PASS
- ✅ experiment started: {"id": "j1", "state": "running", "block": 0, "blocks": 10, "trips": 0}
- ✅ aborted on application exit: {"t": 2623008065379, "seq": 21, "ev": "exp_end", "id": "j1", "state": "aborted", "reason": "application exited during the experiment", "trips": 0, "h": "25b53d68bfbde8512a52db822e47b6be8247f0dde16ce8518a85e6357c77627e"}
- ✅ ledger verifies: {"ok": true, "events": 23, "chains": 1, "head": "d0fcc05b5ad1197cdd924f9505cc1d2ac89b171b7325ee7f014e2a8dfecea429", "seq": 22, "anchor": {"seq": 21, "head": "25b53d68bfbde8512a52db822e47b6be8247f0dde16ce8518a85e6357c77627e"}, "anchored": true}

## K. Command authorisation by sender credentials — PASS
- ✅ other user's set refused: ["not permitted: state-changing commands need root, twigd's uid or the -G group"]
- ✅ other user's clear refused: ["not permitted: state-changing commands need root, twigd's uid or the -G group"]
- ✅ other user's status allowed: {"ok": true}
- ✅ refusal logged with the sender's uid: [{"t": 2624478864681, "seq": 6, "ev": "command_denied", "count": 1, "last_pid": 7850, "last_uid": 65534, "h": "bacc5f34f924bcfa191f1a64ba6c13ff4e54e07777a8d26ff6b13304ae7f09a6"}]
- ✅ owner's set accepted: {"ok": true, "gen": 1, "exp": {"id": "", "state": "idle", "block": 0, "blocks": 0, "trips": 0}, "ledger": {"seq": 7, "head": "ca6fa76a02b021a56102a03eb79fdbd4afd55208e0061191408e5607dfb789ac"}}
- ✅ ledger verifies: {"ok": true, "events": 36, "chains": 1, "head": "f1246379d69d8f1b5283f75b1066ed221ec85e80d623374c1998573d0c9dc6bb", "seq": 35, "anchor": {"seq": 34, "head": "a6d51b3fe42ebf2c1c8dff799f73b9ba62b5a241a1f7c41573cf1e343e3af465"}, "anchored": true}
