"""Fleet memory, AI-SRE incidents, flag debt, gated rollout, MCP server."""
import io
import json
import os
import random
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from fakes import FakeTwigctl  # noqa: E402
from test_analyze import block  # noqa: E402
from twig import debt, incident, ledger  # noqa: E402
from twig.ledger import AuditLog  # noqa: E402
from twig.mcp import Server  # noqa: E402
from twig.memory import Memory  # noqa: E402
from twig.rollout import Device, rollout  # noqa: E402
from twig.target import Target  # noqa: E402


def experiment(exp="ab1", key="filter", c=0, t=1, gain=-5.0, trips=0, seed=1):
    rng = random.Random(seed)
    ev = [{"ev": "exp_start", "id": exp, "key": key, "control": c, "treatment": t,
           "control_name": "ema", "treatment_name": "kalman"}]
    for i in range(0, 20, 2):
        ev += [block(exp, i, "C", 10 + rng.gauss(0, .3), 400000), block(exp, i + 1, "T", 10 + gain + rng.gauss(0, .3), 400000)]
    ev.append({"ev": "exp_end", "id": exp, "state": "aborted" if trips else "done", "reason": "", "trips": trips})
    return ev


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def verify(p):
    with open(p, encoding="utf-8") as f:
        return ledger.verify(f)


def chained(events):
    lines = ledger.chain([json.dumps(e, separators=(",", ":"))[1:-1] for e in
                          [{"t": 0, "ev": "ledger", "alg": "sha256-chain", "pid": 1}] + events])
    f = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    f.write("\n".join(lines) + "\n")
    f.close()
    return f.name


def mem():
    return Memory(os.path.join(tempfile.mkdtemp(), "m.json"))


# ------------------------------------------------------------------ memory --
def test_memory_remember_recall_decision_forget():
    m = mem()
    new = m.remember(chained(experiment()), "car-17", now=1)
    assert len(new) == 1 and new[0]["verdict"] == "SHIP_TREATMENT"
    assert m.decision("filter", 1)["state"] == "PROVEN"
    assert m.decision("filter", "kalman")["state"] == "PROVEN"
    m.remember(chained(experiment("ab2", trips=1)), "car-42", now=2)
    assert m.decision("filter", 1)["state"] == "BLOCKED"
    m.save()
    m2 = Memory(m.path)
    assert m2.forget(device="car-42") == 1 and m2.decision("filter", 1)["state"] == "PROVEN"
    g = m2.graph()
    assert any(e["rel"] == "ship_treatment" for e in g["edges"])


def test_memory_improve_supersedes_and_finds_conflicts():
    m = mem()
    m.remember(chained(experiment(seed=1)), "a", now=1)
    m.remember(chained(experiment(seed=2)), "a", now=2)
    m.remember(chained(experiment(gain=+5.0, seed=3)), "b", now=3)
    r = m.improve()
    assert r["superseded"] == 1
    assert r["conflicts"] and set(r["conflicts"][0]["verdicts"].values()) == {"SHIP_TREATMENT", "KEEP_CONTROL"}
    assert m.decision("filter", 1)["state"] == "CONFLICTING"


def test_memory_refuses_tampered_evidence():
    p = chained(experiment())
    s = read(p).replace('"trips":0', '"trips":9')
    with open(p, "w", encoding="utf-8") as f:
        f.write(s)
    with pytest.raises(ValueError, match="tampered"):
        mem().remember(p, "x")


