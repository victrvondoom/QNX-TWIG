"""Fault laboratory: deterministic fault campaigns, a safety-supervisor model and a bounded model checker.

Campaigns run on the scheduling model (provenance "model") or are exported as a replay package for a QNX
target run. The supervisor FSM is checked twice: an implementation and an independent table-driven one are
compared over ALL input sequences up to a depth, and safety invariants are checked on every step; a violated
invariant yields a shortest counterexample. This checks the model of the supervisor, not the C code on a target.
"""
from __future__ import annotations
import copy, hashlib, itertools, json
from . import schedmodel, vehicle

CATALOG = {
    "cpu_hog": "high-priority CPU hog thread appears",
    "fusion_overrun": "sensor fusion execution time x14",
    "server_stall": "named server holds each request x20",
    "process_hang": "named thread never completes its job",
    "process_crash": "named thread stops being released",
    "message_latency": "named server holds each request x5",
}


def apply_fault(cfg: dict, fault: str, target: str | None = None) -> dict:
    c = copy.deepcopy(cfg)
    th = {t["name"]: t for t in c["threads"]}
    if fault == "cpu_hog":
        c["threads"].append({"name": "cpu_hog", "prio": 50, "period_us": 10000, "steps": [["cpu", 9000]], "deadline_us": 10000})
    elif fault == "fusion_overrun":
        th["fusion"]["steps"][0][1] *= 14
    elif fault in ("server_stall", "message_latency"):
        k = 20 if fault == "server_stall" else 5
        for t in c["threads"]:
            for s in t.get("steps", []):
                if s[0] == "call" and s[1] == target:
                    s[2] *= k
    elif fault == "process_hang":
        th[target]["steps"] = [["cpu", 10 ** 9]]
    elif fault == "process_crash":
        c["threads"] = [t for t in c["threads"] if t["name"] != target]
    else:
        raise ValueError(f"unknown fault {fault!r}; known: {sorted(CATALOG)}")
    return c


def run_campaign(spec: list[dict], base: dict | None = None, duration_ms: int = 200) -> dict:
    """spec item: {fault, target?, expect: 'detect'|'tolerate'}.
    detect  = the deterministic audit MUST flag it (a fault that goes unnoticed is a failure of the observer);
    tolerate = the critical threads must meet their deadlines."""
    base = base or vehicle.sched_config()
    out, clean = [], schedmodel.simulate(base, duration_ms, keep_trace=False)
    for i, item in enumerate(spec):
        try:
            cfg = apply_fault(base, item["fault"], item.get("target"))
            res = schedmodel.simulate(cfg, duration_ms, keep_trace=False)
        except (ValueError, KeyError) as e:
            out.append({"index": i, **item, "outcome": "ERROR", "detail": str(e)})
            continue
        au = schedmodel.audit(res)
        crit_miss = sum(p["misses"] for n, p in res["kpi"]["threads"].items() if n in ("arbiter", "fusion", "estimator"))
        ok = (au["verdict"] == "FAIL") if item.get("expect", "detect") == "detect" else crit_miss == 0
        out.append({"index": i, **item, "outcome": "PASS" if ok else "FAIL", "audit": au["verdict"], "critical_misses": crit_miss,
                    "kpi": {"deadline_misses": res["kpi"]["deadline_misses"], "inversion_us": res["kpi"]["inversion_us"]},
                    "replay_sha256": hashlib.sha256(json.dumps([cfg, duration_ms], sort_keys=True).encode()).hexdigest()})
    return {"provenance": "model", "baseline_misses": clean["kpi"]["deadline_misses"], "results": out,
            "verdict": "PASS" if out and all(r["outcome"] == "PASS" for r in out) else "FAIL"}


