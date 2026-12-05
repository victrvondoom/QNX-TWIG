"""The cast: who did what, and who handed work to whom, read from the journal.

Every character here is an actor the hash-chained journal recorded: people
(user:NAME), the AI agents of the workflow (agent:NAME), the engine that
orchestrates them, operator tooling (cli, admin, system), and the target, which
appears when an agent calls a target.* tool. A link A -> B means that within
one run, an event by A was directly followed by an event by B (a handoff). A
run's tool call to target.* adds a handoff from the caller to the target.

Nothing is inferred beyond that: counts are counts of journal events in the
window, and every character, link and number can be traced back to journal
lines. The balance contrasts what AI agents did with what people decided, what
reached the target and what the verifier (the statistics) judged.
"""
from __future__ import annotations

# Roles as defined by the workflow procedures (workflow.py), in the order a run meets them.
ROLES = {
    "research": "gathers context from the knowledge graph and reads the target's flag catalogue",
    "planner": "proposes an experiment spec (AI proposes)",
    "security": "explains and enforces the policy gate before a rollout",
    "executor": "asks the target to start, only after a person approves",
    "monitor": "watches the experiment and diagnoses incidents",
    "data": "acquires the target's ledger and files it in the knowledge graph",
    "verifier": "checks data quality and runs the paired statistics (statistics judge)",
    "presenter": "composes the view you are reading",
    "optimizer": "learns which procedure worked, for next time",
}
AGENT_ORDER = list(ROLES)
TARGET = "target"
HUMAN_DECISIONS = {"intent", "approval_decided", "comment", "site_set", "site_cleared", "kill_switch", "capsule_created",
                   "capsule_published", "capsule_imported"}
JUDGE_SKILLS = {"exp.analyze", "data.verify", "exchange.attest"}


def kind_of(actor: str) -> str:
    if actor == TARGET:
        return "target"
    if actor.startswith("user:"):
        return "person"
    if actor.startswith("agent:"):
        return "agent"
    if actor == "engine":
        return "engine"
    return "system"


def _name(actor: str) -> str:
    return actor.split(":", 1)[1] if ":" in actor else actor


def _role(actor: str) -> str:
    k = kind_of(actor)
    if k == "agent":
        return ROLES.get(_name(actor), "an agent of the workflow")
    return {"person": "a person: asks, approves, comments (people decide)",
            "engine": "orchestrates the workflow: runs each step when its inputs are ready",
            "target": "the attached device: it decides whether a change is safe at a cycle boundary (the target decides)",
            "system": "operator tooling (command line, administration)"}[k]


def build(events: list[dict], recent: int = 60) -> dict:
    """Aggregate journal events (oldest first) into characters, handoffs and a balance."""
    chars: dict[str, dict] = {}
    links: dict[tuple[str, str], dict] = {}
    last_by_run: dict[str, str] = {}
    bal = {"ai": 0, "people": 0, "target": 0, "judged": 0}

    def touch(actor: str, e: dict) -> None:
        c = chars.setdefault(actor, {"id": actor, "name": _name(actor), "kind": kind_of(actor), "role": _role(actor),
                                     "events": 0, "last": None})
        c["events"] += 1
        c["last"] = {"ev": e.get("ev"), "subject": e.get("subject"), "t": e.get("t"), "run": e.get("run")}

    def link(a: str, b: str, t) -> None:
        if a == b:
            return
        lk = links.setdefault((a, b), {"from": a, "to": b, "n": 0, "last": None})
        lk["n"] += 1
        lk["last"] = t

    for e in events:
        actor = str(e.get("actor") or "system")
        if e.get("ev") == "ledger":
            continue
        touch(actor, e)
        k = kind_of(actor)
        subj = str(e.get("subject") or "")
        if k == "agent":
            bal["ai"] += 1
        elif k == "person" and e.get("ev") in HUMAN_DECISIONS:
            bal["people"] += 1
        if e.get("ev") == "step_done" and (e.get("skill") in JUDGE_SKILLS or subj in ("analyze", "quality", "attest")):
            bal["judged"] += 1
        run = e.get("run")
        if run:
            prev = last_by_run.get(run)
            if prev:
                link(prev, actor, e.get("t"))
            last_by_run[run] = actor
        if e.get("ev") == "tool_call" and subj.startswith("target."):
            touch(TARGET, e)
            link(actor, TARGET, e.get("t"))
            if e.get("ok") is not False:      # a refused or failed call did not reach the target's decision
                bal["target"] += 1
            if run:
                last_by_run[run] = TARGET

    order = {"person": 0, "engine": 1, "agent": 2, "target": 3, "system": 4}
    agent_rank = {f"agent:{a}": i for i, a in enumerate(AGENT_ORDER)}
    cs = sorted(chars.values(), key=lambda c: (order[c["kind"]], agent_rank.get(c["id"], 99), c["id"]))
    tail = [{k: e.get(k) for k in ("seq", "t", "ev", "actor", "run", "subject")} for e in events if e.get("ev") != "ledger"]
    return {
        "window": {"events": sum(c["events"] for c in cs if c["kind"] != "target"),
                   "from": events[0].get("t") if events else None, "to": events[-1].get("t") if events else None},
        "characters": cs,
        "links": sorted(links.values(), key=lambda lk: (-lk["n"], lk["from"], lk["to"])),
        "balance": bal,
        "recent": tail[-recent:],
        "roles": ROLES,
    }


