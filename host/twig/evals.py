"""Repeatable evaluations of the whole system, scored on outcomes and
trajectories (which tools ran), not on generated text.

  intent    classifier accuracy (English, Hindi, Tamil) and slot accuracy
  planner   spec correctness and admission against the twigctl protocol
  workflow  end-to-end runs on the simulated target: final state, verdicts,
            fleet state, journal events, tool-selection precision/recall

`ablate` runs a workflow suite with a procedure step removed and reports the
difference, which measures what a skill contributes. `capture` turns a failed
run into a regression case. Results are stored in the `evals` table, so
regressions show up as a drop between runs."""
from __future__ import annotations

import json
import os
import tempfile
import time

from . import agents
from .sim import FakeTwigctl, SimTwigd
from .target import Spec, Target
from .workflow import classify

HERE = os.path.join(os.path.dirname(__file__), "..", "evals")


def load(name: str) -> dict:
    with open(os.path.join(HERE, f"{name}.json"), encoding="utf-8") as f:
        return json.load(f)


def intent_suite(data: dict | None = None) -> dict:
    data = data or load("intent")
    rows = []
    for c in data["cases"]:
        kind, slots = classify(c["text"], data["known"])
        slot_ok = all(slots.get(k) == v for k, v in c["slots"].items())
        rows.append({"id": c["id"], "ok": kind == c["kind"] and slot_ok, "kind": kind, "want": c["kind"],
                     "slots": slots, "slot_ok": slot_ok})
    return _score("intent", rows)


def planner_suite(data: dict | None = None, llm=None) -> dict:
    data = data or load("planner")
    rows = []
    for c in data["cases"]:
        t = Target(FakeTwigctl())
        planner = agents.LLMPlanner(llm) if llm else agents.RulePlanner()
        res = agents.plan(c["request"], t, planner)
        e = c["expect"]
        if e.get("admitted") is False:
            ok = not res.accepted
        else:
            s = res.spec
            ok = bool(res.accepted and s and all(str(getattr(s, k)) == str(v) for k, v in e.items()))
        rows.append({"id": c["id"], "ok": ok, "accepted": res.accepted, "spec": res.spec.args() if res.spec else None,
                     "rounds": sum(1 for x in res.transcript if x.agent == "safety@qnx")})
    return _score("planner", rows)


def _system(tmp: str, case: dict):
    from .system import System
    n = case.get("fleet", 1)
    sims = {f"car-{i}": SimTwigd(seed=i + 1, inject=case.get("inject_app") if i == 0 else None,
                                 rollback_on=("filter", 1) if case.get("bad_device") == i else None) for i in range(n)}
    S = System(os.path.join(tmp, "e.db"), devices={k: Target(v) for k, v in sims.items()}, use_llm=False,
               memory_path=os.path.join(tmp, "m.json"), datasets_root=os.path.join(tmp, "ds"))
    return S, sims


def run_case(case: dict, without: str | None = None) -> dict:
    tmp = tempfile.mkdtemp(prefix="twig-eval-")
    S, sims = _system(tmp, case)
    user = S.identity.user(S.identity.add_user("eval", ["approver"]))
    if case.get("prove"):
        lab_t = Target(SimTwigd())
        lab_t.start(Spec("filter", "ema", "kalman", id="lab"))
        lab_t.status(), lab_t.status(), lab_t.status()
        p = os.path.join(tmp, "lab.jsonl")
        with open(p, "w") as f:
            f.write(lab_t.read_file("/tmp/twig-events.jsonl"))
        S.memory.remember(p, "lab")
        S.memory.save()
    if case.get("corrupt"):
        sims["car-0"].events.append({"t": 5, "ev": "torn", "app": "x", "id": 1})
        sims["car-0"].events.append({"t": 6, "ev": "mystery_v2", "x": 1})
        sims["car-0"].events.append({"t": 7, "ev": "drop", "app": "x", "lost": 9})
    if "status" in case["text"]:
        Target(sims["car-0"]).flags()
    slots = {"soak": case["soak"]} if "soak" in case else {}
    r = S.engine.create(case["text"], user, slots=slots)
    if without:
        _drop_step(S, r["id"], without)
    t0 = time.time()
    for _ in range(40):
        r = S.engine.drive(r["id"], timeout=10, sleep=lambda x: time.sleep(min(x, 0.02)))
        pend = [a for a in r["approvals"] if a["state"] == "pending"]
        if not pend:
            if r["state"] in ("succeeded", "failed", "cancelled"):
                break
            continue
        for a in pend:
            S.engine.approve(a["id"], user, bool(case.get("approve")), "eval")
    tools = [j["subject"] for j in S.journal.since(0, r["id"], 5000) if j["ev"] == "tool_call"]
    kinds = {j["ev"] for j in S.journal.since(0, r["id"], 5000)}
    e = case["expect"]
    checks = {"state": r["state"] == e["state"]}
    if "tools" in e:
        want, got = set(e["tools"]), set(tools)
        checks["tools"] = want <= got
    for t in e.get("not_tools", []):
        checks[f"no {t}"] = t not in tools
    if "verdict" in e:
        a = next((s["result"] for s in r["steps"] if s["id"] == "analyze" and s["result"]), None)
        checks["verdict"] = bool(a) and a["experiments"][0]["verdict"] == e["verdict"]
    if "memory" in e:
        k, v, st = e["memory"]
        checks["memory"] = S.memory.decision(k, v)["state"] == st
    if "fleet_value" in e:
        checks["fleet"] = all(s._flag("filter")["value"] == e["fleet_value"] for s in sims.values())
    for j in e.get("journal", []):
        checks[j] = j in kinds
    checks["journal_verifies"] = S.journal.verify()["ok"]
    ok = all(checks.values())
    want = set(e.get("tools", []))
    prec = len(want & set(tools)) / len(set(tools)) if tools and want else None
    rec = len(want & set(tools)) / len(want) if want else None
    return {"id": case["id"], "ok": ok, "checks": checks, "state": r["state"], "tools": tools,
            "tool_precision": prec, "tool_recall": rec, "seconds": round(time.time() - t0, 2), "run": r["id"],
            "steps_failed": [s["id"] for s in r["steps"] if s["state"] in ("failed", "dead")]}