# ---------------------------------------------------------------- incident --
def test_incident_predictive_rollback_and_baseline():
    ev = [{"t": 1, "ev": "twigd_start", "version": "x", "name": "twig", "pid": 1},
          {"t": 2, "ev": "client", "state": "up", "app": "sensorfuse", "pid": 9, "slot": 0, "budget_ns": 1500000},
          ] + experiment()[:1] + [
          {"t": 3, "ev": "tail", "app": "sensorfuse", "gen": 2, "n": 12, "mu_ns": 1e6, "beta_ns": 9e4, "budget_ns": 1500000,
           "p_exceed_window": 3e-3, "p_exceed_lo": 2e-3, "breaches_per_hour": 20, "pwcet_1e6_ns": 2.2e6,
           "pwcet_1e9_ns": 2.9e6, "runs_z": 0.1, "independent": 1, "degenerate": 0, "misses_since_change": 0},
          {"t": 4, "ev": "rollback", "app": "sensorfuse", "key": "filter", "from": 1, "to": 0, "window_misses": 0,
           "window_cycles": 50, "misses_since_change": 0, "mode": "predictive", "handler_prio": 50},
          {"t": 5, "ev": "rollback_applied", "app": "sensorfuse", "gen": 3, "detect_us": 0, "latency_us": 900, "before_first_miss": 1},
          {"t": 6, "ev": "baseline_breach", "app": "sensorfuse", "gen": 3, "misses": 4, "cycles": 50},
          {"t": 7, "ev": "drop", "app": "sensorfuse", "lost": 3}]
    r = incident.diagnose(chained(ev))
    kinds = [i["kind"] for i in r["incidents"]]
    assert kinds == ["baseline_breach", "guardrail_rollback", "telemetry_loss"]
    rb = r["incidents"][1]
    assert "kalman" in rb["title"] and "predicted" in rb["cause"] and rb["data"]["before_first_miss"]
    assert len(rb["lines"]) == 3 and r["ledger"]["ok"]


def test_incident_flags_tampering_and_checks_narration_citations():
    p = chained([{"t": 1, "ev": "drop", "app": "x", "lost": 1}])
    replay = read(p).splitlines()[1]
    with open(p, "a", encoding="utf-8") as f:
        f.write(replay + "\n")   # replayed line
    r = incident.diagnose(p)
    assert r["incidents"][0]["kind"] == "evidence_tampered"

    class LLM:
        def complete(self, system, user):
            return "Telemetry was lost [L2] and also [L99]."
    n = incident.narrate(incident.diagnose(chained([{"t": 1, "ev": "drop", "app": "x", "lost": 1}])), LLM(), "Hindi")
    assert n["invalid_line_citations"] == [99]


# -------------------------------------------------------------------- debt --
def test_debt_worklist():
    m = mem()
    m.remember(chained(experiment()), "car-17")
    m.remember(chained(experiment("ab3", key="gate", c=0, t=1, gain=+5.0)), "car-17")
    cat = json.loads(FakeTwigctl()(["twigctl", "flags"]))
    src = os.path.join(os.path.dirname(__file__), "..", "..", "target", "demo")
    r = debt.audit(cat, [src], m)
    kinds = {(i["kind"], i["key"]) for i in r["items"]}
    assert ("rollout_pending", "filter") in kinds          # kalman proven, still ema
    assert ("dead_variant", "gate") in kinds                 # gate=on lost
    assert ("not_running", "ema_alpha") in kinds             # declared in sensorfuse.c, not in this catalog
    assert ("untested_knob", "pf_particles") in kinds
    pend = next(i for i in r["items"] if i["kind"] == "rollout_pending")
    src = os.path.join(os.path.dirname(__file__), "..", "..", "target", "demo", "sensorfuse.c")
    line = next(i for i, ln in enumerate(read(src).splitlines(), 1) if '.key = "filter"' in ln)
    assert pend["where"] and pend["where"][0].endswith(f"sensorfuse.c:{line}")


# ----------------------------------------------------------------- rollout --
class Fleet:
    def __init__(self, n, bad=None):
        self.fakes = {f"d{i}": FakeTwigctl() for i in range(n)}
        self.bad = bad

    def devices(self):
        return [Device(k, Target(v)) for k, v in self.fakes.items()]

    def soak(self, _):
        if self.bad:                               # twigd on that device rolls the flag back
            f = self.fakes[self.bad]._flag("filter")
            if f["value"] == 1:
                f["value"] = 0


def _proven():
    m = mem()
    m.remember(chained(experiment()), "lab")
    return m


def test_rollout_refuses_without_evidence_and_audits():
    fl, a = Fleet(4), AuditLog(os.path.join(tempfile.mkdtemp(), "a.jsonl"))
    r = rollout(fl.devices(), "filter", "kalman", memory=mem(), audit=a, approve=lambda s: True, sleep=fl.soak)
    assert not r["ok"] and "UNPROVEN" in r["error"]
    assert all(f._flag("filter")["value"] == 0 for f in fl.fakes.values())
    assert verify(a.path)["ok"]


