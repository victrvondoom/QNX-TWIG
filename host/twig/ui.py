"""Generative UI, constrained: the server composes each view from a fixed
catalogue of component schemas that fit the run's intent (experiment →
comparison, investigation → graph and incidents, rollout → stages and
approvals, status → live metrics, question → cited answer). Each component is
validated before it is sent; the browser renders only known component types,
and every button calls an authenticated API that re-checks permissions."""
from __future__ import annotations

import json

from . import schema
from .schema import obj

S, N, A, B = {"type": "string"}, {"type": ["number", "null"]}, {"type": "array"}, {"type": "boolean"}
COMPONENTS = {
    "header": obj(["title", "state"], title=S, subtitle=S, state=S, kind=S, lang={"type": ["string", "null"]}),
    "steps": obj(["steps"], steps={"type": "array", "items": obj(["id", "state"], True)}),
    "approval": obj(["id", "step", "state", "summary"], id=S, step=S, state=S, summary={"type": "object"}, role=S,
                    decided_by={"type": ["string", "null"]}),
    "verdicts": obj(["rows"], rows={"type": "array", "items": obj(["id", "verdict"], True)}),
    "metrics": obj(["items"], title=S, items={"type": "array", "items": obj(["label", "value"], True)}),
    "table": obj(["columns", "rows"], title=S, columns=A, rows=A),
    "graph": obj(["nodes", "edges"], nodes=A, edges=A, focus={"type": ["string", "null"]}),
    "incidents": obj(["items"], items=A),
    "answer": obj(["text"], text=S, cited=A, sources=A, invalid=A, facts=A),
    "quality": obj(["dataset", "quality"], dataset=S, quality={"type": "number"}, issues=A, review=S),
    "error": obj(["message"], message=S, step=S),
    "timeline": obj(["events"], events=A),
}


def component(type_: str, **props) -> dict | None:
    errs = schema.errors(props, COMPONENTS[type_])
    return None if errs else {"type": type_, "props": props}


