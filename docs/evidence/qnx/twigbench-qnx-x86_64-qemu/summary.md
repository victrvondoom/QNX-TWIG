# TwigBench results — platform `qnx`

git `a017b5e6667ba2b8daa71f07ee3f98443f5c8c06` (dirty files: 0), compiler `cc: targets available in $HOME/qnx800/host/linux/x86_64/etc/qcc:`, started 20261206-123354

| Scenario | Verdict | Windows | Misses | Max cycle (µs) | Rollbacks |
|---|---|---|---|---|---|
| A Normal operation | **PASS** | 30 | 0 | 13 | – |
| B Feature enablement at a cycle boundary | **PASS** | 42 | 0 | 392 | – |
| C Gradual performance degradation | **PASS** | 94 | 1 | 2504 | ctl:warmup, mpc_horizon:warmup |
| D Burst interference | **PASS** | 58 | 1 | 2155 | ctl:warmup, mpc_horizon:warmup |
| E Heavy-tail stress | **INCONCLUSIVE** | 77 | 1 | 3193 | – |
| F Supervisor failure (twigd killed) | **PASS** | 14 | 0 | 17 | – |
| F2 Supervisor hang (twigd stopped) | **PASS** | 17 | 0 | 127 | – |
| G IPC pressure | **PASS** | 40 | 0 | 28 | – |
| H Automatic rollback with no host in the loop | **PASS** | 53 | 1 | 3308 | ctl:warmup, mpc_horizon:warmup |
| I Cycle-boundary correctness | **PASS** | 153 | 0 | 1446 | – |
| J Application exits during an experiment | **PASS** | 10 | 0 | 21 | – |
| K Command authorisation by sender credentials | **INCONCLUSIVE** | 26 | 0 | 23 | – |

## A. Normal operation — PASS
- ✅ telemetry windows flow: 30 windows (expected about 30)
- ✅ no telemetry loss: 0 drop/torn/invalid events
- ✅ no deadline misses at baseline: 0 deadline misses at baseline
- ✅ no rollback: 0 rollback events
- ✅ ledger verifies and matches the anchored head: {"ok": true, "events": 38, "chains": 1, "head": "b4cc760c5b8e3cb7a25af3f564576de61717a01255f0aa625d97d46be3a3e29b", "seq": 37, "anchor": {"seq": 36, "head": "bdbf9d6b1035754914e5e2fb9ddde815872ff741619ca3a35188477ca816ea60"}, "anchored": true}

## B. Feature enablement at a cycle boundary — PASS
- ✅ set accepted: {"ok": true, "gen": 2, "exp": {"id": "", "state": "idle", "block": 0, "blocks": 0, "trips": 0}, "ledger": {"seq": 15, "head": "0539eb0225b0dd5b669fe3d8e54f65c29391143a0ccd9690b2270822b33e97e0"}}
- ✅ picked up within two periods: first cycle at gen 2 began 6.5 ms after the set (period 10 ms)
- ✅ feature ran: 598 cycles ran the mpc feature
- ✅ view never changed mid-cycle: {"view_changed_mid_cycle": 0, "published_mid_cycle": 0, "safe_point_changes": 2}
- ✅ no rollback: 0 rollback events
- ✅ feature still enabled at the end: ctl = 1, want 1
- ✅ ledger verifies: {"ok": true, "events": 52, "chains": 1, "head": "32650fc9ae4ec24abd7525d54816504d313478d783c19933ba90a9ed739c56b1", "seq": 51, "anchor": {"seq": 50, "head": "0d1f51314afbd89b076724feebaa134e9e2f7b2ef05e6bcc31141eaf06423249"}, "anchored": true}

## C. Gradual performance degradation — PASS
- ✅ feature rolled back by the target: {"mode": "warmup", "horizon_at_rollback": 6043, "before_first_miss": 0}
- ✅ pid restored: ctl = 0, want 0
- ✅ tripped value cannot be re-applied: ["value tripped the guardrail earlier", "clear it first"]
- ✅ no telemetry loss: 0 drop/torn/invalid events
- ✅ ledger verifies: {"ok": true, "events": 116, "chains": 1, "head": "f09af98fa8bd9cdfd775748498514db7d7c0e3696fe5e707447a6bc40716ccf2", "seq": 115, "anchor": {"seq": 114, "head": "9ac20349ec4db05e048009b10e5529010fbad303d160db9b901dbfc3e9823c6a"}, "anchored": true}

## D. Burst interference — PASS
- ✅ interference reproduced: 1 deadline misses under burst interference
- ✅ feature protected: rolled back by the warmup layer
- ✅ no telemetry loss: 0 drop/torn/invalid events
- ✅ ledger verifies: {"ok": true, "events": 72, "chains": 1, "head": "caaaf1c47048a63c1f0a9e9ec79afc2c5e6c7da245df754a42e9b9c9871fe2d0", "seq": 71, "anchor": {"seq": 70, "head": "c61881efd7a2dccb44d29711c8d0449db3e84e85827487bb28ec162a8334af5d"}, "anchored": true}

## E. Heavy-tail stress — INCONCLUSIVE
- ✅ predictive layer acts only with a valid model: {"model_status_seen": ["heavy_tail"], "xi_max": 0.49, "predictive_rollbacks": 0}
- ⚠️ inconclusive feature protected: 1 misses in any 64 windows: below the miss budget, no rollback required
- ✅ ledger verifies: {"ok": true, "events": 92, "chains": 1, "head": "c34c7b8684cb7d345c2ab65430c8962e06b9ddca9117c68bb203c1aa67421c4d", "seq": 91, "anchor": {"seq": 90, "head": "bb7a0f616aefc1c5e7b5b5fb88a71b9bb56d948bea0f98fc845ab5a93c4cbcc3"}, "anchored": true}

