"""Monte-Carlo study of the predictive guardrail, replaying exactly what
twigd does (window maxima since a flag change, Gumbel fit from tail_min
windows on, independence gate, risk threshold) on synthetic cycle times.

Per-cycle time = base + Exponential(scale): an exponential tail is in the
Gumbel domain of attraction, so this tests the method where its assumptions
hold. The 'heavy' scenario (Pareto tail) tests it where they do not.

  python3 -m twig.evt_study [--runs 200] [--windows 400]
"""
from __future__ import annotations

import argparse
import json
import math
import random

from .evt import fit

SCENARIOS = {
    # name: (description, sampler(rng) -> ns)
    "risky":  ("600us + Exp(90us): P(cycle > 1500us) = 4.5e-5", lambda r: 600e3 + r.expovariate(1 / 90e3)),
    "safe":   ("600us + Exp(60us): P(cycle > 1500us) = 3.1e-7", lambda r: 600e3 + r.expovariate(1 / 60e3)),
    "heavy":  ("600us + Pareto(a=3, 60us): heavy tail, outside the Gumbel domain",
               lambda r: 600e3 + 60e3 * (r.paretovariate(3.0) - 1.0)),
}


def run(sampler, rng, budget=1500e3, window=50, windows=400, tail_min=12, risk=1e-3, keep=64, confirm=1, k=1.0):
    maxima, first_miss, trip, streak = [], None, None, 0
    for w in range(windows):
        m = 0.0
        for c in range(window):
            t = sampler(rng)
            if t > budget and first_miss is None:
                first_miss = w * window + c
            m = max(m, t)
        maxima.append(m)
        maxima = maxima[-keep:]
        if trip is None and len(maxima) >= tail_min:
            f = fit(maxima, budget, k)
            streak = streak + 1 if (f.independent and f.p_exceed_lo > risk) else 0
            if streak >= confirm:
                trip = (w + 1) * window          # applied at the next safe point
        if trip is not None and first_miss is not None:
            break
    return first_miss, trip


def study(runs=200, windows=400, seed=1, confirm=1, tail_min=12, k=1.0):
    out = {"params": {"k_sigma": k, "confirm": confirm, "tail_min": tail_min, "risk_per_window": 1e-3, "seed": seed}}
    for name, (desc, sampler) in SCENARIOS.items():
        rng = random.Random(seed)
        before, trips, misses, lead = 0, 0, 0, []
        for _ in range(runs):
            fm, tr = run(sampler, rng, windows=windows, confirm=confirm, tail_min=tail_min, k=k)
            trips += tr is not None
            misses += fm is not None
            if tr is not None and (fm is None or tr <= fm):
                before += 1
                if fm is not None:
                    lead.append(fm - tr)
        out[name] = {"desc": desc, "runs": runs, "horizon_cycles": windows * 50,
                     "runs_with_a_real_miss": misses, "predictive_trips": trips,
                     "trips_before_first_miss": before,
                     "median_lead_cycles": sorted(lead)[len(lead) // 2] if lead else None}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=200)
    ap.add_argument("--windows", type=int, default=400)
    ap.add_argument("--confirm", type=int, default=1)
    ap.add_argument("--tail-min", type=int, default=12)
    a = ap.parse_args(argv)
    print(json.dumps(study(a.runs, a.windows, confirm=a.confirm, tail_min=a.tail_min), indent=2))


if __name__ == "__main__":
    main()