def test_rollout_staged_success():
    fl, a = Fleet(8), AuditLog(os.path.join(tempfile.mkdtemp(), "a.jsonl"))
    seen = []
    r = rollout(fl.devices(), "filter", "kalman", stages=(1, 25, 100), memory=_proven(), audit=a,
                approve=lambda s: seen.append(len(s["devices"])) or True, sleep=fl.soak)
    assert r["ok"] and seen == [1, 1, 6]
    assert all(f._flag("filter")["value"] == 1 for f in fl.fakes.values())
    v = verify(a.path)
    assert v["ok"] and v["head"] == r["audit_head"]


def test_rollout_reverts_fleet_when_a_device_guardrail_trips():
    fl = Fleet(8)
    from twig.rollout import order
    second = order(fl.devices(), "filter=kalman")[1].name      # fails in the 25 % stage
    fl.bad = second
    r = rollout(fl.devices(), "filter", "kalman", memory=_proven(),
                audit=AuditLog(os.path.join(tempfile.mkdtemp(), "a.jsonl")), approve=lambda s: True, sleep=fl.soak)
    assert not r["ok"] and r["failed_stage"] == 25 and r["failures"][0]["device"] == second
    assert all(f._flag("filter")["value"] == 0 for f in fl.fakes.values())


def test_rollout_stops_when_human_declines():
    fl = Fleet(4)
    r = rollout(fl.devices(), "filter", "kalman", memory=_proven(),
                audit=AuditLog(os.path.join(tempfile.mkdtemp(), "a.jsonl")),
                approve=lambda s: s["percent"] < 100, sleep=fl.soak)
    assert not r["ok"] and r["stopped"] == "approval declined" and len(r["changed"]) == 1


# --------------------------------------------------------------------- mcp --
def _rpc(server, *msgs):
    out = io.StringIO()
    server.serve(io.StringIO("".join(json.dumps(m) + "\n" for m in msgs)), out)
    return [json.loads(x) for x in out.getvalue().splitlines()]


def test_mcp_read_only_by_default_and_audited():
    a = AuditLog(os.path.join(tempfile.mkdtemp(), "a.jsonl"))
    s = Server(Target(FakeTwigctl()), audit=a, memory=_proven())
    r = _rpc(s, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
             {"jsonrpc": "2.0", "method": "notifications/initialized"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
             {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "twig_flags", "arguments": {}}},
             {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "twig_set", "arguments": {"key": "filter", "value": "kalman"}}},
             {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "twig_decision", "arguments": {"key": "filter", "treatment": "kalman"}}},
             {"jsonrpc": "2.0", "id": 6, "method": "nope"})
    assert len(r) == 6 and r[0]["result"]["serverInfo"]["name"] == "qnx-twig"
    names = {t["name"] for t in r[1]["result"]["tools"]}
    assert "twig_flags" in names and "twig_set" not in names and "twig_clear" not in names
    assert json.loads(r[2]["result"]["content"][0]["text"])["flags"][0]["key"] == "filter"
    assert r[3]["result"]["isError"] and "--allow-writes" in r[3]["result"]["content"][0]["text"]
    assert json.loads(r[4]["result"]["content"][0]["text"])["state"] == "PROVEN"
    assert r[5]["error"]["code"] == -32601
    v = verify(a.path)
    assert v["ok"] and v["events"] == 4   # ledger start + 3 tool calls


def test_mcp_writes_still_subject_to_twigd():
    fake = FakeTwigctl()
    s = Server(Target(fake), allow_writes=True, audit=AuditLog(os.path.join(tempfile.mkdtemp(), "a.jsonl")))
    ok = s.call("twig_set", {"key": "filter", "value": "kalman"})
    bad = s.call("twig_start", {"spec": {"key": "filter", "control": "ema", "treatment": "kalman", "guard": 0}})
    assert not ok["isError"] and fake._flag("filter")["value"] == 1
    assert bad["isError"] and "guardrail cannot be disabled" in bad["content"][0]["text"]
    assert s.call("twig_clear", {"key": "filter"})["isError"]
