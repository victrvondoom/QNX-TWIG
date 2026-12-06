"""Deterministic fixed-priority scheduling model (NOT a QNX kernel emulator).

Models: priorities 1..255, FIFO/RR, SMP with runmasks, synchronous message
passing with optional priority inheritance (QNX default; _NTO_CHF_FIXED_PRIORITY
turns it off), server threads that serve requests highest-priority first.
Not modelled: interrupts/ISTs, mutexes, adaptive partitions, sporadic servers,
cache/bus effects. Output is MODEL data: provenance "model", never target evidence.
Time is integer ticks (default 100 us). No randomness: same input, same output.
"""
from __future__ import annotations
import copy, itertools, statistics

TICK_US = 100
RR_QUANTUM = 40            # ticks (4 ms, the QNX default timeslice)
PROVENANCE = "model"


def validate(cfg: dict) -> list[str]:
    errs = []
    names = set()
    for t in cfg["threads"]:
        if t["name"] in names:
            errs.append(f"duplicate thread {t['name']}")
        names.add(t["name"])
        if not 1 <= t["prio"] <= 255:
            errs.append(f"{t['name']}: priority {t['prio']} outside 1..255")
        if t.get("policy", "FIFO") not in ("FIFO", "RR"):
            errs.append(f"{t['name']}: policy {t.get('policy')} not modelled (FIFO, RR only)")
        for st in t.get("steps", []):
            if st[0] == "call" and st[1] not in {x["name"] for x in cfg["threads"] if x.get("server")}:
                errs.append(f"{t['name']}: call to unknown server {st[1]}")
        if t.get("period_us") is None and not t.get("server"):
            errs.append(f"{t['name']}: periodic thread needs period_us")
    if not 1 <= cfg.get("cpus", 1) <= 64:
        errs.append("cpus outside 1..64")
    return errs


