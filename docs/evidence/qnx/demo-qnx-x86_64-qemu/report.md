| experiment | flag | C→T | pairs | metric Δ% | p | p (always-valid) | p99 C→T (µs) | verdict |
|---|---|---|---|---|---|---|---|---|
| ab-kalman | filter | ema→kalman | 10 | -65.4 | 0.00222 | 0.000586 | 6.2→6.1 | **BETTER_BUT_LATENCY_UNPROVEN** |
| guard-pf | filter | ema→particle | 0 | – | – | – | –→– | **REJECT_TREATMENT_GUARDRAIL** |

- On-target rollback latency, all applications (first deadline miss → safe variant running): n=51, p50=1594.3 µs, max=3678.9 µs
- A/A calibration: no A/A experiments in this log

| application | rollbacks | rollback latency p50 / max (µs) | windows dropped | torn reads |
|---|---|---|---|---|
| sensorfuse | 1 | 3678.9 / 3678.9 | 0 | 0 |
| twigbench | 50 | 1594.3 / 1674.0 | 2992 | 987 |

*twigbench* is the microbenchmark: it runs cycles back to back on purpose, so it overflows its own telemetry ring, and its rollbacks are its 50 timed trials. Application rows are the ones to judge.