class Composer:
    def __init__(self, sys):
        self.sys = sys

    def compose(self, rid: str) -> dict:
        r = self.sys.engine.run(rid)
        res = {s["id"]: s["result"] for s in r["steps"] if s["result"] is not None}
        C: list = [component("header", title=r["intent"][:200], subtitle=f"{r['kind']} · {r['channel']} · {r['id']}",
                             state=r["state"], kind=r["kind"], lang=r["lang"])]
        for ap in r["approvals"]:
            if ap["state"] == "pending":
                C.append(component("approval", id=ap["id"], step=ap["step_id"], state=ap["state"],
                                   summary=json.loads(ap["summary"]), role=ap["role"], decided_by=ap["decided_by"]))
        for s in r["steps"]:
            if s["state"] in ("failed", "dead") and s["error"]:
                C.append(component("error", message=s["error"][:600], step=s["id"]))
        k = r["kind"]
        if k == "reproduce":
            cap = res.get("capsule") or {}
            if cap.get("card"):
                cd = cap["card"]
                C.append(component("table", title="Reproducing a shared capsule (its numbers are NOT local evidence)",
                                   columns=["field", "value"], rows=[["capsule", cd["id"]], ["title", cd["title"]],
                                                                     ["reported verdict", cd["verdict"]],
                                                                     ["where it ran", cd["source_text"]],
                                                                     ["publisher", cd["publisher"]]]))
            pl = res.get("plan") or {}
            if pl.get("checklist"):
                C.append(component("table", title="Reproduction checklist", columns=["#", "item"],
                                   rows=[[i + 1, x] for i, x in enumerate(pl["checklist"])]))
            at = res.get("attest")
            if at:
                C.append(component("metrics", title="Independent local result", items=[
                    {"label": "local verdict", "value": at["local_verdict"]},
                    {"label": "reported verdict", "value": at["original_verdict"]},
                    {"label": "agree", "value": "yes" if at["agree"] else "no"},
                    {"label": "local evidence", "value": at["local_source"]},
                    {"label": "local capsule", "value": at["local_capsule"]}]))
        if k in ("experiment", "reproduce"):
            plan = (res.get("plan") or {}).get("spec")
            if plan:
                C.append(component("table", title="Experiment plan (accepted by twigd admission control)",
                                   columns=["field", "value"], rows=[[a, str(b)] for a, b in plan.items()]))
            w = res.get("watch")
            if w:
                C.append(component("metrics", title="On-target progress", items=[
                    {"label": "state", "value": w.get("state")}, {"label": "block", "value": w.get("block")},
                    {"label": "of", "value": w.get("blocks")}, {"label": "guardrail trips", "value": w.get("trips")}]))
            a = res.get("analyze")
            if a:
                C.append(component("verdicts", rows=[{
                    "id": x["id"], "key": x["key"], "control": x["control_name"], "treatment": x["treatment_name"],
                    "verdict": x["verdict"], "pairs": x["pairs"], "delta": (x.get("metric") or {}).get("delta"),
                    "p": (x.get("metric") or {}).get("p"), "p_always_valid": (x.get("metric") or {}).get("p_always_valid"),
                    "trips": x["trips"]} for x in a["experiments"]]))
        if k in ("experiment", "investigate"):
            q = res.get("quality") or res.get("acquire")
            if q and "quality" in q:
                C.append(component("quality", dataset=q.get("dataset", ""), quality=float(q["quality"]),
                                   issues=q.get("issues", [])[:20], review=q.get("_review", "")))
            inc = res.get("incidents")
            if inc:
                C.append(component("incidents", items=inc["incidents"]))
            g = res.get("graph")
            dev = next((s["args"].get("device") for s in r["steps"] if s["args"].get("device")), None)
            if g and dev:
                focus = self.sys.kg.resolve(dev, "device")
                if focus:
                    gr = self.sys.kg.graph(focus["id"], 2, self.sys.scopes_of(r["created_by"]))
                    C.append(component("graph", nodes=gr["nodes"], edges=gr["edges"], focus=focus["id"]))
        if k == "rollout":
            stages = [s for s in r["steps"] if s["skill"] in ("rollout.stage", "rollout.check", "rollout.revert")]
            C.append(component("table", title="Rollout stages", columns=["step", "state", "devices", "result"],
                               rows=[[s["id"], s["state"], ", ".join(s["args"].get("devices", [])),
                                      json.dumps(s["result"])[:160] if s["result"] else (s["error"] or "")]
                                     for s in stages]))
            ev = res.get("evidence")
            if ev:
                C.append(component("metrics", title="Evidence gate", items=[
                    {"label": "state", "value": ev["state"]}, {"label": "devices", "value": len(ev["devices"])},
                    *[{"label": k2, "value": v} for k2, v in ev["counts"].items()]]))
        if k == "status":
            fl, cl, st = res.get("flags") or {}, res.get("clients") or {}, res.get("status") or {}
            C.append(component("metrics", title="Live target", items=[
                {"label": "flags", "value": len(fl.get("flags", []))}, {"label": "apps", "value": len(cl.get("clients", []))},
                {"label": "config gen", "value": fl.get("gen")}, {"label": "experiment", "value": (st.get("exp") or {}).get("state")},
                {"label": "tick µs", "value": fl.get("tick_us")}, {"label": "guard misses", "value": fl.get("guard_misses")}]))
            if fl.get("flags"):
                C.append(component("table", title="Flags", columns=["key", "type", "value", "default", "owners"],
                                   rows=[[f["key"], f["type"], (f.get("variants") or [None] * 99)[f["value"]] if
                                          f["type"] == "enum" and f.get("variants") else f["value"], f["default"],
                                          f.get("owners")] for f in fl["flags"]]))
            if cl.get("clients"):
                C.append(component("table", title="Real-time apps", columns=["app", "pid", "period µs", "budget µs"],
                                   rows=[[c["app"], c["pid"], c["period_ns"] / 1000, c["budget_ns"] / 1000]
                                         for c in cl["clients"]]))
        if k == "debt" and res.get("debt"):
            C.append(component("table", title="Flag-debt worklist", columns=["kind", "flag", "why", "action", "where"],
                               rows=[[i["kind"], i["key"], i["why"], i["action"], ", ".join(i["where"][:3])]
                                     for i in res["debt"]["items"]]))
        if k == "question" and res.get("answer"):
            a = res["answer"]
            C.append(component("answer", text=a["text"], cited=a.get("cited", []), sources=a.get("sources", []),
                               invalid=a.get("invalid_citations", []), facts=a.get("facts", [])))
        ctx = res.get("context")
        if ctx and ctx.get("facts") and k != "experiment":
            C.append(component("table", title="Knowledge-graph facts used", columns=["fact", "relation", "since", "source"],
                               rows=[[f["src"], f"{f['rel']} {f['dst'] or f['value']}", f["valid_at"], f["source"]]
                                     for f in ctx["facts"][:20]]))
        C.append(component("steps", steps=[{"id": s["id"], "agent": s["agent"], "skill": s["skill"], "state": s["state"],
                                            "attempts": s["attempts"], "error": s["error"]} for s in r["steps"]]))
        dropped = sum(1 for c in C if c is None)
        if dropped:
            self.sys.journal.append("ui_component_rejected", actor="agent:presenter", run=rid, count=dropped)
        return {"run": rid, "kind": k, "state": r["state"], "components": [c for c in C if c]}
