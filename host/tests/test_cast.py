"""The cast: characters and handoffs read from the journal, never invented."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from twig import cast  # noqa: E402
from twig.server import Api  # noqa: E402
from twig.sim import SimTwigd  # noqa: E402
from twig.system import System  # noqa: E402
from twig.target import Target  # noqa: E402


def ev(seq, actor, ev_, run=None, subject=None, **kw):
    return {"seq": seq, "t": seq * 1000, "ev": ev_, "actor": actor, "run": run, "subject": subject, **kw}


def test_build_counts_characters_handoffs_and_the_target_from_events_only():
    events = [
        ev(1, "system", "ledger"),
        ev(2, "user:ana", "intent", "r1", "is kalman better than ema?"),
        ev(3, "agent:research", "tool_call", "r1", "kg.context"),
        ev(4, "agent:planner", "step_done", "r1", "plan", skill="plan.spec"),
        ev(5, "user:ana", "approval_decided", "r1", "start"),
        ev(6, "agent:executor", "tool_call", "r1", "target.start"),
        ev(7, "agent:verifier", "step_done", "r1", "analyze", skill="exp.analyze"),
        ev(8, "user:vic", "comment", "r2", "x"),          # another run: no handoff from r1's last actor
    ]
    c = cast.build(events)
    ids = [x["id"] for x in c["characters"]]
    # people first, then agents in workflow order, then the target; the ledger genesis line is not a character
    assert ids == ["user:ana", "user:vic", "agent:research", "agent:planner", "agent:executor", "agent:verifier", "target"]
    by = {x["id"]: x for x in c["characters"]}
    assert by["user:ana"]["events"] == 2 and by["user:ana"]["kind"] == "person"
    assert by["target"]["kind"] == "target" and by["target"]["events"] == 1
    assert by["agent:planner"]["role"] == cast.ROLES["planner"]
    links = {(lk["from"], lk["to"]): lk["n"] for lk in c["links"]}
    assert links == {("user:ana", "agent:research"): 1, ("agent:research", "agent:planner"): 1,
                     ("agent:planner", "user:ana"): 1, ("user:ana", "agent:executor"): 1,
                     ("agent:executor", "target"): 1, ("target", "agent:verifier"): 1}
    assert ("user:ana", "user:vic") not in links and ("agent:verifier", "user:vic") not in links
    # AI acted 4 times; people decided 3 times (intent, approval, comment); one call reached the target; one verdict
    assert c["balance"] == {"ai": 4, "people": 3, "target": 1, "judged": 1}
    assert c["window"]["events"] == 7 and [e["seq"] for e in c["recent"]] == [2, 3, 4, 5, 6, 7, 8]


def test_kill_switch_is_a_people_decision_and_a_failed_target_call_does_not_count():
    c = cast.build([ev(1, "user:ana", "kill_switch", on=True),
                    ev(2, "agent:executor", "tool_call", "r", "target.start", ok=False)])
    assert c["balance"]["people"] == 1 and c["balance"]["target"] == 0
    assert any(lk["to"] == "target" for lk in c["links"])      # the attempt is still a recorded handoff


def test_empty_journal_gives_an_empty_cast():
    c = cast.build([])
    assert c["characters"] == [] and c["links"] == [] and c["balance"] == {"ai": 0, "people": 0, "target": 0, "judged": 0}


def test_run_story_is_the_runs_handoffs_in_order():
    s = cast.run_story([ev(1, "user:ana", "intent", "r"), ev(2, "agent:executor", "tool_call", "r", "target.start"),
                        ev(3, "engine", "run_state", "r", "succeeded")])
    assert [(x["from"], x["to"]) for x in s] == [(None, "user:ana"), ("user:ana", "agent:executor"),
                                                ("agent:executor", "target"), ("target", "engine")]


def system(tmp_path):
    S = System(str(tmp_path / "t.db"), devices={"dev-0": Target(SimTwigd(seed=1))}, use_llm=False,
               memory_path=str(tmp_path / "m.json"), datasets_root=str(tmp_path / "ds"))
    return S


def test_cast_api_is_real_journal_data_and_respects_scopes(tmp_path):
    S = system(tmp_path)
    api = Api(S)
    ana = S.identity.user(S.identity.add_user("ana", ["approver"]))
    team = S.identity.user(S.identity.add_user("tia", ["viewer"], scopes=["team"]))
    rid = S.engine.create("is kalman better than ema?", ana, None, "text")["id"]
    for _ in range(20):
        r = S.engine.drive(rid, timeout=10, sleep=lambda x: None)
        pend = [a for a in r["approvals"] if a["state"] == "pending"]
        for a in pend:
            S.engine.approve(a["id"], ana, True)
        if not pend and r["state"] in ("succeeded", "failed", "cancelled"):
            break
    code, c = api.handle("GET", "/api/cast", {}, {}, ana)
    assert code == 200
    ids = {x["id"] for x in c["characters"]}
    assert {"user:ana", "agent:planner", "agent:executor", "agent:verifier", "target"} <= ids
    # every count is a count of journal lines
    n_ana = sum(1 for e in S.journal.recent(5000) if e.get("actor") == "user:ana")
    assert next(x for x in c["characters"] if x["id"] == "user:ana")["events"] == n_ana
    assert c["balance"]["people"] >= 2 and c["balance"]["target"] >= 1 and c["balance"]["ai"] > 0
    assert any(lk["to"] == "target" and lk["from"] == "agent:executor" for lk in c["links"])
    assert c["simulated"] is True                                # the console says the target is a simulation
    # a principal outside the run's scope sees none of its characters' run events
    code, ct = api.handle("GET", "/api/cast", {}, {}, team)
    assert code == 200 and "agent:planner" not in {x["id"] for x in ct["characters"]}
    # replay: the run's story, scoped
    code, st = api.handle("GET", "/api/cast", {"run": rid}, {}, ana)
    assert code == 200 and st["story"][0]["to"] == "user:ana" and any(x["to"] == "target" for x in st["story"])
    assert st["truncated"] is False
    assert api.handle("GET", "/api/cast", {"run": rid}, {}, team)[0] == 403
    assert api.handle("GET", "/api/cast", {"run": "../etc"}, {}, ana)[0] == 400
    assert api.handle("GET", "/api/cast", {"run": "nope"}, {}, ana)[0] == 404
    assert api.handle("GET", "/api/cast", {"n": "x"}, {}, ana)[0] == 400
    assert api.handle("GET", "/api/cast", {}, {}, None)[0] == 401
