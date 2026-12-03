# QNX-Twig concepts

## twig-safepoint: Safe points
Source: target/libtwig/twig.c
A flag value changes only at twig_cycle_begin(), the start of a cycle. Inside one cycle every twig_get() returns the same value. If nothing changed, twig_cycle_begin() costs one atomic load of the flag table's sequence counter.

## twig-switchback: Paired switchback experiments
Source: target/twigd/twigd.c
One device cannot be split like web users, so twigd alternates control (C) and treatment (T) over time blocks. Blocks come in pairs and each pair is CT or TC at random (seeded), which balances slow drifts such as temperature or load. The first washout cycles after every switch are excluded from statistics (not from the guardrail). Analysis uses per-pair differences. Parameters: block_ms (50..60000), blocks (even, 2..200), washout (cycles, at most half a block), guard (deadline misses per telemetry window that trip a rollback, at least 1), seed.

## twig-guardrail: Guardrail and rollback
Source: target/twigd/twigd.c
Each application declares a per-cycle compute budget. When a telemetry window counts guard deadline misses, libtwig closes the window and sends a BREACH pulse. twigd rolls every flag of that application that is not at its safe value back to it (experiment control, else the declared default), latches the bad value so it cannot be set again until `twigctl clear KEY`, and aborts the experiment. A breach under the safe configuration is reported as baseline_breach: there is nothing safer to roll back to.

## twig-admission: Admission control
Source: target/twigd/twigd.c
twigd validates a whole experiment spec and lists every reason for rejection: unknown flag, no live owner, control equals treatment, values outside the declared schema, latched treatment, odd or out-of-range blocks, block shorter than two telemetry windows, washout over half a block, guard of 0 or larger than the window, or another experiment still running or reporting. No caller, including an AI planner, can bypass it.

## twig-failsafe: Fail-safe on supervisor loss
Source: target/libtwig/twig.c
If a pulse to twigd fails or twigd's heartbeat is older than 50 ticks (minimum 100 ms), the client switches to its declared defaults and stops experimenting.

## twig-verdicts: Verdicts
Source: host/twig_analyze.py
SHIP_TREATMENT needs a significant improvement in the quality metric (paired t-test) and p99 latency non-inferior within the margin. KEEP_CONTROL means significantly worse. BETTER_BUT_LATENCY_UNPROVEN means better quality but latency not shown to be within the margin. REJECT_TREATMENT_GUARDRAIL means the guardrail tripped. The always-valid p-value supports stopping early while watching live.
