"""Monte-Carlo study of the TWO-LAYER guardrail exactly as twigd applies it
to a non-default configuration (SIMULATION ONLY: synthetic cycle times, not a
QNX measurement):

  layer 1, deterministic: a window with >= guard misses rolls back; while the
           configuration is new (fewer than tail_min full windows) any window
           with >= warmup_guard misses rolls back; and >= miss_budget misses
           within the last `keep` windows rolls back (sliding budget);
  layer 2, predictive:    from tail_min windows on, fit the last `keep` window
           maxima (twig/evt.py, the twin of target/twigd/evt.c) and roll back
           when the model checks pass and p_exceed_lo > risk.

Every scenario has a GROUND-TRUTH label computed from its generating model:
the true probability that a window's worst cycle exceeds the budget, compared
with the risk threshold. "Should roll back" scenarios measure detection; "should
not" scenarios measure false rollbacks. Rates carry Wilson 95 % intervals.

  python3 -m twig.evt_study [--runs 200] [--windows 300] [--seed 1] [--jobs 4] [--out f.json]
"""
from __future__ import annotations

import argparse
import json
import math
import random
from concurrent.futures import ProcessPoolExecutor

from .evt import fit

BUDGET, WINDOW = 1500e3, 50


def _exp_tail(base, scale):
    p = math.exp(-(BUDGET - base) / scale)
    return lambda r, w: base + r.expovariate(1 / scale), 1 - (1 - p) ** WINDOW


def _pareto(alpha, scale):
    p = (1 + (BUDGET - 600e3) / scale) ** -alpha
    return lambda r, w: 600e3 + scale * (r.paretovariate(alpha) - 1.0), 1 - (1 - p) ** WINDOW


class _AR1:
    """Window-level load offset following AR(1): consecutive windows are
    correlated, which breaks the independence assumption."""

    def __init__(self, phi=0.95, sd=60e3, base=600e3, scale=60e3):
        self.phi, self.sd, self.base, self.scale = phi, sd, base, scale

    def sampler(self):
        state = {"w": -1, "off": 0.0}
        phi, sd = self.phi, self.sd

        def s(r, w):
            if w != state["w"]:
                state["w"] = w
                state["off"] = phi * state["off"] + r.gauss(0, sd * math.sqrt(1 - phi * phi))
            return self.base + max(0.0, state["off"]) + r.expovariate(1 / self.scale)
        return s


def _drift(start=600e3, end=1350e3, scale=60e3, windows=300):
    """Gradual degradation (scenario C): the base cost rises linearly."""
    return lambda r, w: start + (end - start) * min(1.0, w / windows) + r.expovariate(1 / scale)


def scenarios(windows: int):
    out = {}
    for name, (desc, (smp, pw)) in {
        "safe": ("600us + Exp(60us)", _exp_tail(600e3, 60e3)),
        "borderline_safe": ("600us + Exp(75us)", _exp_tail(600e3, 75e3)),
        "risky": ("600us + Exp(90us)", _exp_tail(600e3, 90e3)),
        "very_risky": ("600us + Exp(120us)", _exp_tail(600e3, 120e3)),
        "heavy_tail": ("600us + Pareto(a=3, 60us): outside the Gumbel domain", _pareto(3.0, 60e3)),
    }.items():
        out[name] = {"desc": desc, "make": (lambda s=smp: s), "p_window": pw}
    ar = _AR1()
    out["dependent"] = {"desc": "600us + AR(1) window offset (phi .95, sd 60us) + Exp(60us)",
                        "make": ar.sampler, "p_window": None}          # truth by simulation below
    out["drift"] = {"desc": f"base rises 600->1350us over {windows} windows + Exp(60us) (gradual degradation)",
                    "make": (lambda: _drift(windows=windows)), "p_window": None}
    return out


def run_once(sampler, rng, windows, guard=3, warmup_guard=1, tail_min=12, risk=1e-3, keep=64, k=1.0,
             miss_budget=3, predictive=True):
    maxima, first_miss, rb, layer, misses_before = [], None, None, None, 0
    mring: list[int] = []
    fits = standdown = 0
    status_counts: dict[str, int] = {}
    for w in range(windows):
        m, wm = 0.0, 0
        for c in range(WINDOW):
            t = sampler(rng, w)
            if t > BUDGET:
                wm += 1
                if first_miss is None:
                    first_miss = w * WINDOW + c
            m = max(m, t)
        misses_before += wm
        mring = (mring + [wm])[-keep:]
        warm = len(maxima) < tail_min
        if wm >= (warmup_guard if warm else guard):
            rb, layer = (w + 1) * WINDOW, "warmup" if warm else "deterministic"
            break
        if sum(mring) >= miss_budget:
            rb, layer = (w + 1) * WINDOW, "budget"
            break
        maxima.append(m)
        maxima = maxima[-keep:]
        if predictive and len(maxima) >= tail_min:
            f = fit(maxima, BUDGET, k)
            fits += 1
            status_counts[f.status_name] = status_counts.get(f.status_name, 0) + 1
            standdown += not f.model_ok
            if f.model_ok and f.p_exceed_lo > risk:
                rb, layer = (w + 1) * WINDOW, "predictive"
                break
    return {"first_miss": first_miss, "rollback": rb, "layer": layer, "misses_before_rollback": misses_before,
            "fits": fits, "standdown": standdown, "status": status_counts}


