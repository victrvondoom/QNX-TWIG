"""Data acquisition fabric for target event logs.

A fetch that succeeds is not yet data. Each log is checked before anything
learns from it: hash chain, per-event schema, schema drift (unknown event types
or fields, which is how a twigd upgrade shows up), completeness (missing
blocks, drops, torn windows), duplicates, and staleness (byte-identical to
the last fetch from that device). The result is a quality score and a list of
issues. Datasets below the gate go to a human for review.

Lineage: every dataset is an entity in the knowledge graph
(derived_from device, retrieved_by run, ledger_head), and every fact derived
from it cites `dataset:<id>` as its source."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time

from . import ledger
from .kg import KG
from .store import HOME, Store, dumps

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import twig_analyze as ta  # noqa: E402

# Known event schema (required fields). Fields beyond these are allowed;
# event types beyond these are "drift".
EVENTS = {
    "ledger": ["alg"], "twigd_start": ["pid"], "twigd_stop": [], "truncated": [],
    "client": ["state", "app", "pid"], "register_rejected": ["pid"],
    "exp_start": ["id", "key", "control", "treatment"], "block_start": ["id", "block", "arm"],
    "block": ["id", "block", "arm", "cycles", "metric_mean", "partial"], "exp_end": ["id", "state", "trips"],
    "rollback": ["app", "key", "from", "to"], "rollback_applied": ["app", "latency_us"],
    "baseline_breach": ["app", "misses"], "tail": ["app", "p_exceed_window", "pwcet_1e9_ns"],
    "window": ["app", "id"], "window_invalid": ["app"], "drop": ["app", "lost"], "torn": ["app"],
    "set": ["key", "value"], "admission": ["id", "ok"], "clear": ["key"], "config": ["key", "value"],
    "pulse_rejected": [],
}
WEIGHTS = {"ledger_broken": .6, "unparseable": .3, "schema": .2, "drift": .1, "incomplete": .15, "drop": .1,
           "torn": .05, "duplicate": .2, "stale": .1, "empty": 1.0}


class Datasets:
    def __init__(self, store: Store, kg: KG, root: str | None = None):
        self.s, self.kg = store, kg
        self.root = root or os.path.join(HOME, "datasets")
        os.makedirs(self.root, exist_ok=True)

    def path(self, did: str) -> str:
        r = self.s.one("SELECT stored FROM datasets WHERE id=?", (did,))
        if not r:
            raise KeyError(f"unknown dataset {did}")
        return r["stored"]

    @staticmethod
    def assess(text: str) -> tuple[float, list[dict], dict]:
        lines = [ln for ln in text.splitlines() if ln.strip()]
        issues: list[dict] = []
        if not lines:
            return 0.0, [{"kind": "empty", "detail": "no events"}], {}
        evs, seen = [], set()
        for i, ln in enumerate(lines, 1):
            if ln in seen:
                issues.append({"kind": "duplicate", "line": i})
            seen.add(ln)
            try:
                evs.append((i, json.loads(ln)))
            except ValueError:
                issues.append({"kind": "unparseable", "line": i})
        head = None
        if any(isinstance(e.get("h"), str) for _, e in evs):
            v = ledger.verify(lines)
            head = v.get("head")
            if not v["ok"]:
                issues.append({"kind": "ledger_broken", "line": v.get("line"), "detail": v["error"]})
        drift: dict[str, int] = {}
        exps: dict[str, dict] = {}
        for i, e in evs:
            k = e.get("ev")
            if k not in EVENTS:
                drift[str(k)] = drift.get(str(k), 0) + 1
                continue
            miss = [f for f in EVENTS[k] if f not in e]
            if miss:
                issues.append({"kind": "schema", "line": i, "detail": f"{k} lacks {miss}"})
            if k == "exp_start":
                exps[e["id"]] = {"blocks": e.get("blocks"), "seen": set(), "end": None}
            elif k == "block" and e.get("id") in exps:
                exps[e["id"]]["seen"].add(e.get("block"))
            elif k == "exp_end" and e.get("id") in exps:
                exps[e["id"]]["end"] = e
            elif k == "drop":
                issues.append({"kind": "drop", "line": i, "detail": f"{e.get('lost')} windows lost"})
            elif k == "torn":
                issues.append({"kind": "torn", "line": i})
        for d, n in drift.items():
            issues.append({"kind": "drift", "detail": f"unknown event type {d!r} x{n}"})
        for xid, x in exps.items():
            if x["end"] and x["end"].get("state") == "done" and x["blocks"]:
                missing = sorted(set(range(int(x["blocks"]))) - x["seen"])
                if missing:
                    issues.append({"kind": "incomplete", "detail": f"{xid}: blocks {missing[:10]} missing"})
        penalty = 0.0
        for kind in {i["kind"] for i in issues}:
            n = sum(1 for i in issues if i["kind"] == kind)
            penalty += WEIGHTS[kind] * min(1.0, 0.5 + 0.1 * n)
        return max(0.0, round(1.0 - penalty, 3)), issues, {"events": len(evs), "head": head}

    def ingest(self, device: str, src_path: str, text: str, run: str | None = None) -> dict:
        sha = hashlib.sha256(text.encode()).hexdigest()
        q, issues, info = self.assess(text)
        prev = self.s.one("SELECT id, sha256, retrieved FROM datasets WHERE device=? ORDER BY retrieved DESC LIMIT 1",
                          (device,))
        if prev and prev["sha256"] == sha:
            issues.append({"kind": "stale", "detail": f"identical to {prev['id']} fetched "
                           f"{time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(prev['retrieved']))}Z"})
            q = max(0.0, round(q - WEIGHTS["stale"] * 0.5, 3))
        did = f"{device}-{sha[:12]}-{int(time.time() * 1000) % 100000:05d}"
        stored = os.path.join(self.root, f"{did}.jsonl")
        with open(stored, "w", encoding="utf-8") as f:
            f.write(text if text.endswith("\n") or not text else text + "\n")
        t = time.time()
        self.s.x("INSERT INTO datasets VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (did, device, src_path, sha, t, info.get("events", 0), q, dumps(issues), info.get("head"), stored))
        de = self.kg.entity("dataset", did)
        dv = self.kg.entity("device", device)
        src = f"dataset:{did}"
        self.kg.assert_(de, "derived_from", dv, source=src, memory="episodic", valid_at=t)
        self.kg.assert_(de, "quality", value=q, source=src, memory="semantic", valid_at=t)
        if info.get("head"):
            self.kg.assert_(de, "head", value=info["head"], source=src, valid_at=t)
        if run:
            self.kg.assert_(de, "retrieved_by", self.kg.entity("run", run), source=src, memory="episodic", valid_at=t)
        return {"dataset": did, "quality": q, "events": info.get("events", 0), "sha256": sha,
                "issues": issues[:50], "issue_counts": {k: sum(1 for i in issues if i["kind"] == k)
                                                        for k in sorted({i["kind"] for i in issues})}}

    def gate(self, did: str, min_quality: float = 0.8) -> dict:
        r = self.s.one("SELECT quality, issues FROM datasets WHERE id=?", (did,))
        if not r:
            raise KeyError(did)
        issues = json.loads(r["issues"])
        if any(i["kind"] == "ledger_broken" for i in issues):
            raise ValueError(f"dataset {did} fails hash-chain verification; refusing to use it")
        out = {"dataset": did, "quality": r["quality"], "issues": issues[:20]}
        drift = [i["detail"] for i in issues if i["kind"] == "drift"]
        if r["quality"] < min_quality:
            out["_review"] = f"data quality {r['quality']:.2f} below {min_quality}: a person must review the issues"
        elif drift:
            out["_review"] = ("the event schema changed (" + "; ".join(drift[:3]) + "): a person must confirm the "
                              "log is still read correctly")
        return out

    def to_graph(self, did: str, device: str, scope: str = "org") -> dict:
        path = self.path(did)
        t = self.s.one("SELECT retrieved FROM datasets WHERE id=?", (did,))["retrieved"]
        src, kg = f"dataset:{did}", self.kg
        dev = kg.entity("device", device)
        n = 0
        summ = ta.summarise(path)
        for r in summ["experiments"]:
            x = kg.entity("experiment", f"{device}/{r['id']}")
            fl = kg.entity("flag", r["key"])
            cv = kg.entity("variant", f"{r['key']}={r['control_name']}")
            tv = kg.entity("variant", f"{r['key']}={r['treatment_name']}")
            for a in ((x, "ran_on", dev), (x, "control", cv), (x, "treatment", tv), (cv, "of", fl), (tv, "of", fl),
                      (x, "derived_from", kg.entity("dataset", did))):
                kg.assert_(*a, source=src, memory="episodic", valid_at=t, scope=scope)
                n += 1
            kg.assert_(x, "verdict", value=r["verdict"], source=src, valid_at=t, scope=scope)
            if r.get("metric"):
                kg.assert_(x, "delta", value=round(r["metric"]["delta"], 6), source=src, valid_at=t, scope=scope)
            n += 1
        with open(path, encoding="utf-8") as f:
            evs = [json.loads(ln) for ln in f if ln.strip()]
        names = {}
        for e in evs:
            if e.get("ev") == "exp_start":
                names[(e["key"], e.get("control"))] = e.get("control_name", e.get("control"))
                names[(e["key"], e.get("treatment"))] = e.get("treatment_name", e.get("treatment"))
        for e in evs:
            k = e.get("ev")
            if k == "set":
                kg.assert_(dev, f"value:{e['key']}", value=names.get((e["key"], e["value"]), e["value"]), source=src,
                           memory="temporal", valid_at=t, scope=scope)
                n += 1
            elif k == "rollback":
                v = kg.entity("variant", f"{e['key']}={names.get((e['key'], e['from']), e['from'])}")
                kg.assert_(dev, "rolled_back", v, source=src, memory="episodic", valid_at=t, scope=scope)
                n += 1
            elif k == "tail":
                a = kg.entity("app", e["app"])
                kg.assert_(dev, "runs", a, source=src, memory="semantic", valid_at=t, scope=scope)
                kg.assert_(a, "pwcet_1e9_ns", value=e.get("pwcet_1e9_ns"), source=src, memory="temporal", valid_at=t,
                           scope=scope, confidence=0.9 if e.get("independent") else 0.5)
                n += 2
            elif k == "client" and e.get("state") == "up":
                a = kg.entity("app", e["app"])
                kg.assert_(dev, "runs", a, source=src, memory="semantic", valid_at=t, scope=scope)
                kg.assert_(a, "budget_ns", value=e.get("budget_ns"), source=src, valid_at=t, scope=scope)
                n += 2
        return {"facts": n, "experiments": len(summ["experiments"])}
