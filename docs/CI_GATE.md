# The TWIG CI gate

`twig gate` turns a TWIG run into one CI verdict, so TWIG fits into the
pipeline a team already has:

```
commit → build → deploy → guarded experiment → ledger verification → CI verdict
         (make / qcc)  (scp)  (twigd on the target)  (twig gate)       (exit 0 / 1 / 2)
```

It reads an **evidence package** (`scripts/evidence.sh`) or a **TwigBench
results directory** (`twig bench run`, with `summary.json`), recomputes
everything it judges from the target's hash-chained ledger, applies a small
JSON policy, and writes SARIF 2.1.0 (GitHub code scanning), JUnit XML, JSON and
a Markdown summary. Standard library only.

The gate never takes a stored verdict on its word. `report.md`, `report.html`,
`ledger.json`, `twigbench.json`, `summary.json` and `verdict.json` are treated
as claims, and a claim that disagrees with the recomputation makes the evidence
invalid.

## Usage

Run from `host/` (or with `PYTHONPATH=host`):

```bash
python3 -m twig gate DIR [--policy FILE] [--require-platform qnx|linux-sim|any] \
    [--sarif OUT] [--junit OUT] [--json OUT] [--markdown OUT] [-q]
```

```bash
# the committed QNX VM run passes a QNX requirement
PYTHONPATH=host python3 -m twig gate docs/evidence/qnx/demo-qnx-x86_64-qemu --require-platform qnx
# the committed linux-sim rehearsal cannot: exit 1
PYTHONPATH=host python3 -m twig gate docs/evidence/sim/demo-linux-sim --require-platform qnx
# scenarios A–K on the QNX VM, with reports for CI
PYTHONPATH=host python3 -m twig gate docs/evidence/qnx/twigbench-qnx-x86_64-qemu --require-platform qnx \
    --policy examples/twig-gate-policy.json --sarif gate.sarif --junit gate.junit.xml --json gate.json
```

The same, with the build and the run in front of it, is one script
(`scripts/ci-gate.sh`, which `action.yml` runs):

```bash
scripts/ci-gate.sh          # build for linux-sim, run the guarded demo, gate it (SIMULATION)
TWIG_GATE_DIR=docs/evidence/qnx/demo-qnx-x86_64-qemu TWIG_GATE_REQUIRE=qnx scripts/ci-gate.sh
source ~/qnx800/qnxsdp-env.sh && TWIG_GATE_RUN=qnx TARGET=root@<ip> ARCH=x86_64 scripts/ci-gate.sh
```

Its environment: `TWIG_GATE_RUN` (`none`, `linux-sim`, `qnx`; default `none`
when `TWIG_GATE_DIR` is set, else `linux-sim`), `TWIG_GATE_DIR`,
`TWIG_GATE_REQUIRE` (default `any`), `TWIG_GATE_POLICY`, `TWIG_GATE_OUT`
(default `results/gate`; it gets `gate.sarif`, `gate.junit.xml`, `gate.json`,
`gate.md`, and `evidence.log` when it ran the demo).

## Exit codes

| Exit | Meaning | Typical cause |
|---|---|---|
| **0** | pass | intact, anchored ledger; platform as required; no policy violation (warnings allowed) |
| **1** | policy violation | linux-sim evidence with `--require-platform qnx`; a scenario FAIL; a forbidden or unexpected experiment verdict; a rollback over the policy's limits |
| **2** | evidence invalid, tampered or unreadable | an edited ledger line; an anchor that is not in the ledger; a stored verdict or platform label that the evidence contradicts (a simulation relabelled as QNX); missing files. Also when the gate cannot run: a policy file with an unknown key or a bad value |

Exit 2 wins over exit 1: nothing recomputed from a broken chain is used.

## Policy

A JSON object. Every key is optional; omitted keys keep the defaults below.
Keys starting with `_` are comments. Any other unknown key, or a bad value, is
an error (exit 2): a typo must not quietly loosen the gate.
[`examples/twig-gate-policy.json`](../examples/twig-gate-policy.json) is a
worked example for the demo.

