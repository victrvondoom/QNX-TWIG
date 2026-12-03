#!/usr/bin/env python3
"""Analyse a twigd events.jsonl captured on a QNX target.

Statistics are computed on *blocks* of the paired switchback schedule, never
on individual cycles, because consecutive cycles of a control loop are
autocorrelated. Each pair of adjacent blocks holds one control and one
treatment block in random order, so per-pair differences are independent.

Per experiment:
  * quality metric (lower is better by default): paired t-test on per-pair
    differences, plus an always-valid mSPRT p-value (Johari et al., 2017) so
    the result stays valid even if someone watched it while it ran;
  * latency: one-sided paired non-inferiority test on block p99, margin 10 %
    of the control p99;
  * guardrail trips and measured on-target rollback latency.

Standard library only, so it also runs with python3 on the QNX target.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from dataclasses import dataclass, field

ALPHA = 0.05
# A p-value is never reported as 0: below this it is reported as "< 1e-300"
# (an exact 0 would claim certainty no finite sample gives).
P_FLOOR = 1e-300


def fmt_p(p) -> str:
    if not isinstance(p, (int, float)) or p != p:
        return "–"
    return "< 1e-300" if p <= P_FLOOR else f"{p:.1e}" if p < 1e-4 else f"{p:.3g}"
NONINF_MARGIN = 0.10


# ------------------------------------------------------------ distributions --

def _betacf(a: float, b: float, x: float) -> float:
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c if abs(c) > 1e-300 else 1e300
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c if abs(c) > 1e-300 else 1e300
        de = d * c
        h *= de
        if abs(de - 1.0) < 1e-14:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    if x < (a + 1.0) / (a + b + 2.0):
        return math.exp(lbt) * _betacf(a, b, x) / a
    return 1.0 - math.exp(lbt) * _betacf(b, a, 1.0 - x) / b


def t_cdf(t: float, df: float) -> float:
    x = df / (df + t * t)
    tail = 0.5 * betainc(df / 2.0, 0.5, x)
    return 1.0 - tail if t >= 0 else tail


def mean(v):
    return sum(v) / len(v)


def sd(v):
    m = mean(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def paired_t(d: list[float]) -> tuple[float, float]:
    """Two-sided paired t-test on differences d. Returns (t, p), p >= P_FLOOR.
    The two-sided tail is I_x(df/2, 1/2) computed directly (1 - cdf would
    cancel to 0 for large t). Zero variance with a non-zero mean has t = inf:
    p is reported at the floor, and analyse() notes that the test degenerated."""
    n = len(d)
    if n < 2:
        return 0.0, 1.0
    s = sd(d)
    if s == 0.0:
        return (0.0, 1.0) if mean(d) == 0.0 else (math.copysign(math.inf, mean(d)), P_FLOOR)
    t = mean(d) / (s / math.sqrt(n))
    df = n - 1
    return t, min(1.0, max(P_FLOOR, betainc(df / 2.0, 0.5, df / (df + t * t))))


def msprt_pvalue(d: list[float]) -> float:
    """Always-valid p-value for H0: E[d] = 0 with a N(0, tau^2) mixture,
    tau^2 = sigma^2 (plug-in sample variance of all pairs)."""
    if len(d) < 2:
        return 1.0
    var = sd(d) ** 2
    if var == 0.0:
        return 1.0 if mean(d) == 0.0 else P_FLOOR
    tau2, log_lam_max, s = var, 0.0, 0.0
    for n, x in enumerate(d, 1):
        s += x
        dbar = s / n
        log_lam = 0.5 * math.log(var / (var + n * tau2)) + \
            n * n * tau2 * dbar * dbar / (2.0 * var * (var + n * tau2))
        log_lam_max = max(log_lam_max, log_lam)
    return max(P_FLOOR, math.exp(-log_lam_max))   # log space: strong effects overflow exp()


# ---------------------------------------------------------------- analysis --

@dataclass
class Experiment:
    id: str
    spec: dict = field(default_factory=dict)
    blocks: list[dict] = field(default_factory=list)
    end: dict | None = None
    rollbacks: list[dict] = field(default_factory=list)


def load(path: str) -> tuple[dict[str, Experiment], list[dict], list[dict]]:
    exps: dict[str, Experiment] = {}
    applied: list[dict] = []
    other: list[dict] = []
    current: Experiment | None = None
    with open(path, encoding="utf-8") as f:
        for ln, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                e = json.loads(line)
            except json.JSONDecodeError as exc:
                raise SystemExit(f"{path}:{ln}: invalid JSON: {exc}") from None
            kind = e.get("ev")
            if kind == "exp_start":
                current = exps.setdefault(e["id"], Experiment(e["id"]))
                current.spec = e
            elif kind == "block" and e.get("id") in exps:
                exps[e["id"]].blocks.append(e)
            elif kind == "exp_end" and e.get("id") in exps:
                exps[e["id"]].end = e
            elif kind == "rollback" and current is not None:
                current.rollbacks.append(e)
            elif kind == "rollback_applied":
                applied.append(e)
            else:
                other.append(e)
    return exps, applied, other


def pairs(blocks: list[dict], key: str) -> tuple[list[float], list[float], list[float]]:
    """Per-pair (treatment - control) differences of `key`, plus the per-pair
    control and treatment values. Partial or empty blocks void their pair."""
    by = {b["block"]: b for b in blocks}
    d, c_vals, t_vals = [], [], []
    for p in range(0, max(by) + 1 if by else 0, 2):
        a, b = by.get(p), by.get(p + 1)
        if not a or not b or a["partial"] or b["partial"]:
            continue
        if a["metric_n"] == 0 or b["metric_n"] == 0 or a["cycles"] == 0 or b["cycles"] == 0:
            continue
        c, t = (a, b) if a["arm"] == "C" else (b, a)
        d.append(t[key] - c[key])
        c_vals.append(c[key])
        t_vals.append(t[key])
    return d, c_vals, t_vals


def analyse(x: Experiment, higher_is_better: bool = False) -> dict:
    r: dict = {"id": x.id, "key": x.spec.get("key"), "control": x.spec.get("control"),
               "treatment": x.spec.get("treatment"), "blocks_reported": len(x.blocks),
               "control_name": x.spec.get("control_name", x.spec.get("control")),
               "treatment_name": x.spec.get("treatment_name", x.spec.get("treatment")),
               "state": (x.end or {}).get("state", "incomplete"),
               "trips": (x.end or {}).get("trips", 0)}
    d, c, t = pairs(x.blocks, "metric_mean")
    r["pairs"] = len(d)
    if len(d) >= 2:
        tstat, p = paired_t(d)
        r["metric"] = {"control_mean": mean(c), "treatment_mean": mean(t),
                       "delta": mean(d), "delta_pct": 100.0 * mean(d) / mean(c) if mean(c) else None,
                       "t": tstat, "p": p, "p_always_valid": msprt_pvalue(d)}
        if sd(d) == 0.0 and mean(d) != 0.0:
            r["metric"]["note"] = "every pair had the same difference: the t-test degenerates; p is a floor, not an estimate"
    dl, cl, tl = pairs(x.blocks, "p99_ns")
    if len(dl) >= 2:
        margin = NONINF_MARGIN * mean(cl)
        s = sd(dl)
        if s == 0.0:
            # identical differences (p99 is bucketed, so this happens): decided
            # exactly by mean - margin; the floor stands for "no sampling doubt"
            p_ni = P_FLOOR if mean(dl) < margin else 1.0
        else:
            p_ni = max(P_FLOOR, t_cdf((mean(dl) - margin) / (s / math.sqrt(len(dl))), len(dl) - 1))
        r["latency_p99"] = {"control_ns": mean(cl), "treatment_ns": mean(tl),
                            "margin_ns": margin, "p_noninferior": p_ni}
        if s == 0.0:
            r["latency_p99"]["note"] = "no variance across pairs: decided by the sign of mean(diff) - margin"
    r["verdict"] = verdict(r, higher_is_better)
    return r


def verdict(r: dict, higher_is_better: bool) -> str:
    if r["trips"] or r["state"] == "aborted":
        return "REJECT_TREATMENT_GUARDRAIL" if r["trips"] else "ABORTED"
    m = r.get("metric")
    if not m:
        return "INSUFFICIENT_DATA"
    better = m["delta"] > 0 if higher_is_better else m["delta"] < 0
    if m["p"] < ALPHA and not better:
        return "KEEP_CONTROL"
    if m["p"] < ALPHA and better:
        lat = r.get("latency_p99")
        if lat and lat["p_noninferior"] < ALPHA:
            return "SHIP_TREATMENT"
        return "BETTER_BUT_LATENCY_UNPROVEN"
    return "INCONCLUSIVE"


def summarise(path: str, higher_is_better: bool = False) -> dict:
    exps, applied, other = load(path)
    results = [analyse(x, higher_is_better) for x in exps.values()]
    aa = [r for r in results if r["id"].startswith("aa") and "metric" in r]
    lat = sorted(a["latency_us"] for a in applied)
    out = {"experiments": results,
           "rollback_latency_us": {"n": len(lat), "max": lat[-1] if lat else None,
                                   "p50": lat[len(lat) // 2] if lat else None},
           "aa_calibration": {"n": len(aa),
                              "false_positives": sum(1 for r in aa if r["metric"]["p"] < ALPHA)},
           "drops": sum(e.get("lost", 0) for e in other if e.get("ev") == "drop"),
           "torn": sum(1 for e in other if e.get("ev") == "torn"),
           # per application: twigbench's microbenchmark deliberately floods its
           # own ring, which must not be read as the application losing data
           "by_app": _by_app(applied, other),
           "admission_rejections": [e for e in other if e.get("ev") == "admission" and not e.get("ok")]}
    return out


def _by_app(applied: list[dict], other: list[dict]) -> dict:
    out: dict = {}
    def slot(app):
        return out.setdefault(app or "?", {"windows_dropped": 0, "torn_reads": 0, "rollbacks": 0,
                                           "rollback_latency_us": []})
    for e in other:
        if e.get("ev") == "drop":
            slot(e.get("app"))["windows_dropped"] += e.get("lost", 0)
        elif e.get("ev") == "torn":
            slot(e.get("app"))["torn_reads"] += 1
    for a in applied:
        x = slot(a.get("app"))
        x["rollbacks"] += 1
        x["rollback_latency_us"].append(a["latency_us"])
    for x in out.values():
        lat = sorted(x.pop("rollback_latency_us"))
        x["rollback_latency_us"] = {"n": len(lat), "p50": lat[len(lat) // 2] if lat else None,
                                    "max": lat[-1] if lat else None}
    return out


def markdown(s: dict) -> str:
    lines = ["| experiment | flag | C→T | pairs | metric Δ% | p | p (always-valid) | p99 C→T (µs) | verdict |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in s["experiments"]:
        m, l = r.get("metric", {}), r.get("latency_p99", {})
        fmt = lambda v, f: (f % v) if isinstance(v, (int, float)) else "–"
        lines.append(f"| {r['id']} | {r['key']} | {r['control_name']}→{r['treatment_name']} | {r['pairs']} | "
                     f"{fmt(m.get('delta_pct'), '%+.1f')} | {fmt_p(m.get('p'))} | "
                     f"{fmt_p(m.get('p_always_valid'))} | "
                     f"{fmt(l.get('control_ns', 0) / 1000 if l else None, '%.1f')}→"
                     f"{fmt(l.get('treatment_ns', 0) / 1000 if l else None, '%.1f')} | **{r['verdict']}** |")
    rb, aa = s["rollback_latency_us"], s["aa_calibration"]
    lines += ["", f"- On-target rollback latency, all applications (first deadline miss → safe variant running): "
                  f"n={rb['n']}, p50={rb['p50']} µs, max={rb['max']} µs",
              f"- A/A calibration: {aa['false_positives']}/{aa['n']} false positives at α={ALPHA}"
              if aa["n"] else "- A/A calibration: no A/A experiments in this log",
              "", "| application | rollbacks | rollback latency p50 / max (µs) | windows dropped | torn reads |",
              "|---|---|---|---|---|"]
    for app, x in sorted(s.get("by_app", {}).items()):
        r = x["rollback_latency_us"]
        lines.append(f"| {app} | {x['rollbacks']} | {r['p50'] if r['n'] else '–'} / {r['max'] if r['n'] else '–'} | "
                     f"{x['windows_dropped']} | {x['torn_reads']} |")
    if "twigbench" in s.get("by_app", {}):
        lines.append("\n*twigbench* is the microbenchmark: it runs cycles back to back on purpose, so it "
                     "overflows its own telemetry ring, and its rollbacks are its 50 timed trials. "
                     "Application rows are the ones to judge.")
    return "\n".join(lines)


def follow(path: str, higher_is_better: bool, interval: float, once: bool = False) -> None:
    """Live view while experiments run. Uses the always-valid p-value, so
    watching continuously and stopping early does not inflate false
    positives; the fixed-horizon p is shown only for reference."""
    seen: dict[str, tuple] = {}
    last_size = -1
    while True:
        size = os.path.getsize(path) if os.path.exists(path) else -1
        if size != last_size:
            last_size = size
            if size > 0:
                for r in summarise(path, higher_is_better)["experiments"]:
                    m = r.get("metric", {})
                    key = (r["pairs"], r["state"], r["trips"])
                    if seen.get(r["id"]) == key:
                        continue
                    seen[r["id"]] = key
                    pav = m.get("p_always_valid")
                    hint = ""
                    if r["state"] == "incomplete" and pav is not None and pav < ALPHA:
                        hint = "  << decision reached: safe to stop early (twigctl abort)"
                    print(f"[{r['id']}] state={r['state']} pairs={r['pairs']} "
                          f"delta%={m.get('delta_pct', float('nan')):+.2f} "
                          f"p_av={fmt_p(pav)} "
                          f"trips={r['trips']} verdict={r['verdict']}{hint}", flush=True)
        if once:
            return
        time.sleep(interval)


def main(argv=None) -> int:
    global ALPHA, NONINF_MARGIN
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("events", help="events.jsonl written by twigd")
    ap.add_argument("--higher-is-better", action="store_true")
    ap.add_argument("--markdown", action="store_true")
    ap.add_argument("--alpha", type=float, default=ALPHA, help="significance level (default 0.05)")
    ap.add_argument("--margin", type=float, default=NONINF_MARGIN,
                    help="p99 non-inferiority margin as a fraction of control (default 0.10)")
    ap.add_argument("--follow", action="store_true", help="live: re-analyse as the log grows")
    ap.add_argument("--interval", type=float, default=1.0)
    a = ap.parse_args(argv)
    if not 0 < a.alpha < 1 or a.margin < 0:
        ap.error("need 0 < alpha < 1 and margin >= 0")
    ALPHA, NONINF_MARGIN = a.alpha, a.margin
    if a.follow:
        try:
            follow(a.events, a.higher_is_better, a.interval)
        except KeyboardInterrupt:
            return 0
    s = summarise(a.events, a.higher_is_better)
    print(markdown(s) if a.markdown else json.dumps(s, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
