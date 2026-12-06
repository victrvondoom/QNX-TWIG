| experiment | flag | C→T | pairs | metric Δ% | p | p (always-valid) | p99 C→T (µs) | verdict |
|---|---|---|---|---|---|---|---|---|
| ab-kalman | filter | ema→kalman | 10 | -57.0 | 0.0288 | 0.048 | 67.2→77.4 | **BETTER_BUT_LATENCY_UNPROVEN** |
| guard-pf | filter | ema→particle | 0 | – | – | – | –→– | **REJECT_TREATMENT_GUARDRAIL** |

- On-target rollback latency, all applications (first deadline miss → safe variant running): n=51, p50=2518.7 µs, max=4500.7 µs
- A/A calibration: no A/A experiments in this log

| application | rollbacks | rollback latency p50 / max (µs) | windows dropped | torn reads |
|---|---|---|---|---|
| sensorfuse | 1 | 4500.7 / 4500.7 | 0 | 0 |
| twigbench | 50 | 2518.7 / 2871.3 | 3535 | 448 |

*twigbench* is the microbenchmark: it runs cycles back to back on purpose, so it overflows its own telemetry ring, and its rollbacks are its 50 timed trials. Application rows are the ones to judge.
