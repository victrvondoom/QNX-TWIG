"""Monte-Carlo calibration of the analyser's tests (SIMULATION: synthetic
pair differences, not a QNX measurement). For each case: the rejection rate
at alpha of twig_analyze.paired_t and msprt_pvalue, with Wilson 95 % CIs.
A/A cases measure the false-positive rate; power cases a 0.5 sd effect.

  python3 -m twig.calibration > ../docs/evidence/sim/analyser_calibration.json
"""
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import twig_analyze as ta  # noqa: E402

from .evt_study import wilson  # noqa: E402

R = 4000
def run(gen, n, shift):
    rng = random.Random(f"{n}:{shift}:{gen.__name__}")
    t = a = 0
    for _ in range(R):
        d = [gen(rng) + shift for _ in range(n)]
        t += ta.paired_t(d)[1] < ta.ALPHA
        a += ta.msprt_pvalue(d) < ta.ALPHA
    return {"t_test_reject": t, "t_ci95": wilson(t, R), "msprt_reject": a, "msprt_ci95": wilson(a, R)}
def normal(r): return r.gauss(0, 1)
def heavy_t3(r): return r.gauss(0, 1) / math.sqrt(sum(r.gauss(0, 1) ** 2 for _ in range(3)) / 3) / math.sqrt(3)
def skewed_exp(r): return r.expovariate(1.0) - 1.0   # STRESS: not reachable in A/A (see doc)
def aa_lognormal_blocks(r): return r.lognormvariate(0, 1) - r.lognormvariate(0, 1)   # realistic A/A: iid skewed arms
def aa_drift_random_order(r):    # block-to-block drift of 1 sd, order of C/T randomised within the pair
    return r.gauss(0, 1) - r.gauss(0, 1) + (1.0 if r.random() < 0.5 else -1.0)
def main():
    out = {"_meta": {"kind": "SIMULATION: Monte-Carlo of twig_analyze.paired_t / msprt_pvalue on synthetic pair differences",
                 "replications": R, "alpha": ta.ALPHA, "seed": "deterministic per cell"}}
    for g in (normal, heavy_t3, aa_lognormal_blocks, aa_drift_random_order, skewed_exp):
        for n in (5, 15, 50):
            out[f"AA_{g.__name__}_pairs{n}"] = run(g, n, 0.0)
    for n in (5, 15, 50):
        out[f"power_normal_pairs{n}_effect0.5sd"] = run(normal, n, 0.5)
    return out


if __name__ == "__main__":
    print(json.dumps(main(), indent=1))