def simulate(cfg: dict, duration_ms: int = 200, keep_trace: bool = True) -> dict:
    errs = validate(cfg)
    if errs:
        raise ValueError("; ".join(errs))
    ncpu, inherit = cfg.get("cpus", 1), cfg.get("inherit", True)
    T = {t["name"]: dict(t, st="IDLE", pc=0, left=0, rel=None, q=[], busy=None, slice=0, eff=t["prio"]) for t in cfg["threads"]}
    order = [t["name"] for t in cfg["threads"]]
    end = duration_ms * 1000 // TICK_US
    trace, jobs, inv_ticks, cpu_busy = [], [], 0, [0] * ncpu
    last = {}
    inv_open = None
    episodes = []

    def eff(n):
        t = T[n]
        e = t["prio"]
        if inherit and t.get("server") and t["busy"]:
            e = max(e, T[t["busy"]["client"]]["eff"] if t["busy"]["client"] != n else e)
        return e

    for now in range(end):
        for n in order:                                           # releases
            t = T[n]
            if not t.get("server") and now >= t.get("offset_us", 0) // TICK_US and (now - t.get("offset_us", 0) // TICK_US) % (t["period_us"] // TICK_US) == 0:
                if t["st"] == "IDLE":
                    t.update(st="READY", pc=0, left=0, rel=now)
                else:
                    t["overrun"] = t.get("overrun", 0) + 1       # previous job still running: skip, count
        for n in order:                                           # advance zero-time steps
            t = T[n]
            while t["st"] == "READY" and not t.get("server"):
                steps = t["steps"]
                if t["pc"] >= len(steps):
                    jobs.append({"thread": n, "release": t["rel"], "finish": now, "response_us": (now - t["rel"]) * TICK_US,
                                 "deadline_us": t.get("deadline_us", t["period_us"])})
                    t["st"] = "IDLE"
                    break
                s = steps[t["pc"]]
                if s[0] == "cpu":
                    if t["left"] == 0:
                        t["left"] = max(1, s[1] // TICK_US)
                    break
                if s[0] == "call":
                    T[s[1]]["q"].append({"client": n, "hold": max(1, s[2] // TICK_US), "t": now})
                    t["st"] = "REPLY"
                    break
        for n in order:                                           # servers pick up work (highest client prio first)
            t = T[n]
            if t.get("server") and t["busy"] is None and t["q"]:
                t["q"].sort(key=lambda r: (-T[r["client"]]["prio"], r["t"]))
                r = t["q"].pop(0)
                t["busy"], t["left"], t["st"] = r, r["hold"], "READY"
        for n in order:
            T[n]["eff"] = T[n]["prio"]
        for n in order:
            T[n]["eff"] = eff(n)
        runnable = [n for n in order if T[n]["st"] == "READY" and T[n]["left"] > 0]
        runnable.sort(key=lambda n: (-T[n]["eff"], T[n]["slice"] // RR_QUANTUM if T[n].get("policy") == "RR" else 0, order.index(n)))
        free, running = list(range(ncpu)), {}
        for n in runnable:
            mask = T[n].get("runmask")
            for c in free:
                if mask is None or c in mask:
                    running[n] = c
                    free.remove(c)
                    break
        for n, c in running.items():
            t = T[n]
            t["left"] -= 1
            cpu_busy[c] += 1
            if t.get("policy") == "RR":
                t["slice"] += 1
            if t["left"] == 0:
                if t.get("server"):
                    cl = T[t["busy"]["client"]]
                    cl["st"], cl["pc"] = "READY", cl["pc"] + 1
                    t["busy"], t["st"] = None, "IDLE"
                elif t["steps"][t["pc"]][0] == "cpu":
                    t["pc"] += 1
        # priority inversion: a client in REPLY whose server is READY-not-running while lower-prio code runs
        inv = False
        for n in order:
            t = T[n]
            if t.get("server") and t["busy"] and n not in running:
                cp = T[t["busy"]["client"]]["prio"]
                if any(T[x]["eff"] < cp for x in running):
                    inv = True
        inv_ticks += inv
        if inv and inv_open is None:
            inv_open = now
        if not inv and inv_open is not None:
            episodes.append({"start_us": inv_open * TICK_US, "end_us": now * TICK_US})
            inv_open = None
        if keep_trace:
            cur = {n: c for n, c in running.items()}
            for n in order:
                s = ("RUNNING" if n in cur else "READY" if T[n]["st"] == "READY" and T[n]["left"] > 0 else T[n]["st"])
                if last.get(n) != (s, T[n]["eff"], cur.get(n)):
                    last[n] = (s, T[n]["eff"], cur.get(n))
                    trace.append({"t_us": now * TICK_US, "thread": n, "state": s, "prio": T[n]["eff"], "cpu": cur.get(n),
                                  "provenance": PROVENANCE})
    if inv_open is not None:
        episodes.append({"start_us": inv_open * TICK_US, "end_us": end * TICK_US})
    return {"provenance": PROVENANCE, "duration_ms": duration_ms, "jobs": jobs, "trace": trace,
            "kpi": _kpi(jobs, T, inv_ticks, episodes, cpu_busy, end)}


def _kpi(jobs, T, inv_ticks, episodes, cpu_busy, end):
    per = {}
    for n in T:
        js = [j for j in jobs if j["thread"] == n]
        if not js:
            per[n] = {"jobs": 0, "misses": 0, "overruns": T[n].get("overrun", 0)}
            continue
        r = sorted(j["response_us"] for j in js)
        per[n] = {"jobs": len(js), "misses": sum(j["response_us"] > j["deadline_us"] for j in js) + T[n].get("overrun", 0),
                  "overruns": T[n].get("overrun", 0), "max_us": r[-1], "p99_us": r[min(len(r) - 1, int(len(r) * .99))],
                  "mean_us": round(statistics.fmean(r), 1), "jitter_us": r[-1] - r[0]}
    return {"threads": per, "deadline_misses": sum(p["misses"] for p in per.values()), "inversion_us": inv_ticks * TICK_US,
            "inversion_episodes": episodes, "cpu_util": [round(b / end, 3) for b in cpu_busy]}


def audit(res: dict) -> dict:
    k = res["kpi"]
    findings = []
    for n, p in k["threads"].items():
        if p["misses"]:
            findings.append({"rule": "DEADLINE_MISS", "thread": n, "count": p["misses"], "severity": "error"})
    if k["inversion_us"]:
        findings.append({"rule": "PRIORITY_INVERSION", "us": k["inversion_us"], "episodes": len(k["inversion_episodes"]), "severity": "error"})
    return {"verdict": "FAIL" if findings else "PASS", "findings": findings, "provenance": PROVENANCE,
            "note": "model-only verdict; not a QNX target measurement"}


def _score(res):
    k = res["kpi"]
    mx = sum(p.get("max_us", 0) for p in k["threads"].values())
    return (k["deadline_misses"], k["inversion_us"], mx)


def autopilot(cfg: dict, tunable: list[str], keep_above: list[tuple[str, str]] = (), budget: int = 60,
              duration_ms: int = 200, cpu_options=None) -> dict:
    """Bounded deterministic search over priorities (+ inheritance, cpu count). Returns best candidate and its diff.

    keep_above: [(a, b)] constraints, a must keep a strictly higher priority than b (e.g. safety arbiter > advisory AI).
    Candidates are enumerated in a fixed order; at most `budget` are simulated.
    """
    base = simulate(cfg, duration_ms, keep_trace=False)
    prios = sorted({t["prio"] for t in cfg["threads"]}, reverse=True)
    cands = []
    for cpus in (cpu_options or [cfg.get("cpus", 1)]):
        for inh in (True, False) if cfg.get("inherit", True) is False else (True,):
            for perm in itertools.permutations(prios, len(tunable)):
                cands.append((cpus, inh, perm))
    tried, best, rejected = 0, (base, cfg, None), []
    for cpus, inh, perm in cands:
        if tried >= budget:
            break
        c = copy.deepcopy(cfg)
        c["cpus"], c["inherit"] = cpus, inh
        pm = dict(zip(tunable, perm))
        for t in c["threads"]:
            if t["name"] in pm:
                t["prio"] = pm[t["name"]]
        pr = {t["name"]: t["prio"] for t in c["threads"]}
        bad = [f"{a} must stay above {b}" for a, b in keep_above if pr[a] <= pr[b]]
        if bad or validate(c):
            rejected.append({"candidate": pm, "reason": bad or validate(c)})
            continue
        tried += 1
        r = simulate(c, duration_ms, keep_trace=False)
        if _score(r) < _score(best[0]):
            best = (r, c, pm)
    changes = []
    if best[2]:
        old = {t["name"]: t["prio"] for t in cfg["threads"]}
        changes = [{"thread": n, "from": old[n], "to": p} for n, p in best[2].items() if old[n] != p]
    return {"provenance": PROVENANCE, "evaluated": tried, "rejected": rejected[:20], "baseline": base["kpi"], "best": best[0]["kpi"],
            "changes": changes, "improved": _score(best[0]) < _score(base), "config": best[1],
            "status": "MODEL_ONLY_UNVERIFIED",
            "note": "Proposed by deterministic model search. Not target-verified: needs human approval, qcc build and a QNX run."}