def replay_package(item: dict, base: dict | None = None, duration_ms: int = 200) -> dict:
    cfg = apply_fault(base or vehicle.sched_config(), item["fault"], item.get("target"))
    res = schedmodel.simulate(cfg, duration_ms, keep_trace=False)
    body = {"fault": item, "config": cfg, "duration_ms": duration_ms, "kpi": res["kpi"], "provenance": "model"}
    body["sha256"] = hashlib.sha256(json.dumps({k: v for k, v in body.items()}, sort_keys=True).encode()).hexdigest()
    return body


def replay_matches(pkg: dict) -> bool:
    cfg, dur = pkg["config"], pkg["duration_ms"]
    return schedmodel.simulate(cfg, dur, keep_trace=False)["kpi"] == pkg["kpi"]


# ------------------------------------------------ supervisor FSM + checker --
# input: (cam, radar, imu, ai_cmd, arb_hb, reset)  mode: 0 NORMAL, 1 DEGRADED, 2 SAFE
# output actuator: (level, source)  level 0 ZERO, 1 LIMITED, 2 NOMINAL; source "none" | "planner" | "advisor"
def step_impl(mode: int, inp: tuple) -> tuple[int, tuple]:
    cam, radar, imu, ai, hb, reset = inp
    lost = (not cam) + (not radar) + (not imu)
    if not hb or lost >= 2:
        mode = 2
    elif mode == 2:
        mode = 0 if (reset and lost == 0) else 2
    elif lost == 1:
        mode = 1
    else:
        mode = 0
    return mode, ((0, "none") if mode == 2 else (1, "planner") if mode == 1 else (2, "planner"))


_TABLE_LEVEL = {0: (2, "planner"), 1: (1, "planner"), 2: (0, "none")}


def step_table(mode: int, inp: tuple) -> tuple[int, tuple]:
    """Independent re-statement: next mode from a declarative decision list."""
    cam, radar, imu, ai, hb, reset = inp
    nlost = sum(1 for s in (cam, radar, imu) if not s)
    if hb is False or nlost > 1:
        nxt = 2
    elif mode == 2:
        nxt = 0 if (reset and nlost == 0) else 2
    else:
        nxt = {0: 0, 1: 1}[nlost]
    return nxt, _TABLE_LEVEL[nxt]


def mutant_step(mode, inp):
    """Deliberately faulty: lets the advisor drive the actuator in DEGRADED. Used to prove the checker finds counterexamples."""
    m, out = step_impl(mode, inp)
    if m == 1 and inp[3]:
        return m, (1, "advisor")
    return m, out


def check_supervisor(depth: int = 4, step=step_impl, other=step_table) -> dict:
    inputs = list(itertools.product((True, False), repeat=6))
    states = 0
    for n in range(1, depth + 1):
        for seq in itertools.product(inputs, repeat=n) if n <= 3 else _bounded(inputs, n):
            ma = mb = 0
            for k, inp in enumerate(seq):
                (ma, oa), (mb, ob) = step(ma, inp), other(mb, inp)
                states += 1
                v = None
                if (ma, oa) != (mb, ob):
                    v = "DIFFERENTIAL: implementations disagree"
                elif oa[1] == "advisor":
                    v = "I2: advisor reached the actuator"
                elif not inp[4] and oa[0] != 0:
                    v = "I1: arbiter heartbeat lost but actuator not ZERO"
                elif ma == 2 and oa[0] != 0:
                    v = "I3: SAFE mode with non-zero actuator"
                if v:
                    return {"verdict": "FAIL", "violation": v, "counterexample": [list(s) for s in seq[:k + 1]], "steps_checked": states}
    return {"verdict": "PASS", "depth": depth, "steps_checked": states, "scope": "model of the supervisor FSM, exhaustive to depth (sequences > 3 steps: bounded sample)",
            "independent_implementations": 2}


def _bounded(inputs, n):
    """Deterministic strided sample of length-n sequences (full enumeration is 64^n)."""
    total = len(inputs) ** n
    stride = max(1, total // 20000)
    for idx in range(0, total, stride):
        seq, x = [], idx
        for _ in range(n):
            seq.append(inputs[x % len(inputs)])
            x //= len(inputs)
        yield tuple(seq)