def _drop_step(S, rid: str, step: str) -> None:
    rows = S.store.q("SELECT id, deps FROM steps WHERE run_id=?", (rid,))
    gone = S.store.one("SELECT deps FROM steps WHERE run_id=? AND id=?", (rid, step))
    if not gone:
        return
    for r in rows:
        deps = json.loads(r["deps"])
        if step in deps:
            deps = [d for d in deps if d != step] + json.loads(gone["deps"])
            S.store.x("UPDATE steps SET deps=? WHERE run_id=? AND id=?", (json.dumps(sorted(set(deps))), rid, r["id"]))
    S.store.x("DELETE FROM steps WHERE run_id=? AND id=?", (rid, step))
    for r in S.store.q("SELECT id, args FROM steps WHERE run_id=?", (rid,)):
        if f"${step}." in r["args"]:
            S.store.x("UPDATE steps SET args=? WHERE run_id=? AND id=?",
                      (r["args"].replace(f'"${step}.dataset"', '"$acquire.dataset"'), rid, r["id"]))


def workflow_suite(data: dict | None = None, without: str | None = None, only: list[str] | None = None) -> dict:
    data = data or load("workflow")
    rows = [run_case(c, without) for c in data["cases"] if not only or c["id"] in only]
    return _score("workflow" + (f"-without-{without}" if without else ""), rows)


def ablate(step: str, cases: list[str] | None = None) -> dict:
    base = workflow_suite(only=cases)
    cut = workflow_suite(without=step, only=cases)
    return {"step_removed": step, "with": base["score"], "without": cut["score"],
            "delta": round(cut["score"] - base["score"], 3),
            "changed": [{"id": a["id"], "with": a["ok"], "without": b["ok"],
                         "checks_lost": [k for k, v in a["checks"].items() if v and not b["checks"].get(k, False)]}
                        for a, b in zip(base["rows"], cut["rows"], strict=True) if a["ok"] != b["ok"]]}


def _score(suite: str, rows: list[dict]) -> dict:
    n = len(rows)
    return {"suite": suite, "n": n, "passed": sum(r["ok"] for r in rows),
            "score": round(sum(r["ok"] for r in rows) / n, 3) if n else None, "rows": rows}


def record(store, result: dict, variant: str = "default") -> None:
    t = time.time()
    for r in result["rows"]:
        store.x("INSERT INTO evals (suite, case_id, variant, ok, score, detail, t) VALUES (?,?,?,?,?,?,?)",
                (result["suite"], r["id"], variant, int(r["ok"]), 1.0 if r["ok"] else 0.0,
                 json.dumps(r, default=str)[:4000], t))


def regressions(store, suite: str) -> list[dict]:
    """Cases that passed in the previous recorded run of `suite` and fail now."""
    ts = [r["t"] for r in store.q("SELECT DISTINCT t FROM evals WHERE suite=? ORDER BY t DESC LIMIT 2", (suite,))]
    if len(ts) < 2:
        return []
    now = {r["case_id"]: r["ok"] for r in store.q("SELECT case_id, ok FROM evals WHERE suite=? AND t=?", (suite, ts[0]))}
    before = {r["case_id"]: r["ok"] for r in store.q("SELECT case_id, ok FROM evals WHERE suite=? AND t=?", (suite, ts[1]))}
    return [{"case": c, "was": before[c], "now": now.get(c)} for c in before if before[c] and not now.get(c)]


def capture(S, rid: str, path: str | None = None) -> dict:
    """Failure-to-test: freeze a failed run's intent, failing steps and errors as
    a regression case (expected: the run succeeds) for host/evals/regressions.json."""
    r = S.engine.run(rid)
    if r["state"] != "failed":
        raise ValueError(f"run {rid} is {r['state']}, not failed")
    case = {"id": f"regression-{rid}", "text": r["intent"], "approve": True,
            "observed": {"failed": [{"step": s["id"], "skill": s["skill"], "error": s["error"]}
                                    for s in r["steps"] if s["state"] in ("failed", "dead")],
                         "trace": r["trace_id"]},
            "expect": {"state": "succeeded"}}
    path = path or os.path.join(HERE, "regressions.json")
    data = {"suite": "regressions", "cases": []}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    data["cases"] = [c for c in data["cases"] if c["id"] != case["id"]] + [case]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    S.journal.append("regression_captured", actor="evaluator", run=rid, path=path)
    return case


