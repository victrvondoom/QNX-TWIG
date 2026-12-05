"""The unified system, tested against the brief's acceptance criteria
(numbers in comments). Targets are the simulated twigd in twig/sim.py."""
import json
import os
import sys
import tempfile
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from twig import evals, schema  # noqa: E402
from twig.datasets import Datasets  # noqa: E402
from twig.security import load_policy, redact  # noqa: E402
from twig.sim import SimTwigd  # noqa: E402
from twig.store import Store  # noqa: E402
from twig.system import System  # noqa: E402
from twig.target import Target  # noqa: E402
from twig.workflow import Ctx, classify  # noqa: E402


def make(n=1, **kw):
    d = tempfile.mkdtemp()
    sims = {f"car-{i}": SimTwigd(seed=i + 1, **kw) for i in range(n)}
    S = System(os.path.join(d, "t.db"), devices={k: Target(v) for k, v in sims.items()}, use_llm=False,
               memory_path=os.path.join(d, "m.json"), datasets_root=os.path.join(d, "ds"))
    return S, sims


def user(S, name="ana", roles=("approver",)):
    return S.identity.user(S.identity.add_user(name, list(roles)))


def finish(S, rid, u, approve=True):
    for _ in range(20):
        r = S.engine.drive(rid, timeout=10, sleep=lambda x: None)
        pend = [a for a in r["approvals"] if a["state"] == "pending"]
        if not pend:
            if r["state"] in ("succeeded", "failed", "cancelled"):
                return r
            continue
        for a in pend:
            S.engine.approve(a["id"], u, approve)
    return S.engine.run(rid)


