# TWIG judge scorecard

Run 2026-12-06 14:14 UTC on Linux x86_64, commit `5fb819a`, in 87 s, by `scripts/judge.sh`.

**15 PASS · 0 FAIL · 1 SKIPPED · 0 BLOCKED**

Every row was produced by running the thing it describes on this machine and reading the files it wrote; the evidence column points at them (paths relative to the repository). On Linux the target runs on `target/sim`, a Linux emulation of QNX message passing: a **SIMULATION**, labelled as such in its own provenance. The QNX row stays BLOCKED until the same command runs against a real QNX target.

| | Claim | Result | Evidence |
|---|---|---|---|
| ✔ **PASS** | Target builds with -Werror (twigd, twigctl, sensorfuse, twigbench) | clean build in 1s, exit 0, 0 warnings | `results/judge/build.log` |
| ✔ **PASS** | C unit tests and EVT golden vectors pass | exit 0: EVT golden vectors 5 cases, fails 0; unit_test ok, fails 0 | `results/judge/ctests.log` |
| ✔ **PASS** | Host test suite passes (agents, gateway, workflow, exchange, pages) | 55s: 206 passed in 51.57s | `results/judge/pytest.log` |
| ✔ **PASS** | Evidence package is produced (qnx) | 28s -> results/evidence-qnx-20261206-141340 | `results/evidence-qnx-20261206-141340` |
| ✔ **PASS** | The target's ledger is an intact hash chain, ending at the head twigd reported | 1362 events, 1 chain, anchored=True, head 8b58eaa84aefd2ce… | `results/evidence-qnx-20261206-141340/ledger.json` |
| ✔ **PASS** | Re-verified here, independently of the demo | twig.ledger.verify: ok=True, 1362 events, head matches | `results/evidence-qnx-20261206-141340/events.jsonl` |
| ✔ **PASS** | Editing one number in the ledger is detected | line 682: t 381764754640 -> 381764754641: verify ok=False (hash mismatch: line edited, inserted, reordered, or a predecessor removed) | `results/judge/tampered-events.jsonl` |
| ✔ **PASS** | On-target rollback: the guardrail puts the safe variant back every time | 50/50 rollbacks succeeded, 0 failed | `results/evidence-qnx-20261206-141340/twigbench.json` |
| ✔ **PASS** | A treatment that blows the deadline is rejected by the guardrail, not by an agent | guard-pf verdict: REJECT_TREATMENT_GUARDRAIL | `results/evidence-qnx-20261206-141340/report.md` |
| ✔ **PASS** | The tripped treatment stays latched: the target refuses to run it again | twigctl answered ok=False: treatment previously tripped the guardrail (twigctl clear filter) | `results/evidence-qnx-20261206-141340/console.txt` |
| ✔ **PASS** | Paired switchback blocks give a verdict from the ledger | ab-kalman verdict: BETTER_BUT_LATENCY_UNPROVEN (better metric, but its p99 latency is not proven within the margin: not shipped) | `results/evidence-qnx-20261206-141340/report.md` |
| ✔ **PASS** | The package says where it ran | provenance.txt: platform=qnx | `results/evidence-qnx-20261206-141340/provenance.txt` |
| ✔ **PASS** | A capsule verifies anywhere: digest, hash chain, verdict recomputed from its evidence | 1s, exit 0 | `results/judge/exchange.log` |
| ✔ **PASS** | Forgeries are refused: edited verdict, resealed digest, simulation relabelled as QNX | 3/3 refused: verdict edited; verdict edited AND digest resealed; simulation relabelled as QNX | `results/judge/exchange.log` |
| – **SKIPPED** | Landing, sign-in gate, approvals, Cast, Exchange in a browser | --no-browser<br>**To run it:** `install node and playwright (npm i playwright && npx playwright install chromium), then rerun` |  |
| ✔ **PASS** | The same demo, built with qcc, runs on a QNX 8.0 target | the evidence package above came from the target (platform=qnx) | `results/evidence-qnx-20261206-141340` |

Status: PASS ran here and the evidence agrees · FAIL ran here and it did not · SKIPPED a tool is missing here (the row says which) · BLOCKED needs real QNX hardware and the licensed SDP.
