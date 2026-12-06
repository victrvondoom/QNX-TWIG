# TwigBench results — platform `qnx`

git `82e532d6951bb16bb0eba7f08b6c0420cc55dc2f` (dirty files: 1), compiler `qcc 12.2.0,gcc_ntox86_64 (default)`, started 20261206-151222

| Scenario | Verdict | Windows | Misses | Max cycle (µs) | Rollbacks |
|---|---|---|---|---|---|
| T Kernel-trace root cause of a deadline miss | **PASS** | 37 | 1 | 4314 | ctl:warmup, mpc_horizon:warmup |

## T. Kernel-trace root cause of a deadline miss — PASS
- ✅ feature protected: rolled back by the warmup layer
- ✅ kernel trace captured: {"events": 83069, "cpus": 2, "cycles_per_sec": 3593482827, "ignored_lines": 1, "twig_markers": 4}
- ✅ misses attributed from the trace: {"misses": 1, "explained": 1, "first": "pid 757785 (twigload) tid 1 prio 60 ran 3.02 ms of the 4.31 ms cycle (budget 2.00 ms) while the loop (prio 40) was ready"}
- ✅ the interference process is named as the cause: pid 757785 (twigload) tid 1 prio 60 ran 3.02 ms of the 4.31 ms cycle (budget 2.00 ms) while the loop (prio 40) was ready
- ✅ trace markers match the ledger: [{"key": "ctl", "mode": "warmup", "seq": 12, "h": "26de91341ee162c6", "match": true}, {"key": "mpc_horizon", "mode": "warmup", "seq": 13, "h": "bfd9f3b70c7d51ce", "match": true}]
- ✅ ledger verifies: {"ok": true, "events": 50, "chains": 1, "head": "d62a4e4fb6db7963b6b19154eff18e02eebe7e521cf0e511d9e219e9365d5aa3", "seq": 49, "anchor": {"seq": 48, "head": "e94c5e1a06622937629f87714699ec2d2c7e94117ee45d1c369c509fa81aa932"}, "anchored": true}
