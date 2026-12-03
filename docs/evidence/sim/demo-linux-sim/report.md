| experiment | flag | C→T | pairs | metric Δ% | p | p (always-valid) | p99 C→T (µs) | verdict |
|---|---|---|---|---|---|---|---|---|
| ab-kalman | filter | ema→kalman | 10 | -50.0 | 0.0043 | 0.00489 | 1.6→1.6 | **SHIP_TREATMENT** |
| guard-pf | filter | ema→particle | 0 | – | – | – | –→– | **REJECT_TREATMENT_GUARDRAIL** |

- On-target rollback latency, all applications (first deadline miss → safe variant running): n=51, p50=575.7 µs, max=2396.9 µs
- A/A calibration: no A/A experiments in this log

| application | rollbacks | rollback latency p50 / max (µs) | windows dropped | torn reads |
|---|---|---|---|---|
| sensorfuse | 1 | 2396.9 / 2396.9 | 0 | 0 |
| twigbench | 50 | 575.7 / 1577.4 | 11 | 0 |

*twigbench* is the microbenchmark: it runs cycles back to back on purpose, so it overflows its own telemetry ring, and its rollbacks are its 50 timed trials. Application rows are the ones to judge.