def run_story(events: list[dict]) -> list[dict]:
    """One run's events in order, as handoffs (from -> to), for a replay."""
    out, prev = [], None
    for e in events:
        if e.get("ev") == "ledger":
            continue
        actor = str(e.get("actor") or "system")
        out.append({"seq": e.get("seq"), "t": e.get("t"), "ev": e.get("ev"), "subject": e.get("subject"),
                    "from": prev, "to": actor})
        prev = actor
        if e.get("ev") == "tool_call" and str(e.get("subject") or "").startswith("target."):
            out.append({"seq": e.get("seq"), "t": e.get("t"), "ev": "target", "subject": e.get("subject"),
                        "from": actor, "to": TARGET})
            prev = TARGET
    return out


# ------------------------------------------------------------- procedures ---
# The landing page's "walk the loop" reads the real procedures, so it cannot
# drift from what the engine runs. Only the shape is public: step ids, agents,
# skills, dependencies and the gates. Arguments (device names, request text,
# capsule ids) never leave the server; placeholders are used to build the
# lists and then dropped.
PROCEDURE_KINDS = {
    "experiment": ("Ask a question", "is kalman better than ema?", {}),
    "rollout": ("Roll out a proven change", "roll out filter=kalman", {"key": "filter", "value": "kalman"}),
    "investigate": ("Investigate an incident", "why was filter rolled back?", {}),
    "reproduce": ("Reproduce someone else's result", "reproduce a capsule", {"capsule": "capsule"}),
}


# Skills that change what a target runs, and skills that only read from one.
TARGET_WRITES = {"target.start", "rollout.stage", "rollout.revert"}
TARGET_READS = {"target.flags", "target.flag", "exp.wait", "data.acquire", "rollout.check"}
FLEET = [f"d{i}" for i in range(8)]     # a placeholder fleet, so a rollout stages 1 %, 25 %, 100 % as it would


def touches_target(skill: str) -> bool:
    """A step whose skill acts on, or reads from, a target device."""
    return skill.startswith("target.") or skill in TARGET_WRITES or skill in TARGET_READS


def procedures() -> list[dict]:
    from .workflow import procedure      # imported here: workflow pulls in the engine's dependencies
    out = []
    for kind, (title, example, slots) in PROCEDURE_KINDS.items():
        steps = procedure(kind, example, dict(slots), list(FLEET), None)
        out.append({"kind": kind, "title": title, "example": example, "steps": [
            {"id": s["id"], "agent": s["agent"], "role": ROLES.get(s["agent"], ""), "skill": s["skill"],
             "deps": list(s["deps"]), "approval": bool(s["args"].get("_approval")),
             "target": touches_target(s["skill"]), "changes_target": s["skill"] in TARGET_WRITES,
             "standby": bool(s["args"].get("_standby")), "judge": s["skill"] in JUDGE_SKILLS,
             "gate": s["args"].get("_require", "") if isinstance(s["args"].get("_require"), str) else ""}
            for s in steps]})
    return out
