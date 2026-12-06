# TwigBench results — platform `qnx`

git `82e532d6951bb16bb0eba7f08b6c0420cc55dc2f` (dirty files: 1), compiler `qcc 12.2.0,gcc_ntox86_64 (default)`, started 20261206-151222

| Scenario | Verdict | Windows | Misses | Max cycle (µs) | Rollbacks |
|---|---|---|---|---|---|
| T Kernel-trace root cause of a deadline miss | **FAIL** | 37 | 1 | 4314 | ctl:warmup, mpc_horizon:warmup |

## T. Kernel-trace root cause of a deadline miss — FAIL
- ✅ feature protected: rolled back by the warmup layer
- ✅ kernel trace captured: {"events": 83069, "cpus": 2, "cycles_per_sec": 3593482827, "ignored_lines": 1, "twig_markers": 0}
- ❌ misses attributed from the trace: no miss marker in the trace; the ledger records 1 misses
- ⚠️ inconclusive the interference process is named as the cause: no miss to explain
- ❌ trace markers match the ledger: the ledger has a rollback but the trace has no rollback marker
- ✅ ledger verifies: {"ok": true, "events": 50, "chains": 1, "head": "d62a4e4fb6db7963b6b19154eff18e02eebe7e521cf0e511d9e219e9365d5aa3", "seq": 49, "anchor": {"seq": 48, "head": "e94c5e1a06622937629f87714699ec2d2c7e94117ee45d1c369c509fa81aa932"}, "anchored": true}