## F. Supervisor failure (twigd killed) — PASS
- ✅ fell back to declared defaults: {"orphaned": 1, "fallback": {"cycle": 262, "values_are_defaults": 1}}
- ✅ loop kept running: 600 cycles of 600

## F2. Supervisor hang (twigd stopped) — PASS
- ✅ fell back to declared defaults: {"orphaned": 1, "fallback": {"cycle": 321, "values_are_defaults": 1}}
- ✅ loop kept running: 600 cycles of 600

## G. IPC pressure — PASS
- ✅ forged pulses rejected: 400000 forged pulses rejected (load sent 400000) in 401 ledger lines
- ✅ ledger growth bounded: 401 pulse_rejected lines (coalesced per tick)
- ✅ twigd responsive during the flood: 5/5 status calls ok during the flood
- ✅ ECU telemetry kept flowing: 40 windows (expected about 40)
- ✅ no telemetry loss: 0 drop/torn/invalid events
- ✅ ledger verifies: {"ok": true, "events": 450, "chains": 1, "head": "a155ab2f2273b8b8ffe695fdb67b95d6c3e6a6237724f9777f263ce1d2fc78f2", "seq": 449, "anchor": {"seq": 448, "head": "042b1978686bf3acb43defb68880cacb0d9586269cbde701b43a2b3a33ad459e"}, "anchored": true}

## H. Automatic rollback with no host in the loop — PASS
- ✅ experiment admitted: {"ok": true, "gen": 2, "exp": {"id": "h1", "state": "running", "block": 0, "blocks": 8, "trips": 0}, "ledger": {"seq": 12, "head": "7675ea171d06e6c9ef6d0e99d6a753e29b94a004579b0fc3c833f3d0851fd104"}}
- ✅ no host command before the rollback: 0 host commands between experiment start and rollback
- ✅ rolled back, experiment aborted: {"exp_end": {"t": 4399510588555, "seq": 25, "ev": "exp_end", "id": "h1", "state": "aborted", "reason": "guardrail: deadline miss while the treatment was in warm-up", "trips": 1, "h": "7402feae7c1a64e416f67b60d56c1d51738a18cae6af5b7c373a4a5c978ca933"}, "rollback_latency_us": 6688.1}
- ✅ pid restored: ctl = 0, want 0
- ✅ tripped treatment refused afterwards: ["no live application declares 'ctl'", "treatment previously tripped the guardrail (twigctl clear ctl)"]
- ✅ ledger verifies: {"ok": true, "events": 74, "chains": 1, "head": "9449c4b0ea0717e41adc96d3cfa118f374da1f4497c773f594db7fd41c4cb808", "seq": 73, "anchor": {"seq": 72, "head": "dcb5b4d85c24fecfcded0dfcb812ec30aea5d4e873a848550a24cf8ae3cee2ff"}, "anchored": true}

## I. Cycle-boundary correctness — PASS
- ✅ view never changed mid-cycle: {"view_changed_mid_cycle": 0, "published_mid_cycle": 39, "safe_point_changes": 120}
- ✅ mid-cycle publication observed: twigd published 39 generations in the middle of a cycle
- ✅ safe points picked the changes up: 300 flips over 1177 ms reached the app as 120 safe-point changes; 24 cycles after the last flip all ran generation 302
- ✅ no rollback: 0 rollback events
- ✅ ledger verifies: {"ok": true, "events": 464, "chains": 1, "head": "d4549a97462ffb37639aca72179e17d0f73e1dbe86dc6d003371051927ba6045", "seq": 463, "anchor": {"seq": 462, "head": "6901ed816b6e274ff77a6475254084d1a2e4a437cc117d40010d92ad93a03c14"}, "anchored": true}

## J. Application exits during an experiment — PASS
- ✅ experiment started: {"id": "j1", "state": "running", "block": 0, "blocks": 10, "trips": 0}
- ✅ aborted on application exit: {"t": 4418835838757, "seq": 22, "ev": "exp_end", "id": "j1", "state": "aborted", "reason": "application exited during the experiment", "trips": 0, "h": "aaf437ad11f30f32d26a344332b4f9ba4bea0121993cfacb03d6cdf2927cef0b"}
- ✅ ledger verifies: {"ok": true, "events": 24, "chains": 1, "head": "3b3cc7db5cfead9d6a7d51ede5051337a96dab903a5aad14fc0ad7f3744f32ca", "seq": 23, "anchor": {"seq": 22, "head": "aaf437ad11f30f32d26a344332b4f9ba4bea0121993cfacb03d6cdf2927cef0b"}, "anchored": true}

## K. Command authorisation by sender credentials — INCONCLUSIVE
- ⚠️ inconclusive other user's set refused: cannot switch to another uid here (needs root and setpriv): not reproduced
- ⚠️ inconclusive other user's clear refused: cannot switch to another uid here (needs root and setpriv): not reproduced
- ⚠️ inconclusive other user's status allowed: cannot switch to another uid here (needs root and setpriv): not reproduced
- ⚠️ inconclusive refusal logged with the sender's uid: not reproduced
- ✅ owner's set accepted: {"ok": true, "gen": 1, "exp": {"id": "", "state": "idle", "block": 0, "blocks": 0, "trips": 0}, "ledger": {"seq": 6, "head": "84f274b93ead39d3956edb92a51d33b36abed1e7aa025b3fca4c90c795c11131"}}
- ✅ ledger verifies: {"ok": true, "events": 34, "chains": 1, "head": "705645b4fc51772be89efc10be1a4addaa9a57f134b14b42db6692bc61eea249", "seq": 33, "anchor": {"seq": 32, "head": "861309b95ea0f59b21d174e1175ca60091c1984cf5ca156e41f2246209b08b5a"}, "anchored": true}