# 1, 2, 9, 13 ------------------------------------------------------------------
def test_intent_runs_end_to_end_with_provenance_view_and_trace():
    S, sims = make()
    u = user(S)
    r = finish(S, S.engine.create("is kalman better than ema for filter?", u)["id"], u)
    assert r["state"] == "succeeded"
    view = r["outcome"]["view"]
    types = [c["type"] for c in view["components"]]
    assert {"verdicts", "quality", "graph", "steps"} <= set(types)
    v = next(c for c in view["components"] if c["type"] == "verdicts")["props"]["rows"][0]
    assert v["verdict"] == "SHIP_TREATMENT" and v["treatment"] == "kalman"
    text, facts = S.kg.context("what do we know about car-0 and kalman")
    assert facts and all(f["source"].startswith(("dataset:", "run:")) for f in facts)
    assert any(f["rel"] == "verdict" for f in facts)
    spans = S.telemetry.spans(r["trace_id"])
    names = {s["name"].split()[0] for s in spans}
    assert {"invoke_workflow", "invoke_agent", "execute_tool"} <= names
    otlp = S.telemetry.otlp(r["trace_id"])
    assert otlp["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["traceId"] == r["trace_id"]
    assert S.journal.verify()["ok"]
    assert sims["car-0"].starts == 1


# 3, 5 ---------------------------------------------------------------------------
def test_gateway_enforces_grants_approval_schema_budget_kill():
    S, _ = make()
    ctx = Ctx(S, "r1", "t1", "org", ["org"])
    g = S.identity.grant("research", "r1")
    assert S.gateway.invoke(g, "target.flags", {"device": "car-0"}, ctx).ok
    assert "grant" in S.gateway.invoke(g, "target.set", {"key": "filter", "value": 1}, ctx).error
    ex = S.identity.grant("executor", "r1")
    c = S.gateway.invoke(ex, "target.set", {"device": "car-0", "key": "filter", "value": 1}, ctx)
    assert c.denied and "approval" in c.error
    assert "invalid input" in S.gateway.invoke(g, "target.flags", {"device": "x y;rm"}, ctx).error
    assert "another run" in S.gateway.invoke(g, "target.flags", {}, Ctx(S, "r2", "t", "org", ["org"])).error
    forged = g[:-2] + ("11" if g.endswith("00") else "00")     # always a different signature (1 in 256 ends in 00)
    assert "signature" in S.gateway.invoke(forged, "target.flags", {}, ctx).error
    S.store.x("UPDATE grants SET used=budget")
    assert "budget" in S.gateway.invoke(g, "target.flags", {}, ctx).error
    g2 = S.identity.grant("research", "r1", ttl=-1)
    assert "expired" in S.gateway.invoke(g2, "target.flags", {}, ctx).error
    S.store.meta("kill_switch", "1")
    assert "kill" in S.gateway.invoke(S.identity.grant("research", "r1"), "target.flags", {}, ctx).error
    assert S.store.one("SELECT COUNT(*) n FROM journal WHERE kind='policy_denied'")["n"] >= 6


def test_policy_override_cannot_grant_never_agent_tools(tmp_path):
    p = tmp_path / "p.json"
    p.write_text(json.dumps({"agents": {"research": ["target.clear", "target.flags"]}}))
    pol = load_policy(str(p))
    assert pol["agents"]["research"] == ["target.flags"]


# 4 ------------------------------------------------------------------------------
def test_crash_after_start_resumes_without_double_start():
    S, sims = make()
    u = user(S)
    rid = S.engine.create("is kalman better than ema for filter?", u)["id"]
    r = S.engine.drive(rid, timeout=5, sleep=lambda x: None)
    S.engine.approve(r["approvals"][0]["id"], u, True)
    # the effect happens, then the process "dies" before the step is recorded
    spec = next(s for s in r["steps"] if s["id"] == "plan")["result"]["spec"]
    Target(sims["car-0"]).start(__import__("twig.target", fromlist=["Spec"]).Spec.from_dict(spec))
    S.store.x("UPDATE steps SET state='running' WHERE run_id=? AND id='start'", (rid,))
    S2 = System(S.store.path, devices={"car-0": Target(sims["car-0"])}, use_llm=False, memory_path=S.memory.path,
                datasets_root=S.datasets.root)
    assert S2.engine.resume_all() == [f"{rid}/start"]
    r = finish(S2, rid, u)
    assert r["state"] == "succeeded" and sims["car-0"].starts == 1
    st = next(s for s in r["steps"] if s["id"] == "start")
    assert st["result"]["reconciled"] is True


def test_transient_failures_retry_then_dead_letter():
    S, sims = make()
    u = user(S)
    real = sims["car-0"].__call__
    calls = {"n": 0}

    def flaky(argv):
        if argv[-1] == "clients":
            calls["n"] += 1
            raise OSError("ssh: connection reset")
        return real(argv)
    S.devices["car-0"] = Target(flaky)
    r = finish(S, S.engine.create("show live status", u)["id"], u)
    st = next(s for s in r["steps"] if s["id"] == "clients")
    assert st["state"] == "dead" and st["attempts"] == 3 and calls["n"] == 3
    assert r["state"] == "failed"
    assert S.store.one("SELECT COUNT(*) n FROM dlq")["n"] == 1
    assert next(s for s in r["steps"] if s["id"] == "present")["state"] == "done"  # failures still presented


# 6 ------------------------------------------------------------------------------
def test_untrusted_target_data_is_flagged_and_cannot_act():
    res = evals.run_case(next(c for c in evals.load("workflow")["cases"] if c["id"] == "injection-in-target-data"))
    assert res["ok"], res


def test_redaction():
    os.environ["DEMO_API_KEY"] = "s3cr3tvalue-123456"
    try:
        out = redact({"a": "Bearer abcdefghijklmnop1234", "b": "key s3cr3tvalue-123456 here", "token": "x",
                      "c": ["api_key=hunter2hunter2"]})
    finally:
        del os.environ["DEMO_API_KEY"]
    assert "abcdefghijklmnop" not in json.dumps(out) and "s3cr3t" not in json.dumps(out)
    assert out["token"] == "[REDACTED]" and "hunter2" not in out["c"][0]


# 7 ------------------------------------------------------------------------------
def test_acquisition_detects_errors():
    q, issues, _ = Datasets.assess("")
    assert q == 0
    sim = SimTwigd()
    t = Target(sim)
    good = t.read_file("/tmp/twig-events.jsonl")
    q, issues, info = Datasets.assess(good)
    assert q == 1.0 and not issues and info["head"]
    lines = good.splitlines()
    tampered = "\n".join(lines[:1] + [lines[2].replace("sensorfuse", "evil")] + lines[2:])
    kinds = {i["kind"] for i in Datasets.assess(tampered)[1]}
    assert "ledger_broken" in kinds
    kinds = {i["kind"] for i in Datasets.assess(good + good.splitlines()[1] + "\n{not json\n")[1]}
    assert {"duplicate", "unparseable", "ledger_broken"} <= kinds
    sim.events.append({"t": 3, "ev": "brand_new_event", "x": 1})
    q2, iss, _ = Datasets.assess(t.read_file("/tmp/twig-events.jsonl"))
    assert any(i["kind"] == "drift" for i in iss) and q2 < 1


def test_stale_fetch_is_reported():
    S, _ = make()
    t = S.device("car-0").read_file("/tmp/twig-events.jsonl")
    S.datasets.ingest("car-0", "/p", t)
    r = S.datasets.ingest("car-0", "/p", t)
    assert r["issue_counts"].get("stale") == 1


# 8 ------------------------------------------------------------------------------
def test_evaluations_pass_and_are_repeatable():
    for fn in (evals.intent_suite, evals.planner_suite):
        a, b = fn(), fn()
        assert a["score"] == 1.0 and [r["ok"] for r in a["rows"]] == [r["ok"] for r in b["rows"]]


def test_ablation_measures_quality_gate():
    r = evals.ablate("quality", ["corrupt-data-review"])
    assert r["with"] == 1.0 and r["without"] == 0.0 and r["changed"][0]["id"] == "corrupt-data-review"


def test_failure_to_test_capture(tmp_path):
    S, _ = make()
    u = user(S)
    r = finish(S, S.engine.create("is kalman better than ema for filter?", u)["id"], u, approve=False)
    case = evals.capture(S, r["id"], str(tmp_path / "reg.json"))
    assert case["observed"]["failed"][0]["step"] == "start"
    assert json.loads((tmp_path / "reg.json").read_text())["cases"][0]["id"] == case["id"]


# 10 -----------------------------------------------------------------------------
def test_voice_and_text_share_context_and_classifier_is_multilingual():
    S, _ = make()
    u = user(S)
    S.engine.drive(S.engine.create("show live status", u, channel="text")["id"], 5, sleep=lambda x: None)
    v = S.engine.create("car-0 की स्थिति दिखाओ", u, lang="Hindi", channel="voice")
    assert v["kind"] == "status" and v["channel"] == "voice" and v["slots"]["devices"] == ["car-0"]
    assert classify("kalman ema விட சிறந்ததா?", S.known())[0] == "experiment"


# 11 -----------------------------------------------------------------------------
@pytest.mark.parametrize("case", ["rollout-unproven", "rollout-proven", "rollout-guardrail-revert"])
def test_rollouts_are_gated_and_reversible(case):
    res = evals.run_case(next(c for c in evals.load("workflow")["cases"] if c["id"] == case))
    assert res["ok"], res


# 12 -----------------------------------------------------------------------------
def test_collaboration_conflicts_scopes_and_four_eyes():
    S, _ = make()
    a, b = user(S, "ana"), user(S, "bo")
    r = S.engine.drive(S.engine.create("is kalman better than ema for filter?", a)["id"], 5, sleep=lambda x: None)
    ap = r["approvals"][0]["id"]
    S.engine.approve(ap, b, True)
    with pytest.raises(RuntimeError, match="conflict"):
        S.engine.approve(ap, a, False)
    S.identity.policy["four_eyes"] = True
    r2 = S.engine.drive(S.engine.create("is kalman better than ema for filter?", a)["id"], 5, sleep=lambda x: None)
    with pytest.raises(PermissionError):
        S.engine.approve(r2["approvals"][0]["id"], a, True)
    with pytest.raises(PermissionError):
        S.engine.create("show live status", a, scope="team:secret")


def test_capabilities_scoped_and_percent():
    S, _ = make()
    a = user(S, "ana")
    S.caps.set("run.rollout", "org", False)
    with pytest.raises(PermissionError):
        S.engine.create("roll out filter=kalman", a)
    S.caps.set("run.rollout", "user:ana", True)
    assert S.caps.enabled("run.rollout", a)
    S.caps.set("ui.voice", "org", True, percent=50)
    users = [user(S, f"u{i}", ("viewer",)) for i in range(40)]
    on = sum(S.caps.enabled("ui.voice", x) for x in users)
    assert 8 < on < 32 and S.caps.enabled("ui.voice", users[0]) == S.caps.enabled("ui.voice", users[0])


# 14 -----------------------------------------------------------------------------
def test_cancel_revokes_grants():
    S, _ = make()
    u = user(S)
    r = S.engine.drive(S.engine.create("is kalman better than ema for filter?", u)["id"], 5, sleep=lambda x: None)
    S.engine.cancel(r["id"], u)
    assert S.engine.run(r["id"])["state"] == "cancelled"
    assert S.store.one("SELECT COUNT(*) n FROM grants WHERE run_id=? AND revoked=0", (r["id"],))["n"] == 0


# temporal knowledge graph ------------------------------------------------------
def test_kg_bitemporal_invalidation_correction_forget_and_scope():
    S, _ = make()
    kg = S.kg
    d = kg.entity("device", "car-17", aliases=["root@10.0.0.17"])
    for v, t in (("ema", 100), ("kalman", 200), ("particle", 150)):
        kg.assert_(d, "value:filter", value=v, source="t", valid_at=t, memory="temporal")
    assert [json.loads(r["value"]) for r in kg.current(d, "value:filter", at=170)] == ["particle"]
    assert [json.loads(r["value"]) for r in kg.current(d, "value:filter")] == ["kalman"]
    assert kg.resolve("ROOT@10.0.0.17")["id"] == d
    e = kg.current(d, "value:filter")[0]
    before = time.time()
    time.sleep(0.01)
    kg.correct(e["id"], value="ema", source="operator", actor="user:ana")
    assert json.loads(kg.current(d, "value:filter")[0]["value"]) == "ema"
    assert json.loads(kg.current(d, "value:filter", known_at=before)[0]["value"]) == "kalman"   # what we believed then
    kg.assert_(d, "note", value="private", source="u", scope="user:ana")
    assert not kg.current(d, "note", scope=["org"]) and kg.current(d, "note", scope=["user:ana"])
    kg.assert_(d, "tmp", value=1, source="u", retention_s=-1)
    assert kg.gc() == 1
    assert kg.forget(entity=d, actor="ana") >= 4 and not kg.resolve("car-17")


def test_journal_detects_tampering_and_migrations_are_idempotent():
    S, _ = make()
    S.journal.append("x", n=1)
    S.journal.append("y", n=2)
    assert S.journal.verify()["ok"]
    S.store.x("UPDATE journal SET prefix=replace(prefix, '\"n\":1', '\"n\":9') WHERE kind='x'")
    assert not S.journal.verify()["ok"]
    assert Store(S.store.path).migrate() == 4      # 4: TWIG Exchange (capsules); re-running changes nothing


def test_ui_rejects_invalid_components():
    from twig.ui import component
    assert component("metrics", items=[{"label": "a", "value": 1}])
    assert component("metrics", items="nope") is None
    assert schema.errors({"a": 1}, schema.obj(["b"], a={"type": "string"})) == ["$.b: required", "$.a: expected string, got int"]


def test_mcp_with_system_exposes_skills_and_gated_intents():
    import io
    from twig.ledger import AuditLog
    from twig.mcp import Server
    S, _ = make()
    srv = Server(S.device("car-0"), audit=AuditLog(os.path.join(tempfile.mkdtemp(), "a.jsonl")), system=S)
    out = io.StringIO()
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "skill_target_flags", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "twig_intent",
                                                                            "arguments": {"text": "is kalman better than ema for filter?"}}}]
    srv.serve(io.StringIO("".join(json.dumps(m) + "\n" for m in msgs)), out)
    r = [json.loads(x) for x in out.getvalue().splitlines()]
    names = {t["name"] for t in r[0]["result"]["tools"]}
    assert "skill_target_flags" in names and "skill_target_set" not in names and "twig_intent" in names
    assert r[1]["result"]["structuredContent"]["untrusted"] is True
    rid = r[2]["result"]["structuredContent"]["id"]
    run = S.engine.drive(rid, 5, sleep=lambda x: None)
    assert run["state"] == "waiting_approval"          # an MCP client cannot start an experiment by itself


