# Statistical validation

Everything on this page is **SIMULATION**: synthetic cycle times or synthetic
pair differences, generated on a Linux host. None of it is a QNX measurement.
It validates the *decision rules* (the guardrail's trip logic and the
analyser's tests) against known ground truth. Whether real QNX workloads
look like these models is exactly what a QNX run has to establish
(QNX_TARGET_VERIFICATION.md).

All numbers below are copied from committed evidence files, and each file
can be regenerated with the command shown. Runs are seeded, so regeneration
gives identical output.

## 1. The two-layer guardrail

twigd decides on rollback per telemetry window (`target/twigd/twigd.c`).
`host/twig/evt_study.py` applies exactly the same rules, using the same fit
(`host/twig/evt.py` is the tested twin of `target/twigd/evt.c`).

**Layer 1, deterministic** (always on, cannot be disabled):
- *window guard*: a window with ≥ `guard` misses rolls back (default 3);
- *warm-up guard*: while a non-default configuration has fewer than
  `tail_min` (12) full windows, a window with ≥ `warmup_guard` (1) miss rolls back;
- *miss budget*: ≥ `miss_budget` (3) misses within the last 64 windows rolls back.

**Layer 2, predictive tail-risk early warning** (optional: `tail_risk_ppm 0` turns it off):
- fit a Gumbel distribution to the last 64 window maxima (method of moments);
- act only if the model checks pass: runs test, lag-1 autocorrelation
  |r1| < 2/√n, PWM GEV shape ξ ≤ 0.2, and non-zero variance;
- roll back when the k-sigma lower bound of P(window max > budget) exceeds
  `tail_risk_ppm` (default 1000 ppm, i.e. 1e-3 per window).

The predictive layer can only roll back *earlier* than layer 1. It never
prevents a deterministic rollback.

### What the predictive layer is, and what it is not

It is an **early warning**: "at the rate this variant's worst cycles are
growing, a deadline miss is likely soon". It lets twigd roll back *before*
the first miss, which the deterministic layer by definition cannot do.

It is **not** a certified worst-case execution time, and nothing in this
project should be read as a timing guarantee. In particular:

- The fit sees at most 64 window maxima. The `pwcet_1e6_ns` and
  `pwcet_1e9_ns` fields in `tail` events (names kept for ledger
  compatibility) are the model's 1e-6 and 1e-9 quantiles. They are
  **extrapolations** many orders of magnitude beyond the data, and are only
  as good as the assumptions below. They are logged for inspection; no
  decision uses them. The decision uses `p_exceed_lo` at the 1e-3 level,
  which is within reach of 64 samples.
- **Assumptions:** window maxima are (1) independent and (2) identically
  distributed within a configuration, and (3) their tail is light enough for a
  Gumbel model (GEV shape ξ ≤ 0). The checks for (1) and (3) are the runs
  test, |r1| < 2/√n and PWM ξ ≤ 0.2. They are weak on short samples: passing
  them removes obvious violations but proves nothing. Nothing checks (2)
  beyond restarting the fit when the flag generation changes.
- **When assumptions fail it stands down** (`model` ≠ `ok`, `acts: false` in
  the `tail` event), and only the deterministic layer acts. Scenario E and
  the `heavy_tail` study row show this.
- The **hard guarantee** is layer 1: a configuration that misses deadlines
  is rolled back after at most `guard` misses in a window, one miss during
  warm-up, or `miss_budget` misses in 64 windows, whatever the model says.

Measurement-based probabilistic timing analysis (MBPTA) inspired the
method. Certified MBPTA needs controlled measurement protocols, hardware
randomisation or i.i.d. evidence, and far more samples. None of those are
claimed here.

### Ground truth

Each scenario has a generating model with a known, or simulated, probability
that a window's worst cycle exceeds the 1.5 ms budget (50 cycles per window).
A scenario "should roll back" when that probability is above the 1e-3 risk
threshold. Detection is measured on scenarios that should roll back, false
rollbacks on those that should not. Rates carry Wilson 95 % intervals.

### Default configuration (k = 1)

`cd host && python3 -m twig.evt_study --runs 400 --windows 300 --jobs 8 --out ../docs/evidence/sim/guardrail_study_k1.json`

| Scenario | True P(window max > budget) | Should roll back | Rollbacks | 95 % CI | Before first miss | By layer |
|---|---|---|---|---|---|---|
| safe | 1.53e-05 | no | 0/400 | 0.0000–0.0095 | 0 | – |
| borderline_safe | 3.07e-04 | no | 34/400 | 0.061–0.116 | 18 | predictive 33, warmup 1 |
| risky | 2.27e-03 | yes | 391/400 | 0.958–0.988 | 329 | predictive 382, warmup 9 |
| very_risky | 2.73e-02 | yes | 400/400 | 0.991–1.000 | 254 | budget 2, predictive 280, warmup 118 |
| heavy_tail | 1.21e-02 | yes | 206/400 | 0.466–0.564 | 12 | budget 99, predictive 49, warmup 58 |
| dependent | < 1.5e-4 (0 of 20 000 simulated windows) | no | 0/400 | 0.0000–0.0095 | 0 | – |
| drift | rises to ≈ 1 (drift ends above budget) | yes | 400/400 | 0.991–1.000 | 274 | budget 33, predictive 366, warmup 1 |

### Stricter predictive bound (k = 2)

`... --k 2 --out ../docs/evidence/sim/guardrail_study_k2.json`

| Scenario | True P(window max > budget) | Should roll back | Rollbacks | 95 % CI | Before first miss | By layer |
|---|---|---|---|---|---|---|
| safe | 1.53e-05 | no | 0/400 | 0.0000–0.0095 | 0 | – |
| borderline_safe | 3.07e-04 | no | 3/400 | 0.003–0.022 | 0 | warmup 3 |
| risky | 2.27e-03 | yes | 158/400 | 0.348–0.444 | 47 | budget 1, predictive 146, warmup 11 |
| very_risky | 2.73e-02 | yes | 400/400 | 0.991–1.000 | 148 | budget 2, predictive 288, warmup 110 |
| heavy_tail | 1.21e-02 | yes | 168/400 | 0.373–0.469 | 0 | budget 115, warmup 53 |
| dependent | < 1.5e-4 (0 of 20 000 simulated windows) | no | 0/400 | 0.0000–0.0095 | 0 | – |
| drift | rises to ≈ 1 (drift ends above budget) | yes | 400/400 | 0.991–1.000 | 154 | budget 66, predictive 334 |

### Ablation: deterministic layer only

`... --no-predictive --out ../docs/evidence/sim/guardrail_study_deterministic_only.json`

| Scenario | True P(window max > budget) | Should roll back | Rollbacks | 95 % CI | Before first miss | By layer |
|---|---|---|---|---|---|---|
| safe | 1.53e-05 | no | 0/400 | 0.0000–0.0095 | 0 | – |
| borderline_safe | 3.07e-04 | no | 3/400 | 0.003–0.022 | 0 | warmup 3 |
| risky | 2.27e-03 | yes | 11/400 | 0.015–0.049 | 0 | budget 2, warmup 9 |
| very_risky | 2.73e-02 | yes | 353/400 | 0.847–0.910 | 0 | budget 248, warmup 105 |
| heavy_tail | 1.21e-02 | yes | 168/400 | 0.373–0.469 | 0 | budget 115, warmup 53 |
| dependent | < 1.5e-4 (0 of 20 000 simulated windows) | no | 0/400 | 0.0000–0.0095 | 0 | – |
| drift | rises to ≈ 1 (drift ends above budget) | yes | 400/400 | 0.991–1.000 | 0 | budget 397, deterministic 3 |

### What this shows, and what it does not

- **Safe variants are not rolled back**: 0/400 in every configuration (CI
  upper bound 0.95 %). The `dependent` scenario (AR(1) load, true risk below
  threshold) is never rolled back either.
- **The predictive layer is what stops risky variants early.** With k = 1,
  391/400 risky runs are rolled back, 329 of them *before any deadline was
  missed*. With the deterministic layer alone, only 11/400 are rolled back
  within 300 windows, and none before a miss.
- **The cost is false rollbacks near the threshold.** The `borderline_safe`
  variant (true risk 3.1e-4, a third of the threshold) is rolled back in
  34/400 runs (8.5 %, CI 6.2–11.6 %) at k = 1. k = 2 reduces that to 3/400,
  but detects only 158/400 risky runs. k = 1 is the default because a
  needless rollback costs an experiment, while a missed one costs deadlines.
  This is a policy choice, and it is configurable (`tail_k_milli`).
- **Heavy tails are only partly covered.** For Pareto(α = 3) cycle times, the
  model correctly reports `heavy_tail` and stands down 78 % of the time. The
  deterministic budget then catches 206/400 runs (51.5 %) within 300 windows.
  Rare misses spaced more than 64 windows apart stay inside the budget. This
  is the main known limitation. Without the budget it is much worse: an
  ablation with `--no-predictive --miss-budget 1000000000` rolls back 35/200
  runs although 196/200 had real misses.
- **Gradual degradation** (drift) is always caught, 274/400 times before the
  first miss.
- The runs and autocorrelation tests are weak on 12–64 samples. Passing them
  does not prove independence; it only removes obvious violations.

## 2. The analyser's tests

`host/twig_analyze.py` judges experiments on per-pair differences between
adjacent control and treatment blocks (switchback). It reports a paired
t-test and an always-valid mSPRT p-value. A p-value is never reported as 0:
it is floored at 1e-300 and displayed as `< 1e-300`.

Monte-Carlo calibration, 4000 replications per cell, α = 0.05:

`cd host && python3 -m twig.calibration > ../docs/evidence/sim/analyser_calibration.json`

| Case | Pairs | t-test rejects (95 % CI) | mSPRT rejects (95 % CI) |
|---|---|---|---|
| AA_normal | 5 | 0.049 (0.043–0.056) | 0.043 (0.037–0.049) |
| AA_normal | 15 | 0.054 (0.047–0.061) | 0.020 (0.016–0.025) |
| AA_normal | 50 | 0.049 (0.042–0.056) | 0.017 (0.013–0.021) |
| AA_heavy_t3 | 5 | 0.031 (0.026–0.037) | 0.028 (0.023–0.033) |
| AA_heavy_t3 | 15 | 0.046 (0.040–0.053) | 0.014 (0.011–0.018) |
| AA_heavy_t3 | 50 | 0.041 (0.035–0.048) | 0.034 (0.029–0.040) |
| AA_aa_lognormal_blocks | 5 | 0.028 (0.023–0.033) | 0.020 (0.016–0.025) |
| AA_aa_lognormal_blocks | 15 | 0.035 (0.029–0.041) | 0.016 (0.012–0.020) |
| AA_aa_lognormal_blocks | 50 | 0.040 (0.034–0.046) | 0.043 (0.037–0.050) |
| AA_aa_drift_random_order | 5 | 0.050 (0.044–0.057) | 0.044 (0.038–0.051) |
| AA_aa_drift_random_order | 15 | 0.047 (0.041–0.054) | 0.020 (0.016–0.025) |
| AA_aa_drift_random_order | 50 | 0.057 (0.050–0.064) | 0.023 (0.019–0.028) |
| AA_skewed_exp | 5 | 0.124 (0.114–0.135) | 0.116 (0.106–0.126) |
| AA_skewed_exp | 15 | 0.088 (0.080–0.098) | 0.046 (0.040–0.053) |
| AA_skewed_exp | 50 | 0.074 (0.066–0.083) | 0.047 (0.041–0.054) |
| power_normal | 5 | 0.133 (0.122–0.143) | 0.116 (0.107–0.127) |
| power_normal | 15 | 0.435 (0.419–0.450) | 0.238 (0.226–0.252) |
| power_normal | 50 | 0.934 (0.926–0.942) | 0.732 (0.718–0.745) |

- **A/A false-positive rate.** Under the null, a pair difference is the
  difference of two identically distributed blocks, so it is symmetric. This
  holds for skewed metrics (`aa_lognormal_blocks`) and for drift with the
  in-pair order randomised (`aa_drift_random_order`, which twigd does). In
  all these cases the t-test rejects at or below 5 % within its CI. The
  mSPRT p-value is conservative (≈ 2–4 %).
- **Stress case, outside the design.** Strongly skewed *differences*
  (`skewed_exp`) inflate the t-test to 12 % at 5 pairs. Such differences
  cannot arise from a randomised A/A switchback. They would indicate a
  carry-over effect, which washout cycles are there to prevent. mSPRT is
  also above α at 5 pairs. Use at least 15 pairs.
- **Power.** For an effect of 0.5 SD of the pair difference, the t-test
  has 43 % power at 15 pairs and 93 % at 50. mSPRT pays for being valid at
  any stopping time: 24 % and 73 %. Small experiments miss small effects.
  A result of `INCONCLUSIVE` means exactly that.

## 3. Not validated

- No QNX measurement of real cycle-time distributions. The guardrail's
  defaults are tuned on synthetic models only.
- No validation of the EVT fit's *timing* on target (a closed-form fit with
  no allocation, but unmeasured on QNX).
- Release jitter is not measured at all (ENGINEERING_FINDINGS.md T15).
- The A/A experiments on a real target, which would calibrate the whole
  pipeline end to end, have not been run.
