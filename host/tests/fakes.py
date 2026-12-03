"""Test doubles that speak twigctl's JSON protocol. They model only what the
host code depends on; the real rules live in target/twigd/twigd.c."""
import json
import random

from twig.sim import CATALOG, FakeTwigctl  # noqa: F401  (moved into the package)

class ScriptedLLM:
    name = "scripted"

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def complete(self, system, user):
        self.prompts.append(user)
        return self.replies.pop(0)


def synthetic_events(seed=1, treat_err=0.25, pairs=6, rollback=True):
    """Events in twigd's format for a short session."""
    rng = random.Random(seed)
    t = 1_000_000_000
    ev = [{"t": t, "ev": "twigd_start", "version": "0.1.0", "name": "twig", "tick_ms": 10},
          {"t": t, "ev": "client", "state": "up", "app": "sensorfuse", "budget_ns": 1500000, "period_ns": 2000000}]
    sched = "".join(rng.choice(["CT", "TC"]) for _ in range(pairs))
    ev.append({"t": t, "ev": "exp_start", "id": "ab", "key": "filter", "control": 0, "treatment": 1,
               "control_name": "ema", "treatment_name": "kalman", "blocks": 2 * pairs, "schedule": sched})
    for b, arm in enumerate(sched):
        ev.append({"t": t, "ev": "block_start", "id": "ab", "block": b, "arm": arm})
        for w in range(5):
            t += 100_000_000
            ev.append({"t": t, "ev": "window", "app": "sensorfuse", "id": b * 5 + w, "gen": b + 2, "cycles": 50,
                       "misses": 0, "mean_ns": 8000, "p99_ns": 12000 + rng.randrange(2000), "max_ns": 15000,
                       "metric_mean": 0.5, "breach": 0, "t_start": t - 100_000_000})
        m = (treat_err if arm == "T" else 0.6) + rng.gauss(0, 0.02)
        ev.append({"t": t, "ev": "block", "id": "ab", "block": b, "arm": arm, "cycles": 200, "misses": 0,
                   "mean_ns": 8000, "p50_ns": 8192, "p99_ns": 12288, "max_ns": 15000, "metric_mean": m,
                   "metric_var": 0.01, "metric_n": 200, "washout_cycles": 50, "partial": 0})
    ev.append({"t": t, "ev": "exp_end", "id": "ab", "state": "done", "trips": 0})
    if rollback:
        t += 50_000_000
        ev.append({"t": t, "ev": "rollback", "app": "sensorfuse", "key": "filter", "from": 2, "to": 0,
                   "window_misses": 3, "window_cycles": 7, "handler_prio": 50})
        ev.append({"t": t + 2_000_000, "ev": "rollback_applied", "app": "sensorfuse", "gen": 99,
                   "detect_us": 2100.0, "latency_us": 4400.0})
    return ev