Defaults:

```json
{
  "require_platform": "any",
  "ledger": {"missing_anchor": "warn"},
  "experiments": {
    "forbidden_verdicts": [],
    "warn_verdicts": ["BETTER_BUT_LATENCY_UNPROVEN", "INCONCLUSIVE", "INSUFFICIENT_DATA", "ABORTED"],
    "expect": {}
  },
  "rollbacks": {"max_count": null, "max_latency_us": null, "ignore_apps": ["twigbench"],
                "require_benchmark_ok": true},
  "scenarios": {"inconclusive": "warn", "required": []}
}
```

| Field | Meaning |
|---|---|
| `require_platform` | `qnx`, `linux-sim` or `any`. `--require-platform` overrides it. The platform is the one twigd wrote into its own ledger, never a label. `qnx` is met only by a ledger from twigd built for QNX; linux-sim (the Linux emulation of QNX IPC) never meets it. The requirement is exact: QNX evidence does not meet `linux-sim` either. |
| `ledger.missing_anchor` | `warn` or `fail`: what to do when there is no `{seq, head}` anchor from twigd (no `final_status.json`). Without one, a truncated tail cannot be detected. TwigBench scenario F kills twigd on purpose, so it has none. An anchor that is present but not in the ledger is always exit 2. |
| `experiments.expect` | `{"experiment-id": ["VERDICT", ...]}`. The recomputed verdict must be one of these, and the experiment must exist. When an experiment is listed here, this decides it, and the two lists below do not apply to it. |
| `experiments.forbidden_verdicts` | Recomputed verdicts that fail the gate (exit 1), for experiments not in `expect`. |
| `experiments.warn_verdicts` | Recomputed verdicts reported as warnings, for experiments not in `expect`. |
| `rollbacks.max_count` | Most `rollback_applied` events allowed (one per rollback an application applied), `null` for no limit. |
| `rollbacks.max_latency_us` | Highest `latency_us` allowed on any `rollback_applied` (first deadline miss to safe variant running), `null` for no limit. |
| `rollbacks.ignore_apps` | Applications left out of both limits. The default leaves out `twigbench`, whose 50 rollbacks are its timed benchmark trials. |
| `rollbacks.require_benchmark_ok` | `twigbench.json`'s rollback benchmark must have `ok == trials` and `failed == 0` (exit 1 otherwise; a warning when `false`). |
| `scenarios.inconclusive` | `warn`, `fail` or `pass`: what an INCONCLUSIVE scenario does. A FAIL always fails the gate. |
| `scenarios.required` | Scenario ids that must be in the TwigBench results. |

Verdicts (from `host/twig_analyze.py`): `SHIP_TREATMENT`, `KEEP_CONTROL`,
`BETTER_BUT_LATENCY_UNPROVEN`, `INCONCLUSIVE`, `INSUFFICIENT_DATA`,
`REJECT_TREATMENT_GUARDRAIL`, `ABORTED`. The gate recomputes them with the
analyser's own defaults (α = 0.05, p99 non-inferiority margin 10 % of the
control). It computes no new statistics.

### Shippable, defined

**Shippable means `SHIP_TREATMENT`, and nothing else.** A treatment is
shippable only when it tripped no guardrail, its experiment was not aborted,
its metric improved significantly, and its p99 latency was proven
non-inferior. These are the analyser's own conditions. This rule (TG007) is
always on, and no policy can turn it off:

- a stored report (`report.md`, `report.html`) that marks a treatment
  `SHIP_TREATMENT` when the evidence shows a guardrail trip, an abort or
  unproven latency is refused (exit 2);
- a recomputed `SHIP_TREATMENT` that fails any of those conditions fails the
  gate (exit 1). That would be an analyser defect: the check is defence in depth;
- `REJECT_TREATMENT_GUARDRAIL` and `BETTER_BUT_LATENCY_UNPROVEN` are reported
  as *not shippable*, with the reason;
