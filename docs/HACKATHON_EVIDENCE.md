# Hackathon evidence

## Category

- **Entered: Developer Tooling & Host Tools.** The entry is **TwigBench** plus
  the twig host tooling: a workbench that builds, deploys, runs and judges
  real-time feature experiments on a QNX target. It turns a target's
  hash-chained evidence into pass/fail verdicts.
- **Bonus target: Best Use of QNX-specific Technologies.** The target side is
  built on QNX primitives: message passing, pulses with priority inheritance,
  `name_attach`, `_PULSE_CODE_DISCONNECT`, `ConnectClientInfo`, timer pulses
  and `ClockCycles`. The demo has run on **QNX 8.0 in a QEMU/KVM virtual
  machine** (`docs/evidence/qnx/`): there the rollback ran at the loop's
  priority 50 through pulse priority inheritance, and the timing came from
  `ClockCycles()`. It was not run on hardware.
- **Also prepared: Best Codelab/Tutorial.** `docs/codelab.md` walks through
  adding guarded experiments to a QNX loop. It ends with a checklist that ties
  each step to a file in the evidence package. It is written for a real QNX
  run; the only output it shows so far is the linux-sim rehearsal, marked
  SIMULATION.
- **Not entered:**
  - *Low-level Software*: there is no DDK or driver work;
  - *Robotics & Medical*: the demo is a simulated vehicle ECU, not a
    robotics or medical system.

## What can be checked today, without QNX

Every command below runs on a plain Linux machine. Each result is labelled
**linux-sim** or **SIMULATION**: the Linux emulation of QNX IPC runs the real
target code, but it is not QNX.

All of them at once, with a scorecard that names the file behind each claim
(`results/judge/SCORECARD.md`; also `docker run --rm twig` on any OS):

```bash
scripts/judge.sh
```

One at a time:

```bash
scripts/evidence.sh
```

```bash
make -C target PLATFORM=linux-sim check
```

```bash
python3 -m pytest -q host/tests
```

```bash
cd host && python3 -m twig bench run all --platform linux-sim
```

| Claim | Evidence | Where |
|---|---|---|
| The three-minute demo works end to end: an A/B verdict, an unsafe treatment rolled back by the target and latched, a verified ledger | `ab-kalman` SHIP_TREATMENT (Δ −50.0 %, p = 0.0043); `guard-pf` REJECT_TREATMENT_GUARDRAIL, 2.4 ms from the first miss to the safe variant; latched re-run refused; ledger `ok`, anchored | `docs/evidence/sim/demo-linux-sim/` (commit 26c133f, 0 modified files) |
| A new feature is enabled only at a cycle boundary; an application never sees a mid-cycle change | scenarios B and I: during 300 flag flips, 11 publications landed mid-cycle and the application's view still changed only at safe points (`view_changed_mid_cycle = 0`, 46 safe-point changes) | `docs/evidence/sim/twigbench-linux-sim/{B,I}/` |
| The target rolls back a degrading feature with no host in the loop | scenarios C, D and H: rollback, latch, experiment aborted, no host command before the rollback | `.../{C,D,H}/events.jsonl` |
| The predictive layer stands down when its model is invalid | scenario E: `model: heavy_tail`, 0 predictive rollbacks, protected by the budget layer | `.../E/` |
| The guardrail's trip rules work against ground truth | 400-run studies with Wilson CIs: 0/400 safe rollbacks, 391/400 risky detected (329 before any miss); the limits are stated | STATISTICAL_VALIDATION.md, `docs/evidence/sim/guardrail_study_*.json` |
| The analyser's p-values are calibrated and never 0 | A/A rejection ≤ 5 % in the realistic cases; floor 1e-300 | `docs/evidence/sim/analyser_calibration.json` |
| Fail-safe on supervisor loss | scenarios F and F2: defaults restored, the loop keeps its 600 cycles | `.../{F,F2}/app.out` |
| IPC abuse is bounded | scenario G: pulse flood counted, not logged per pulse; twigd stays responsive | `.../G/` |
| Only authorised users can change state | scenario K: another uid gets EPERM and is logged; status stays open | `.../K/` |
| Evidence cannot be silently cut or rewritten after the host saw it | ledger anchors in the host journal; `twig verify --device` | `host/tests/test_hardening.py`, SECURITY_MODEL.md |
| The host console is safe under concurrency and failure | per-run locks, device leases, cancellation, ID-bound abort, no tokens in URLs, key off the database | `host/tests/test_hardening.py` |

## What is not claimed

- **No QNX hardware measurement.** The QNX numbers (overhead, rollback
  latency, MsgSend round trip) come from one run on QNX 8.0 in a QEMU/KVM
  virtual machine (`docs/evidence/qnx/`). They are the timings of a virtual
  machine, so they are indicative only. Scenarios A–K ran on the same VM:
  11 PASS, 0 FAIL, 1 INCONCLUSIVE (E: the heavy tail stayed inside the miss
  budget; K passed on a re-run after its QNX fix), in
  `docs/evidence/qnx/`.
- **No certified timing bound.** The predictive layer is a tail-risk early
  warning. Its 1e-6/1e-9 quantiles are model extrapolations, not WCET bounds
  (STATISTICAL_VALIDATION.md).
- No production ECU, and no real vehicle data.
- The older README figures (a 396/400 study table, and in-code "82 % / 0.25 %"
  claims) are withdrawn. They were not reproducible with the current code.
- Live Sarvam/Flagsmith integration was not re-checked in this pass.

## Open-source contribution

**NOT READY.** No port of an existing open-source project to QNX was done,
and no upstream pull request exists. A real port would be a separate
repository with its own build under `qcc`, its own tests on QNX, and a PR to
the upstream project. None of that can be honestly claimed now.

## Video

**Not recorded.** `docs/demo-script.md` has the outline, step by step
along `scripts/demo.sh`. Record it on a QNX
target, because a linux-sim recording would have to be labelled as
simulation.

## Status summary

| Area | Status |
|---|---|
| Target code builds and passes its tests (linux-sim, gcc and clang, ASan/UBSan) | verified on host |
| Target code builds with qcc | **verified**: QNX SDP 8.0.6, x86_64 and aarch64le, 0 warnings each |
| Demo and evidence package (`scripts/evidence.sh`) | **verified on QNX 8.0 virtual machines**, x86_64 (QEMU/KVM) and aarch64le (emulated ARM) (`docs/evidence/qnx/`), not on hardware; also on linux-sim |
| Scenarios A–K | **QNX 8.0 (VM): 11 PASS, 0 FAIL, 1 INCONCLUSIVE** (K after a re-run); 12/12 PASS on linux-sim |
| Scenario T, kernel-trace root cause | **QNX 8.0 (VM): PASS** after a parser fix (FAIL as run); names the interfering thread and its time from the real QNX kernel trace |
| Host tests | 264/264 pass |
| One-command scorecard (`scripts/judge.sh`, Docker image) | on QNX 8.0 (VM), x86_64 and emulated aarch64le alike: 15 PASS, 0 FAIL, 0 BLOCKED, browser row skipped; on linux-sim: 15 PASS, 1 BLOCKED (QNX); in Docker the browser row is SKIPPED |
| TWIG Exchange (capsules, trust lifecycle, assistant) | verified on host; Gist transport mock-tested only |
| CI | GitHub Actions: build matrix, sanitizers, pytest, non-gating TwigBench |