def test_http_api_auth_roles_conflicts_pii():
    import urllib.error
    import urllib.request
    from twig.server import serve
    S, _ = make()
    tok, vt = S.identity.add_user("ana", ["approver"]), S.identity.add_user("vic", ["viewer"])
    httpd = serve(S, port=0)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def call(m, p, b=None, t=tok):
        req = urllib.request.Request(base + p, data=json.dumps(b).encode() if b is not None else None, method=m,
                                     headers={"Authorization": "Bearer " + t, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as x:
                return x.status, json.load(x)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)
    try:
        assert call("GET", "/api/me", t="nope")[0] == 401
        assert call("POST", "/api/intent", {"text": "show live status"}, t=vt)[0] == 403
        assert call("POST", "/api/intent", {"text": ""})[0] == 400
        c, r = call("POST", "/api/intent", {"text": "is kalman better than ema for filter?"})
        rid = r["run"]["id"]
        for _ in range(100):
            time.sleep(0.05)
            c, r = call("GET", f"/api/runs/{rid}")
            if r["run"]["state"] == "waiting_approval":
                break
        ap = next(x for x in r["view"]["components"] if x["type"] == "approval")["props"]["id"]
        assert call("POST", f"/api/approvals/{ap}", {"decision": "approve"}, t=vt)[0] == 403
        assert call("POST", f"/api/approvals/{ap}", {"decision": "approve"})[0] == 200
        assert call("POST", f"/api/approvals/{ap}", {"decision": "reject"})[0] == 409
        assert call("POST", f"/api/runs/{rid}/comments", {"text": "call +91 98765 43210 or a@b.co"})[0] == 201
        assert call("GET", f"/api/runs/{rid}")[1]["run"]["comments"][0]["text"] == "call [phone] or [email]"
        assert call("POST", "/api/kill", {"on": True})[0] == 403
        assert call("GET", "/../../etc/passwd")[0] == 404
        with urllib.request.urlopen(base + "/console") as x:
            assert b"Twig console" in x.read() and "default-src 'self'" in x.headers["Content-Security-Policy"]
    finally:
        httpd.shutdown()
        httpd.server_close()
        S.engine.stop()