def wilson(k: int, n: int, z: float = 1.96) -> list[float] | None:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def _truth_by_simulation(make, windows, seed, n_windows=20000):
    rng, s, hit = random.Random(seed ^ 0xBEEF), make(), 0
    for w in range(n_windows):
        if any(s(rng, w % windows) > BUDGET for _ in range(WINDOW)):
            hit += 1
    return hit / n_windows


def _chunk(arg):
    name, runs, windows, seed, params = arg
    sc = scenarios(windows)[name]
    rng = random.Random(f"{seed}:{name}")
    return [run_once(sc["make"](), rng, windows, **params) for _ in range(runs)]


def study(runs=200, windows=300, seed=1, jobs=1, **params) -> dict:
    sc = scenarios(windows)
    risk = params.get("risk", 1e-3)
    out = {"_meta": {"kind": "SIMULATION (synthetic cycle times; not a QNX measurement)", "runs": runs,
                     "windows": windows, "window_cycles": WINDOW, "budget_us": BUDGET / 1e3, "seed": seed,
                     "risk_per_window": risk, "guard": params.get("guard", 3),
                     "warmup_guard": params.get("warmup_guard", 1), "tail_min": params.get("tail_min", 12),
                     "k_sigma": params.get("k", 1.0), "keep": params.get("keep", 64),
                     "miss_budget": params.get("miss_budget", 3), "predictive": params.get("predictive", True)}}
    tasks = [(n, runs, windows, seed, params) for n in sc]
    if jobs > 1:
        with ProcessPoolExecutor(jobs) as ex:
            results = dict(zip(sc, ex.map(_chunk, tasks), strict=True))
    else:
        results = {n: _chunk(t) for n, t in zip(sc, tasks, strict=True)}
    for name, rs in results.items():
        pw = sc[name]["p_window"]
        if pw is None:
            pw = _truth_by_simulation(sc[name]["make"], windows, seed) if name != "drift" else None
        should = None if pw is None else pw > risk
        if name == "drift":
            should = True                       # it ends far above the budget
        n = len(rs)
        rb = [r for r in rs if r["rollback"] is not None]
        before = [r for r in rb if r["first_miss"] is None or r["rollback"] <= r["first_miss"]]
        no_miss_rb = [r for r in rb if r["first_miss"] is None]
        layers: dict[str, int] = {}
        for r in rb:
            layers[r["layer"]] = layers.get(r["layer"], 0) + 1
        delay = sorted(r["rollback"] - r["first_miss"] for r in rb
                       if r["first_miss"] is not None and r["rollback"] > r["first_miss"])
        exposure = sorted(r["misses_before_rollback"] for r in rb)
        fits = sum(r["fits"] for r in rs)
        status: dict[str, int] = {}
        for r in rs:
            for k_, v in r["status"].items():
                status[k_] = status.get(k_, 0) + v
        out[name] = {
            "desc": sc[name]["desc"],
            "true_p_window": pw, "should_roll_back": should, "runs": n,
            "runs_with_real_miss": sum(r["first_miss"] is not None for r in rs),
            "rollbacks": len(rb), "rollback_rate_ci95": wilson(len(rb), n),
            "rollback_by_layer": layers,
            "rollback_before_first_miss": len(before), "before_first_miss_ci95": wilson(len(before), n),
            "rollbacks_without_any_miss": len(no_miss_rb), "no_miss_rollback_ci95": wilson(len(no_miss_rb), n),
            "detection_delay_cycles_after_first_miss": {"median": delay[len(delay) // 2] if delay else None,
                                                        "max": delay[-1] if delay else None},
            "misses_before_rollback": {"median": exposure[len(exposure) // 2] if exposure else None,
                                       "max": exposure[-1] if exposure else None},
            "predictive_fits": fits, "predictive_standdown_rate": round(sum(r["standdown"] for r in rs) / fits, 4)
            if fits else None, "model_status": status,
        }
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--runs", type=int, default=200)
    ap.add_argument("--windows", type=int, default=300)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--tail-min", type=int, default=12)
    ap.add_argument("--k", type=float, default=1.0)
    ap.add_argument("--miss-budget", type=int, default=3, help="misses per `keep` windows (ablation: a huge value disables it)")
    ap.add_argument("--no-predictive", action="store_true", help="deterministic layer only (ablation)")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    r = study(a.runs, a.windows, a.seed, a.jobs, tail_min=a.tail_min, k=a.k, predictive=not a.no_predictive,
              miss_budget=a.miss_budget)
    text = json.dumps(r, indent=2)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