- a `SHIP_TREATMENT` measured on linux-sim raises a warning (TG012). Its
  latency proof comes from Linux scheduling and says nothing about QNX.

A guardrail rejection is not a gate failure by default. In the demo it is the
expected result: the target rejected the unsafe treatment. To make it a test,
put it in `expect` (`"guard-pf": ["REJECT_TREATMENT_GUARDRAIL"]`), or put it
in `forbidden_verdicts` when a rejected candidate should fail the build.

## Rules (SARIF)

Each finding has a rule id. SARIF results are emitted only for problems:
`error` for exit-1 and exit-2 findings (exit-2 ones carry
`properties.evidenceInvalid: true`), and `warning` for warnings. Each result
points at an evidence file and, where there is one, the line: for example
`events.jsonl` line N for a broken chain or the offending rollback, and
`report.md` line N for a contradicted verdict. URIs are relative to the
working directory when the evidence is under it, which is the repository
root in GitHub Actions, and `file://` URIs otherwise.

| Rule | Name | Checks | On failure |
|---|---|---|---|
| TG001 | EvidenceReadable | the files the gate needs exist and parse (package: `events.jsonl`, `provenance.txt`; TwigBench: `summary.json`, each scenario's `events.jsonl`) | 2 |
| TG002 | LedgerChain | every ledger is an intact SHA-256 hash chain with consecutive `seq` (`twig.ledger.verify`) | 2 |
| TG003 | LedgerAnchor | the `{seq, head}` twigd reported (`final_status.json`) is a line of the ledger, with that hash | 2 if contradicted; missing: `ledger.missing_anchor` |
| TG004 | StoredResultsAgree | `ledger.json`, `report.md`, `report.html`, `twigbench.json` (rollback count against the ledger), `summary.json` and `verdict.json` agree with the recomputation | 2 |
| TG005 | PlatformConsistent | `provenance.txt` (`platform=` and the `NOTE=SIMULATION` label), `twigbench.json`, `summary.json` (`platform`, `simulation`) and `verdict.json` agree with the platform in the ledger (TWIG Exchange's rule, `capsule._classify`) | 2 |
| TG006 | PlatformRequired | the ledger's platform is the required one | 1 |
| TG007 | UnsafeNotShippable | nothing that tripped the guardrail, was aborted or has unproven p99 latency is marked `SHIP_TREATMENT` | 2 (stored claim), 1 (recomputed) |
| TG008 | ExperimentVerdictPolicy | recomputed experiment verdicts against `expect`, `forbidden_verdicts`, `warn_verdicts` | 1 or warning |
| TG009 | RollbackLimits | `rollback_applied` count and latency against `max_count`, `max_latency_us` | 1 |
| TG010 | RollbackBenchmark | `twigbench.json`: every timed on-target rollback trial succeeded | 1 (warning if not required) |
| TG011 | ScenarioVerdict | TwigBench scenario verdicts, recomputed with each scenario's own criteria (`bench.collect`, `bench.judge`) | FAIL: 1; INCONCLUSIVE: `scenarios.inconclusive` |
| TG012 | SimulationShippable | a `SHIP_TREATMENT` measured on linux-sim | warning |

JUnit XML has one test case per finding, passes included. A policy violation
is a `<failure>`, invalid evidence is an `<error>`, and a warning is a passing
case with `<system-out>WARNING ...`. The JSON report holds the result, the
effective policy, the recomputed experiments and scenarios (with the stored
verdicts beside them), the rollback figures and every finding.

## GitHub Action

`action.yml` at the repository root is a composite action that runs
`scripts/ci-gate.sh` from its own checkout. In your repository's workflow:

```yaml
jobs:
  twig:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      security-events: write          # only for upload-sarif
    steps:
      - uses: actions/checkout@v5
      # ... build, deploy and run your guarded experiment; collect its evidence package ...
      - uses: victrvondoom/QNX-TWIG@<commit-sha>
        with:
          evidence-dir: results/evidence-qnx-20261206-114315
          require-platform: qnx
          policy: .twig/gate-policy.json
          upload-sarif: "true"
```

| Input | Default | |
|---|---|---|
| `run` | `none` when `evidence-dir` is set, else `linux-sim` | `none` gates `evidence-dir`. `linux-sim` builds TWIG's target code for the Linux simulation and runs TWIG's own guarded demo (`scripts/evidence.sh`), then gates it: a pipeline smoke test, labelled SIMULATION. `qnx`: see below. |
| `evidence-dir` | | an evidence package or a TwigBench results directory |
| `require-platform` | `any` | `qnx`, `linux-sim` or `any` |
| `policy` | | policy JSON |
| `output-dir` | `results/gate` | `gate.sarif`, `gate.junit.xml`, `gate.json`, `gate.md` |
| `upload-sarif` | `false` | upload to code scanning with `github/codeql-action/upload-sarif@v4` (needs `security-events: write`) |
| `sarif-category` | `twig-gate` | code scanning category |
| `fail` | `true` | `false` reports without failing the step |
| `target`, `arch` | `x86_64` | for `run: qnx` |

Outputs: `exit-code`, `result` (`PASS`, `FAIL`, `INVALID`), `evidence-dir`,
`sarif`, `junit`, `json`. The Markdown summary goes to the job's step summary.
The SARIF upload runs before the step fails, so findings reach code scanning
even when the gate fails.

**`run: qnx` needs your own runner.** It runs `scripts/evidence.sh` with
`TARGET`. That builds with `qcc` and runs the demo on the target over ssh. It
needs the licensed QNX SDP 8.0, sourced so that `qcc` is on `PATH`, an ssh key
for the target, and network access to it. GitHub-hosted runners have none of
these, so it works only on a self-hosted runner you set up. This repository's
CI does not run it, and it has not been run through the action: the committed
QNX evidence was produced by hand with `scripts/judge.sh` and `scripts/evidence.sh`.
For your own application rather than TWIG's demo, produce its evidence package
in your pipeline, then gate it with `run: none` and `evidence-dir`.

This repository's CI (`.github/workflows/ci.yml`, job `gate`) uses the action
as `./` three ways: it runs the linux-sim demo and gates it with the example
policy; it gates the committed QNX VM evidence with `require-platform: qnx`;
and it checks that the committed linux-sim evidence fails
`--require-platform qnx` with exit 1. The SARIF is kept as an artifact and is
not uploaded to code scanning there.

## What is verified, and what is not

| Verified by recomputation | Not verified |
|---|---|
| every ledger line is bound to the next by SHA-256, and `seq` counts without gaps | **who produced the evidence.** A chain proves consistency, not authenticity. Someone who rewrites a whole ledger, recomputes every hash and edits `final_status.json` to match is not detected. That needs signatures, which TWIG does not have yet |
| the head twigd reported is in the ledger (a truncated or replaced log is caught when an anchor exists) | that the anchor came from the target: it is a file in the same directory |
| the platform is the one twigd compiled into its ledger lines; every label that contradicts it is refused | that a `qnx` ledger ran on hardware rather than a virtual machine: the committed QNX runs are VMs, and the ledger does not say which |
| experiment verdicts, p-values and latency non-inferiority, by `twig_analyze` from the block events | anything the ledger does not record: application correctness, or behaviour outside the experiment windows |
| scenario verdicts, by each scenario's own criteria in `twig/scenarios.py` | criteria that read files outside the chain (`app.out`, `ctl-*.json`, `final_*.json`): those files are evidence, but they are not hash-chained |
| rollback counts and latencies from `rollback_applied` events | `twigbench.json` timings other than the rollback count: it is not hash-chained; only its rollback count is checked against the ledger |
| | `build.log`, `uname.txt`, `pidin-info.txt` and the binary SHA-256 in `provenance.txt`: these are declarations. The gate reads only `platform=` and the `NOTE=SIMULATION` label from `provenance.txt`, and checks them against the ledger |
