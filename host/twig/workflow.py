"""INTENT → CONTEXT → PLAN → AUTHORIZE → EXECUTE → VERIFY → PRESENT → LEARN.

`classify()` turns text or voice (English, Hindi, Tamil keywords) into an
intent and slots. A versioned procedure (procedural memory) expands it into a
dependency graph of steps, each owned by one specialist agent and executed
through the gateway with that agent's own short-lived grant.

The engine is durable: every transition is persisted, so a crash at any
point resumes. Write steps reconcile before re-running (idempotency).
Independent steps run in parallel. Polling steps do not hold threads.
Failures retry with backoff and then go to the dead-letter queue; they trigger
compensation steps and skip dependants. Consequential steps wait for a human
approval. A run can be cancelled at any time, which revokes its grants."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from .store import dumps

TERMINAL = {"done", "failed", "dead", "skipped", "cancelled", "standby"}

# ---------------------------------------------------------------- intents ---
LEX = {
    "rollout": ["roll out", "rollout", "deploy", "ship it", "ship to", "fleet", "लागू", "तैनात", "வெளியிடு", "பரப்பு"],
    "investigate": ["incident", "why", "what happened", "rollback", "rolled back", "crash", "failure", "investigate",
                    "root cause", "diagnose", "क्यों", "घटना", "समस्या", "ஏன்", "சம்பவம்", "பிரச்சனை"],
    "experiment": ["better", "compare", "experiment", "a/b", " vs ", "versus", "test whether", "try ", "बेहतर",
                   "तुलना", "प्रयोग", "சிறந்த", "ஒப்பிடு", "சோதனை"],
    "status": ["status", "health", "monitor", "live", "running", "स्थिति", "हालत", "நிலை", "நிலைமை"],
    "debt": ["stale", "debt", "clean up", "cleanup", "dead code", "remove flag", "unused", "पुराने", "பழைய"],
}
ORDER = ["rollout", "investigate", "experiment", "debt", "status"]


def classify(text: str, known: dict | None = None) -> tuple[str, dict]:
    """Deterministic, evaluable intent classifier. `known` = {"flags": {key: [variants]}, "devices": [...]}."""
    t = " " + text.lower() + " "
    kind = next((k for k in ORDER if any(w in t for w in LEX[k])), "question")
    known = known or {}
    slots: dict = {}
    words = re.findall(r"[a-z0-9_]+", t)
    for key, variants in (known.get("flags") or {}).items():
        if key in words:
            slots["key"] = key
        hits = [v for v in variants if v.lower() in words]
        if hits and "key" not in slots:
            slots["key"] = key
        if hits:
            slots.setdefault("variants", hits)
    m = re.search(r"\b([a-z][a-z0-9_]{0,23})\s*(?:=|to)\s*([a-z0-9_]+)\b", t)
    if m and m.group(1) in (known.get("flags") or {m.group(1): []}):
        slots["key"], slots["value"] = m.group(1), m.group(2)
    elif slots.get("variants"):
        slots["value"] = slots["variants"][-1]
    devs = [d for d in known.get("devices", []) if d.lower() in t]
    if devs:
        slots["devices"] = devs
    return kind, slots


# ------------------------------------------------------------- procedures ---
def S(id, agent, skill, args=None, deps=(), **meta):
    a = dict(args or {})
    for k, v in meta.items():
        a["_" + k] = v
    return {"id": id, "agent": agent, "skill": skill, "args": a, "deps": list(deps)}


def procedure(kind: str, text: str, slots: dict, devices: list[str], lang: str | None) -> list[dict]:
    dev = (slots.get("devices") or devices or ["default"])[0]
    P = "present", "presenter", "ui.compose"
    L = "learn", "optimizer", "procedure.learn"
    if kind == "experiment":
        return [
            S("context", "research", "kg.context", {"text": text}),
            S("catalog", "research", "target.flags", {"device": dev}),
            S("plan", "planner", "plan.spec", {"request": text, "device": dev}, ["catalog", "context"]),
            S("start", "executor", "target.start", {"device": dev, "spec": "$plan.spec"}, ["plan"], approval=True),
            S("watch", "monitor", "exp.wait", {"device": dev, "id": "$plan.spec.id"}, ["start"], poll=2.0,
              deadline=7200),
            S("acquire", "data", "data.acquire", {"device": dev}, ["watch"]),
            S("quality", "verifier", "data.verify", {"dataset": "$acquire.dataset"}, ["acquire"]),
            S("analyze", "verifier", "exp.analyze", {"dataset": "$acquire.dataset"}, ["quality"]),
            S("incidents", "monitor", "incident.diagnose", {"dataset": "$acquire.dataset"}, ["quality"]),
            S("graph", "data", "kg.ingest", {"dataset": "$acquire.dataset", "device": dev}, ["quality"]),
            S("remember", "data", "memory.remember", {"dataset": "$acquire.dataset", "device": dev}, ["analyze"]),
            S(*P, {"run_id": "$run"}, ["analyze", "incidents", "graph", "remember"], always=True),
            S(*L, {"run_id": "$run"}, ["present"], always=True),
        ]
    if kind == "reproduce":
        cap = slots["capsule"]
        return [
            S("capsule", "research", "exchange.inspect", {"capsule": cap}),
            S("catalog", "research", "target.flags", {"device": dev}),
            S("plan", "planner", "exchange.plan", {"capsule": cap, "device": dev}, ["capsule", "catalog"]),
            S("start", "executor", "target.start", {"device": dev, "spec": "$plan.spec"}, ["plan"], approval=True),
            S("watch", "monitor", "exp.wait", {"device": dev, "id": "$plan.spec.id"}, ["start"], poll=2.0,
              deadline=7200),
            S("acquire", "data", "data.acquire", {"device": dev}, ["watch"]),
            S("quality", "verifier", "data.verify", {"dataset": "$acquire.dataset"}, ["acquire"]),
            S("analyze", "verifier", "exp.analyze", {"dataset": "$acquire.dataset"}, ["quality"]),
            S("attest", "verifier", "exchange.attest", {"capsule": cap, "dataset": "$acquire.dataset",
                                                        "exp": "$plan.spec.id", "device": dev}, ["analyze"]),
            S(*P, {"run_id": "$run"}, ["attest"], always=True),
            S(*L, {"run_id": "$run"}, ["present"], always=True),
        ]
    if kind == "investigate":
        return [
            S("acquire", "data", "data.acquire", {"device": dev}),
            S("quality", "verifier", "data.verify", {"dataset": "$acquire.dataset", "min_quality": 0.5}, ["acquire"]),
            S("incidents", "monitor", "incident.diagnose", {"dataset": "$acquire.dataset"}, ["quality"]),
            S("graph", "data", "kg.ingest", {"dataset": "$acquire.dataset", "device": dev}, ["quality"]),
            S("context", "research", "kg.context", {"text": text + " " + dev}, ["graph"]),
            S(*P, {"run_id": "$run"}, ["incidents", "context"], always=True),
            S(*L, {"run_id": "$run"}, ["present"], always=True),
        ]
    if kind == "rollout":
        key, value = slots.get("key"), slots.get("value")
        if not key or value is None:
            raise ValueError("rollout needs a flag and a value, e.g. 'roll out filter=kalman'")
        fleet = sorted(slots.get("devices") or devices,
                       key=lambda d: hashlib.sha256(f"{key}={value}|{d}".encode()).hexdigest())
        stages, done, steps = [], 0, [
            S("evidence", "research", "memory.decision", {"key": key, "treatment": value, "device": fleet[0]}),
            S("current", "research", "target.flag", {"device": fleet[0], "key": key}),
            S("gate", "security", "policy.explain", {"role": "executor"}, ["evidence"], require="$evidence.state=PROVEN"),
        ]
        for pct in (1, 25, 100):
            n = max(1, -(-len(fleet) * pct // 100))
            if n > done:
                stages.append((pct, fleet[done:n]))
                done = n
        prev = ["gate", "current"]
        touched: list[str] = []
        for pct, batch in stages:
            touched = touched + batch
            sid = f"stage{pct}"
            steps.append(S(sid, "executor", "rollout.stage", {"devices": batch, "key": key, "value": value}, prev,
                           approval=True, on_fail=["revert"]))
            steps.append(S(f"check{pct}", "verifier", "rollout.check", {"devices": list(touched), "key": key,
                                                                         "value": value}, [sid], delay=float(slots.get("soak", 30.0)), poll=2.0,
                           deadline=3600, on_fail=["revert"]))
            prev = [f"check{pct}"]
        steps.append(S("revert", "executor", "rollout.revert", {"devices": fleet, "key": key, "value": "$current.value"},
                       ["current"], standby=True))
        steps.append(S(*P, {"run_id": "$run"}, prev, always=True))
        steps.append(S(*L, {"run_id": "$run"}, ["present"], always=True))
        return steps
    if kind == "status":
        return [S("flags", "research", "target.flags", {"device": dev}),
                S("clients", "research", "target.clients", {"device": dev}),
                S("status", "research", "target.status", {"device": dev}),
                S(*P, {"run_id": "$run"}, ["flags", "clients", "status"], always=True)]
    if kind == "debt":
        return [S("debt", "optimizer", "debt.audit", {"device": dev}),
                S(*P, {"run_id": "$run"}, ["debt"], always=True)]
    return [S("context", "research", "kg.context", {"text": text}),
            S("answer", "research", "kb.ask", {"question": text, **({"lang": lang} if lang else {})}),
            S(*P, {"run_id": "$run"}, ["answer", "context"], always=True)]


# ----------------------------------------------------------------- engine ---
@dataclass
class Ctx:
    sys: object
    run_id: str
    trace_id: str
    scope: str
    scopes: list
    cancel: object = None          # threading.Event set by the gateway on timeout


def _get(obj, path):
    for p in path:
        if isinstance(obj, dict):
            obj = obj.get(p)
        elif isinstance(obj, list) and p.isdigit():
            obj = obj[int(p)]
        else:
            return None
    return obj


class Engine:
    def __init__(self, sys):
        self.sys = sys
        self.s, self.j, self.tel = sys.store, sys.journal, sys.telemetry
        self.pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="twig-step")
        self.ticks = ThreadPoolExecutor(max_workers=8, thread_name_prefix="twig-tick")
        self.grants: dict[tuple, str] = {}
        # Per-run locks: a slow step (an LLM call, a long ssh) in one run never
        # blocks any other run. _locks_mu only guards the dict itself.
        self._locks: dict[str, threading.RLock] = {}
        self._locks_mu = threading.Lock()
        self._inflight: set[str] = set()
        self._worker = None
        self._stop = threading.Event()
        self.lease_ttl = 3600.0

    def _run_lock(self, rid: str) -> threading.RLock:
        with self._locks_mu:
            return self._locks.setdefault(rid, threading.RLock())

    # ---------------------------------------------------- device leases ---
    @staticmethod
    def _devices(skill_name: str, args: dict) -> list[str]:
        if isinstance(args.get("devices"), list):
            return sorted(set(args["devices"]))
        return [args.get("device") or "default"]

    def _lease(self, rid: str, devices: list[str]) -> str | None:
        """Take (or renew) the lease on every device for this run, all or
        nothing. Returns the run holding a conflicting lease, or None."""
        now = time.time()
        with self.s.tx() as db:
            for d in devices:
                r = db.execute("SELECT run_id, expires FROM leases WHERE device=?", (d,)).fetchone()
                if r and r[0] != rid and r[1] > now:
                    holder = db.execute("SELECT state FROM runs WHERE id=?", (r[0],)).fetchone()
                    if holder and holder[0] in ("running", "waiting_approval"):
                        return r[0]
            for d in devices:
                db.execute("INSERT OR REPLACE INTO leases VALUES (?,?,?,?)", (d, rid, now, now + self.lease_ttl))
        return None

    def _release(self, rid: str) -> None:
        self.s.x("DELETE FROM leases WHERE run_id=?", (rid,))

    # ---------------------------------------------------------- create ---
    def create(self, text: str, user: dict, lang: str | None = None, channel: str = "text",
               kind: str | None = None, slots: dict | None = None, scope: str = "org") -> dict:
        known = self.sys.known()
        k, sl = classify(text, known)
        kind, slots = kind or k, {**sl, **(slots or {})}
        if not self.sys.caps.enabled(f"run.{kind}", user):
            self.j.append("capability_denied", actor=user["id"], subject=f"run.{kind}")
            raise PermissionError(f"capability run.{kind} is not enabled for {user['name']}")
        if scope not in user["scopes"]:
            raise PermissionError(f"{user['name']} cannot write to scope {scope}")
        steps = procedure(kind, text, slots, known.get("devices") or ["default"], lang)
        rid = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
        trace = self.tel.new_trace()
        span = self.tel.start(f"invoke_workflow {kind}", trace, None,
                              {"gen_ai.operation.name": "invoke_workflow", "twig.run_id": rid, "twig.intent": kind,
                               "twig.channel": channel, "twig.lang": lang})
        version = self.sys.procedure_version(kind)
        t = time.time()
        with self.s.tx() as db:
            db.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                       (rid, text, kind, user["id"], "running", dumps({**slots, "_span": span, "_procedure": version}),
                        lang, channel, scope, trace, t, t))
            for st in steps:
                state = "standby" if st["args"].get("_standby") else "pending"
                db.execute("INSERT INTO steps (run_id,id,agent,skill,args,deps,state,max_attempts,needs_approval) "
                           "VALUES (?,?,?,?,?,?,?,?,?)",
                           (rid, st["id"], st["agent"], st["skill"], dumps(st["args"]), dumps(st["deps"]), state,
                            int(st["args"].get("_max_attempts", 3)), int(bool(st["args"].get("_approval")))))
        self.j.append("intent", actor=user["id"], run=rid, trace=trace, subject=kind, text=text, slots=slots,
                      channel=channel, lang=lang, procedure=version, steps=[s["id"] for s in steps])
        return self.run(rid)

    # ------------------------------------------------------------ views ---
    def run(self, rid: str) -> dict:
        r = self.s.one("SELECT * FROM runs WHERE id=?", (rid,))
        if not r:
            raise KeyError(rid)
        r["slots"] = json.loads(r["slots"])
        r["outcome"] = json.loads(r["outcome"]) if r["outcome"] else None
        r["steps"] = [{**x, "args": json.loads(x["args"]), "deps": json.loads(x["deps"]),
                       "result": json.loads(x["result"]) if x["result"] else None}
                      for x in self.s.q("SELECT * FROM steps WHERE run_id=? ORDER BY rowid", (rid,))]
        r["approvals"] = self.s.q("SELECT * FROM approvals WHERE run_id=? ORDER BY created", (rid,))
        r["comments"] = self.s.q("SELECT * FROM comments WHERE run_id=? ORDER BY t", (rid,))
        return r

    # ------------------------------------------------------------- tick ---
    def _grant(self, rid: str, agent: str) -> str:
        k = (rid, agent)
        with self._locks_mu:
            if k not in self.grants:
                self.grants[k] = self.sys.identity.grant(agent, rid)
            return self.grants[k]

    def _resolve(self, v, results: dict, rid: str):
        if isinstance(v, str) and v == "$run":
            return rid
        if isinstance(v, str) and v.startswith("$"):
            sid, *path = v[1:].split(".")
            if sid not in results:
                raise KeyError(f"unresolved reference {v}")
            return _get(results[sid], path)
        if isinstance(v, dict):
            return {k: self._resolve(x, results, rid) for k, x in v.items()}
        if isinstance(v, list):
            return [self._resolve(x, results, rid) for x in v]
        return v

    def _set(self, rid, sid, **kv):
        cols = ", ".join(f"{k}=?" for k in kv)
        self.s.x(f"UPDATE steps SET {cols} WHERE run_id=? AND id=?", (*kv.values(), rid, sid))

    def tick(self, rid: str) -> bool:
        """Advance one run as far as possible right now. Returns True on progress.
        Holds only this run's lock, so runs advance independently."""
        with self._run_lock(rid):
            run = self.run(rid)
            if run["state"] in ("succeeded", "failed", "cancelled"):
                return False
            steps = {s["id"]: s for s in run["steps"]}
            results = {k: s["result"] for k, s in steps.items() if s["state"] == "done"}
            progress, launch, now = False, [], time.time()
            for s in steps.values():
                if s["state"] not in ("pending", "waiting_approval"):
                    continue
                meta = s["args"]
                dstates = [steps[d]["state"] for d in s["deps"]]
                if any(x in ("failed", "dead", "skipped", "cancelled") for x in dstates) and not meta.get("_always"):
                    self._set(rid, s["id"], state="skipped", ended=now)
                    self.j.append("step_skipped", actor="engine", run=rid, subject=s["id"])
                    progress = True
                    continue
                if not all(x in TERMINAL for x in dstates):
                    continue
                if meta.get("_delay") and s["attempts"] == 0 and not s["not_before"]:
                    self._set(rid, s["id"], not_before=now + float(meta["_delay"]))
                    progress = True
                    continue
                if s["not_before"] and s["not_before"] > now:
                    continue
                if s["needs_approval"]:
                    ap = self.s.one("SELECT * FROM approvals WHERE run_id=? AND step_id=? ORDER BY created DESC LIMIT 1",
                                    (rid, s["id"]))
                    if not ap:
                        self._request_approval(run, s, results)
                        progress = True
                        continue
                    if ap["state"] == "pending":
                        continue
                    if ap["state"] == "rejected":
                        self._fail(run, steps, s, f"rejected by {ap['decided_by']}: {ap['reason'] or ''}", dead=False)
                        progress = True
                        continue
                launch.append(s)
            for s in launch:
                self._set(rid, s["id"], state="running", started=s["started"] or now)
            futures = [self.pool.submit(self._exec, run, s, results) for s in launch]
            for f in futures:
                f.result()
            progress = progress or bool(launch)
            self._settle(rid)
            return progress

    def _request_approval(self, run, s, results):
        try:
            args = self._resolve({k: v for k, v in s["args"].items() if not k.startswith("_")}, results, run["id"])
        except KeyError as e:
            args = {"unresolved": str(e)}
        aid = secrets.token_hex(6)
        summary = dumps({"skill": s["skill"], "agent": s["agent"], "args": args,
                         "purpose": self.sys.registry.get(s["skill"]).purpose})
        self.s.x("INSERT INTO approvals VALUES (?,?,?,?,?,?,NULL,NULL,?,NULL)",
                 (aid, run["id"], s["id"], "approve", summary, "pending", time.time()))
        self._set(run["id"], s["id"], state="waiting_approval")
        self.j.append("approval_requested", actor=f"agent:{s['agent']}", run=run["id"], trace=run["trace_id"],
                      subject=s["id"], approval=aid, skill=s["skill"])

    def _exec(self, run, s, results):
        rid, meta = run["id"], s["args"]
        ctx = Ctx(self.sys, rid, run["trace_id"], run["scope"], self.sys.scopes_of(run["created_by"]))
        span = self.tel.start(f"invoke_agent {s['agent']}", run["trace_id"], run["slots"].get("_span"),
                              {"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": s["agent"],
                               "twig.step": s["id"], "twig.attempt": s["attempts"] + 1})
        try:
            args = self._resolve({k: v for k, v in meta.items() if not k.startswith("_")}, results, rid)
        except KeyError as e:
            self.tel.end(span, "ERROR", {"error.type": str(e)})
            return self._fail(run, None, s, str(e), dead=True)
        req = meta.get("_require")
        if req:
            ref, want = req.split("=", 1)
            got = self._resolve(ref, results, rid)
            if str(got) != want:
                self.tel.end(span, "ERROR", {"error.type": "precondition"})
                self.j.append("precondition_failed", actor=f"agent:{s['agent']}", run=rid, subject=s["id"],
                              require=req, got=got)
                return self._fail(run, None, s, f"precondition {ref} = {got}, needs {want}", dead=False)
        skill = self.sys.registry.get(s["skill"])
        if skill and skill.write:
            holder = self._lease(rid, self._devices(s["skill"], args))
            if holder:
                self._set(rid, s["id"], state="pending", not_before=time.time() + 2.0)
                self.j.append("lease_wait", actor="engine", run=rid, subject=s["id"], held_by=holder,
                              devices=self._devices(s["skill"], args))
                self.tel.end(span, "OK", {"twig.lease_wait": holder})
                return None
        if skill and skill.write and s["attempts"] > 0 and not skill.reconcile and \
                (s["error"] or "").find("outcome unknown") >= 0:
            # A previous attempt timed out with an unknown outcome and this
            # skill cannot check what happened: do not risk doing it twice.
            self.tel.end(span, "ERROR", {"error.type": "unknown_outcome"})
            return self._fail(run, None, s, "previous attempt timed out with an unknown outcome and the effect "
                              "cannot be reconciled; resolve by hand", dead=True)
        if skill and skill.write and skill.reconcile and s["attempts"] > 0:
            try:
                prior = skill.reconcile(ctx, args)
            except Exception:  # noqa: BLE001 - reconcile is best effort; fall through to a real attempt
                prior = None
            if prior is not None:
                self.j.append("step_reconciled", actor="engine", run=rid, subject=s["id"])
                self.tel.end(span, "OK", {"twig.reconciled": True})
                return self._done(run, s, {"reconciled": True, "result": prior})
        approved = bool(s["needs_approval"]) and bool(self.s.one(
            "SELECT 1 FROM approvals WHERE run_id=? AND step_id=? AND state='approved'", (rid, s["id"])))
        call = self.sys.gateway.invoke(self._grant(rid, s["agent"]), s["skill"], args, ctx, approved=approved,
                                       span_parent=span)
        self.s.x("UPDATE steps SET attempts=attempts+1 WHERE run_id=? AND id=?", (rid, s["id"]))
        if call.ok:
            res = call.result
            if call.flags:
                self.j.append("injection_suspected", actor="gateway", run=rid, subject=s["id"], flags=call.flags)
            if isinstance(res, dict) and res.get("done") is False and meta.get("_poll"):
                if time.time() - (s["started"] or time.time()) > float(meta.get("_deadline", 3600)):
                    self.tel.end(span, "ERROR", {"error.type": "deadline"})
                    return self._fail(run, None, s, "deadline passed while polling", dead=True)
                self._set(rid, s["id"], state="pending", not_before=time.time() + float(meta["_poll"]),
                          result=dumps(res), attempts=s["attempts"])
                self.tel.end(span, "OK", {"twig.poll": True})
                return None
            if isinstance(res, dict) and res.get("_review"):
                self.s.x("UPDATE steps SET result=?, needs_approval=1, state='pending' WHERE run_id=? AND id=?",
                         (dumps(res), rid, s["id"]))
                aid = secrets.token_hex(6)
                self.s.x("INSERT INTO approvals VALUES (?,?,?,?,?,?,NULL,NULL,?,NULL)",
                         (aid, rid, s["id"], "review", dumps({"skill": s["skill"], "review": res["_review"],
                                                              "result": res}), "pending", time.time()))
                self._set(rid, s["id"], state="waiting_approval")
                self.j.append("review_requested", actor=f"agent:{s['agent']}", run=rid, subject=s["id"],
                              approval=aid, reason=res["_review"])
                self.tel.end(span, "OK", {"twig.review": True})
                return None
            self.tel.end(span, "OK")
            return self._done(run, s, res)
        self.tel.end(span, "ERROR", {"error.type": call.error})
        if call.denied:
            return self._fail(run, None, s, "denied: " + call.error, dead=False)
        if s["attempts"] + 1 < s["max_attempts"]:
            backoff = min(30.0, 0.5 * 2 ** s["attempts"])
            self._set(rid, s["id"], state="pending", not_before=time.time() + backoff, error=call.error)
            self.j.append("step_retry", actor="engine", run=rid, subject=s["id"], error=call.error, backoff_s=backoff)
            return None
        return self._fail(run, None, s, call.error, dead=True)

    def _done(self, run, s, res):
        self._set(run["id"], s["id"], state="done", result=dumps(res), ended=time.time(), error=None)
        self.j.append("step_done", actor=f"agent:{s['agent']}", run=run["id"], trace=run["trace_id"], subject=s["id"],
                      skill=s["skill"])

    def _fail(self, run, steps, s, error, dead):
        rid = run["id"]
        self._set(rid, s["id"], state="dead" if dead else "failed", error=error, ended=time.time())
        if dead:
            self.s.x("INSERT INTO dlq (run_id, step_id, error, t) VALUES (?,?,?,?)", (rid, s["id"], error, time.time()))
        self.j.append("step_failed", actor=f"agent:{s['agent']}", run=rid, trace=run["trace_id"], subject=s["id"],
                      error=error, dead_letter=dead)
        for comp in s["args"].get("_on_fail") or []:
            if self.s.x("UPDATE steps SET state='pending' WHERE run_id=? AND id=? AND state='standby'", (rid, comp)):
                self.j.append("compensation", actor="engine", run=rid, subject=comp, because=s["id"])

    def _settle(self, rid):
        run = self.run(rid)
        states = [s["state"] for s in run["steps"]]
        if any(st == "waiting_approval" for st in states):
            new = "waiting_approval"
        elif all(st in TERMINAL for st in states):
            bad = [s for s in run["steps"] if s["state"] in ("failed", "dead") and not s["args"].get("_optional")]
            new = "failed" if bad else "succeeded"
        else:
            new = "running"
        if new != run["state"]:
            outcome = None
            if new in ("succeeded", "failed"):
                pres = next((s["result"] for s in run["steps"] if s["id"] == "present" and s["state"] == "done"), None)
                outcome = dumps({"state": new, "failed": [s["id"] for s in run["steps"] if s["state"] in ("failed", "dead")],
                                 "view": pres})
                with self._locks_mu:
                    for k in [k for k in self.grants if k[0] == rid]:
                        del self.grants[k]
                self.sys.identity.revoke_run(rid)
                self._release(rid)
                self.tel.end(run["slots"]["_span"], "OK" if new == "succeeded" else "ERROR")
            self.s.x("UPDATE runs SET state=?, updated=?, outcome=COALESCE(?, outcome) WHERE id=?",
                     (new, time.time(), outcome, rid))
            self.j.append("run_state", actor="engine", run=rid, trace=run["trace_id"], subject=new)

    # ------------------------------------------------------- operations ---
    def drive(self, rid: str, timeout: float = 30.0, sleep=time.sleep) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            progressed = self.tick(rid)
            r = self.run(rid)
            if r["state"] in ("succeeded", "failed", "cancelled", "waiting_approval") and not progressed:
                return r
            if not progressed:
                due = [s["not_before"] for s in r["steps"] if s["state"] == "pending" and s["not_before"]]
                sleep(max(0.01, min(1.0, (min(due) - time.time()) if due else 0.05)))
        return self.run(rid)

    def approve(self, aid: str, user: dict, ok: bool, reason: str = "") -> dict:
        ap = self.s.one("SELECT * FROM approvals WHERE id=?", (aid,))
        if not ap:
            raise KeyError(aid)
        run = self.run(ap["run_id"])
        if self.sys.identity.policy.get("four_eyes") and ok and run["created_by"] == user["id"]:
            raise PermissionError("four-eyes policy: the requester cannot approve their own run")
        n = self.s.x("UPDATE approvals SET state=?, decided_by=?, reason=?, decided=? WHERE id=? AND state='pending'",
                     ("approved" if ok else "rejected", user["id"], reason, time.time(), aid))
        if n == 0:
            cur = self.s.one("SELECT state, decided_by FROM approvals WHERE id=?", (aid,))
            raise RuntimeError(f"conflict: approval already {cur['state']} by {cur['decided_by']}")
        if ap["role"] == "review":
            st = self.s.one("SELECT result FROM steps WHERE run_id=? AND id=?", (ap["run_id"], ap["step_id"]))
            if ok:
                self._set(ap["run_id"], ap["step_id"], state="done", ended=time.time(), needs_approval=0)
            else:
                self._set(ap["run_id"], ap["step_id"], state="failed", ended=time.time(), error="review rejected")
            _ = st
        else:
            self._set(ap["run_id"], ap["step_id"], state="pending")
        self.j.append("approval_decided", actor=user["id"], run=ap["run_id"], subject=ap["step_id"], approval=aid,
                      decision="approved" if ok else "rejected", reason=reason)
        self._settle(ap["run_id"])
        return self.run(ap["run_id"])

    def cancel(self, rid: str, user: dict) -> dict:
        n = self.s.x("UPDATE steps SET state='cancelled', ended=? WHERE run_id=? AND state IN "
                     "('pending','waiting_approval','standby')", (time.time(), rid))
        self.s.x("UPDATE approvals SET state='cancelled' WHERE run_id=? AND state='pending'", (rid,))
        self.sys.identity.revoke_run(rid)
        self.s.x("UPDATE runs SET state='cancelled', updated=? WHERE id=? AND state NOT IN ('succeeded','failed')",
                 (time.time(), rid))
        self._release(rid)
        self.j.append("run_cancelled", actor=user["id"], run=rid, steps=n)
        return self.run(rid)

    def resume_all(self) -> list[str]:
        """After a crash: steps left 'running' are reconciled or re-queued."""
        out = []
        for s in self.s.q("SELECT s.*, r.trace_id, r.scope, r.created_by FROM steps s JOIN runs r ON r.id = s.run_id "
                          "WHERE s.state='running'"):
            skill = self.sys.registry.get(s["skill"])
            run = self.run(s["run_id"])
            results = {x["id"]: x["result"] for x in run["steps"] if x["state"] == "done"}
            prior = None
            if skill and skill.reconcile:
                try:
                    args = self._resolve({k: v for k, v in json.loads(s["args"]).items() if not k.startswith("_")},
                                         results, s["run_id"])
                    prior = skill.reconcile(Ctx(self.sys, s["run_id"], s["trace_id"], s["scope"],
                                                self.sys.scopes_of(s["created_by"])), args)
                except Exception:  # noqa: BLE001
                    prior = None
            if prior is not None:
                self._set(s["run_id"], s["id"], state="done", result=dumps({"reconciled": True, "result": prior}),
                          ended=time.time())
            else:
                self._set(s["run_id"], s["id"], state="pending")
            self.j.append("step_resumed", actor="engine", run=s["run_id"], subject=s["id"], reconciled=prior is not None)
            out.append(f"{s['run_id']}/{s['id']}")
        return out

    def learn(self, rid: str) -> dict:
        run = self.run(rid)
        version = run["slots"].get("_procedure", f"{run['kind']}@1")
        kg = self.sys.kg
        p = kg.entity("procedure", version)
        bad = [s["id"] for s in run["steps"] if s["state"] in ("failed", "dead") and s["id"] not in ("learn",)]
        ok = not bad
        kg.assert_(p, "succeeded" if ok else "failed", kg.entity("run", rid), source=f"run:{rid}",
                   memory="procedural")
        rows = self.s.q("SELECT state FROM runs WHERE kind=? AND state IN ('succeeded','failed')", (run["kind"],))
        n_ok = sum(1 for r in rows if r["state"] == "succeeded") + (1 if ok else 0)
        rate = round(n_ok / (len(rows) + 1), 3)
        kg.assert_(p, "success_rate", value=rate, source=f"run:{rid}", memory="procedural")
        return {"procedure": version, "ok": ok, "failed_steps": bad, "success_rate": rate}

    # ----------------------------------------------------------- worker ---
    def start_worker(self, interval: float = 0.2) -> None:
        if self._worker:
            return
        self.resume_all()

        def one(rid):
            try:
                return self.tick(rid)
            except Exception as e:  # noqa: BLE001 - keep the worker alive; the error is journaled
                self.j.append("worker_error", actor="engine", run=rid, error=f"{type(e).__name__}: {e}")
                return False
            finally:
                with self._locks_mu:
                    self._inflight.discard(rid)

        def loop():
            # Each run's tick goes to its own pool thread; a run already being
            # ticked is skipped, so a slow run never delays the others.
            while not self._stop.is_set():
                for r in self.s.q("SELECT id FROM runs WHERE state IN ('running','waiting_approval')"):
                    with self._locks_mu:
                        if r["id"] in self._inflight:
                            continue
                        self._inflight.add(r["id"])
                    self.ticks.submit(one, r["id"])
                self._stop.wait(interval)
        self._worker = threading.Thread(target=loop, daemon=True, name="twig-worker")
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()
