"""The CI gate (twig/gate.py): it recomputes from the evidence and never
believes a stored verdict or platform label on its own. Runs on the committed
evidence (QNX VM runs and linux-sim rehearsals) and on edited copies of it."""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from twig import gate  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
EVID = ROOT / "docs" / "evidence"
QNX_DEMOS = [p for p in (EVID / "qnx" / "demo-qnx-x86_64-qemu", EVID / "qnx" / "demo-qnx-aarch64le-qemu") if p.is_dir()]
SIM_DEMO = EVID / "sim" / "demo-linux-sim"
SIM_BENCH = EVID / "sim" / "twigbench-linux-sim"
QNX_BENCH = EVID / "qnx" / "twigbench-qnx-x86_64-qemu"
POLICY = ROOT / "examples" / "twig-gate-policy.json"


def _gate(d, *args):
    g = gate.run(str(d), _policy(*args))
    return g


def _policy(require="any", **over):
    p = gate.load_policy(None)
    p["require_platform"] = require
    for k, v in over.items():
        p[k].update(v)
    return p


def _rules(g, level=None):
    return {f.rule for f in g.findings if level is None or f.level == level}


def _copy(src, tmp_path, name="ev"):
    dst = tmp_path / name
    shutil.copytree(src, dst)
    return dst


# --------------------------------------------------------------- platform --
@pytest.mark.parametrize("d", QNX_DEMOS, ids=lambda p: p.name)
def test_committed_qnx_evidence_passes_with_qnx_required(d, tmp_path):
    assert QNX_DEMOS, "the committed QNX evidence is missing"
    rc = gate.main([str(d), "--require-platform", "qnx", "--policy", str(POLICY), "--json", str(tmp_path / "g.json")])
    out = json.loads((tmp_path / "g.json").read_text())
    assert rc == 0 and out["result"] == "PASS" and out["platform"] == "qnx" and not out["simulation"]
    verdicts = {r["id"]: r["verdict"] for r in out["experiments"]}
    assert verdicts["guard-pf"] == "REJECT_TREATMENT_GUARDRAIL"         # recomputed, and the report agrees
    assert all(r["stored"] == {"report.md": r["verdict"], "report.html": r["verdict"]} for r in out["experiments"])


def test_simulation_never_satisfies_qnx(capsys):
    g = _gate(SIM_DEMO, "qnx")
    assert g.exit_code == 1 and "TG006" in _rules(g, "error") and g.platform == "linux-sim"
    assert _gate(SIM_DEMO, "linux-sim").exit_code == 0 and _gate(SIM_DEMO).exit_code == 0
    # a QNX run does not satisfy a linux-sim requirement either: the requirement is exact
    assert _gate(QNX_DEMOS[0], "linux-sim").exit_code == 1
    # the TwigBench results the same way
    assert _gate(SIM_BENCH, "qnx").exit_code == 1 and _gate(SIM_BENCH, "linux-sim").exit_code == 0
    if QNX_BENCH.is_dir():
        g = _gate(QNX_BENCH, "qnx")
        assert g.exit_code == 0 and g.platform == "qnx"
        # E and K are INCONCLUSIVE in that run: a warning by default, a failure when the policy says so
        assert {f.message.split()[0] for f in g.findings if f.rule == "TG011" and f.level == "warning"} == {"E", "K"}
        assert gate.run(str(QNX_BENCH), _policy("qnx", scenarios={"inconclusive": "fail"})).exit_code == 1
    # through the CLI, as CI runs it
    r = subprocess.run([sys.executable, "-m", "twig", "gate", str(SIM_DEMO), "--require-platform", "qnx"],
                       cwd=ROOT / "host", capture_output=True, text=True)
    assert r.returncode == 1 and "SIMULATION, never QNX evidence" in r.stdout


def test_simulation_relabelled_as_qnx_is_refused(tmp_path):
    d = _copy(SIM_DEMO, tmp_path)
    prov = (d / "provenance.txt").read_text().splitlines()
    (d / "provenance.txt").write_text("\n".join(
        ["platform=qnx" if ln.startswith("platform=") else ln for ln in prov if not ln.startswith("NOTE=")]) + "\n")
    tb = json.loads((d / "twigbench.json").read_text())
    tb["platform"] = "qnx"
    (d / "twigbench.json").write_text(json.dumps(tb))
    for req in ("qnx", "any"):
        g = _gate(d, req)
        assert g.exit_code == 2, req
        bad = [f for f in g.findings if f.rule == "TG005" and f.invalid]
        assert any("provenance.txt says platform=qnx but the ledger says linux-sim" in f.message for f in bad)
        assert any("twigbench.json says platform qnx" in f.message for f in bad)
    # only the NOTE=SIMULATION label removed: still refused
    d2 = _copy(SIM_DEMO, tmp_path, "nolabel")
    (d2 / "provenance.txt").write_text("\n".join(ln for ln in prov if not ln.startswith("NOTE=")) + "\n")
    assert _gate(d2).exit_code == 2

    # a TwigBench summary relabelled the same way
    b = _copy(SIM_BENCH, tmp_path, "bench")
    s = json.loads((b / "summary.json").read_text())
    s.update(platform="qnx", simulation=False, note="Measured on QNX.")
    for v in s["scenarios"]:
        v["platform"] = "qnx"
    (b / "summary.json").write_text(json.dumps(s, indent=2))
    g = _gate(b, "qnx")
    assert g.exit_code == 2 and any(f.rule == "TG005" and f.invalid for f in g.findings)


# ----------------------------------------------------------------- ledger --
def _edit_one_number(events: pathlib.Path) -> int:
    """Change one integer in one ledger line in the middle (scripts/judge.py does the same)."""
    lines = events.read_text().splitlines()
    for j in range(len(lines) // 2, len(lines)):
        d = json.loads(lines[j])
        k = next((k for k, v in d.items() if k not in ("h", "seq") and isinstance(v, int) and not isinstance(v, bool)),
                 None)
        if k:
            d[k] += 1
            lines[j] = json.dumps(d, separators=(",", ":"))
            events.write_text("\n".join(lines) + "\n")
            return j + 1
    raise AssertionError("no integer field")


def test_one_edited_ledger_line_is_exit_2_and_located(tmp_path):
    d = _copy(QNX_DEMOS[0] if QNX_DEMOS else SIM_DEMO, tmp_path)
    line = _edit_one_number(d / "events.jsonl")
    sarif = tmp_path / "out" / "g.sarif"
    rc = gate.main([str(d), "--require-platform", "any", "--sarif", str(sarif), "-q"])
    assert rc == 2
    res = json.loads(sarif.read_text())["runs"][0]["results"]
    hit = [r for r in res if r["ruleId"] == "TG002"]
    assert hit and hit[0]["level"] == "error" and hit[0]["properties"]["evidenceInvalid"]
    loc = hit[0]["locations"][0]["physicalLocation"]
    assert loc["artifactLocation"]["uri"].endswith("events.jsonl") and loc["region"]["startLine"] == line
    # through the CLI too
    r = subprocess.run([sys.executable, "-m", "twig", "gate", str(d)], cwd=ROOT / "host", capture_output=True, text=True)
    assert r.returncode == 2 and "hash chain broken" in r.stdout


def test_anchor_and_stored_results_are_checked(tmp_path):
    d = _copy(SIM_DEMO, tmp_path)
    st = json.loads((d / "final_status.json").read_text().splitlines()[-1])
    st["ledger"]["head"] = "0" * 64
    (d / "final_status.json").write_text(json.dumps(st) + "\n")
    g = _gate(d)
    assert g.exit_code == 2 and any(f.rule == "TG003" and f.invalid for f in g.findings)
    # no anchor at all: a warning by default, a violation when the policy requires one
    (d / "final_status.json").unlink()
    assert _gate(d).exit_code == 0 and "TG003" in _rules(_gate(d), "warning")
    assert gate.run(str(d), _policy(ledger={"missing_anchor": "fail"})).exit_code == 1

    # a stored report that marks the guardrail-tripped treatment shippable is refused (TG007)
    d = _copy(SIM_DEMO, tmp_path, "report")
    md = (d / "report.md").read_text()
    (d / "report.md").write_text(md.replace("**REJECT_TREATMENT_GUARDRAIL**", "**SHIP_TREATMENT**"))
    g = _gate(d)
    bad = [f for f in g.findings if f.rule == "TG007"]
    assert g.exit_code == 2 and bad and bad[0].invalid and "tripped the guardrail" in bad[0].message
    assert bad[0].file == "report.md" and bad[0].line
    # any other stored verdict that disagrees with the recomputation (TG004)
    d = _copy(SIM_DEMO, tmp_path, "verdict")
    (d / "report.md").write_text(md.replace("**SHIP_TREATMENT**", "**KEEP_CONTROL**"))
    g = _gate(d)
    assert g.exit_code == 2 and any(f.rule == "TG004" and f.invalid and "ab-kalman" in f.message for f in g.findings)
    # ledger.json's claimed head must be the recomputed one
    d = _copy(SIM_DEMO, tmp_path, "ledgerjson")
    lj = json.loads((d / "ledger.json").read_text())
    lj["events"] += 1
    (d / "ledger.json").write_text(json.dumps(lj))
    assert _gate(d).exit_code == 2


def test_unreadable_evidence_is_exit_2(tmp_path):
    assert gate.main([str(tmp_path / "missing")]) == 2
    assert gate.main([str(tmp_path)]) == 2                       # empty directory: nothing to gate
    d = _copy(SIM_DEMO, tmp_path)
    (d / "provenance.txt").unlink()
    assert _gate(d).exit_code == 2


# ----------------------------------------------------------------- policy --
def test_policy_limits_are_enforced(tmp_path):
    d = SIM_DEMO
    assert gate.run(str(d), _policy(rollbacks={"max_latency_us": 1000})).exit_code == 1
    g = gate.run(str(d), _policy(rollbacks={"max_latency_us": 1000}))
    f = next(f for f in g.findings if f.rule == "TG009" and f.level == "error")
    ev = json.loads((d / "events.jsonl").read_text().splitlines()[f.line - 1])
    assert ev["ev"] == "rollback_applied" and ev["latency_us"] > 1000      # located at the offending event
    assert gate.run(str(d), _policy(rollbacks={"max_count": 0})).exit_code == 1
    assert gate.run(str(d), _policy(rollbacks={"max_count": 1})).exit_code == 0
    # twigbench's 50 timed rollbacks count once the policy stops ignoring them
    assert gate.run(str(d), _policy(rollbacks={"max_count": 1, "ignore_apps": []})).exit_code == 1
    assert gate.run(str(d), _policy(experiments={"forbidden_verdicts": ["REJECT_TREATMENT_GUARDRAIL"]})).exit_code == 1
    assert gate.run(str(d), _policy(experiments={"expect": {"guard-pf": ["SHIP_TREATMENT"]}})).exit_code == 1
    assert gate.run(str(d), _policy(experiments={"expect": {"no-such-exp": ["SHIP_TREATMENT"]}})).exit_code == 1
    # the example policy passes on the committed runs
    for e in [SIM_DEMO, *QNX_DEMOS]:
        assert gate.main([str(e), "--policy", str(POLICY), "-q"]) == 0, e

    # a policy file with a typo or a bad value cannot loosen the gate: the gate refuses to run
    p = tmp_path / "p.json"
    p.write_text(json.dumps({"rollbacks": {"max_latncy_us": 10}}))
    assert gate.main([str(d), "--policy", str(p)]) == 2
    p.write_text(json.dumps({"experiments": {"forbidden_verdicts": ["SHIPPED"]}}))
    assert gate.main([str(d), "--policy", str(p)]) == 2
    p.write_text(json.dumps({"_comment": "ok", "rollbacks": {"max_count": 0}}))
    assert gate.main([str(d), "--policy", str(p), "-q"]) == 1


def _append_chained(events: pathlib.Path, body: str) -> None:
    """Grow a ledger by one valid line (twigd's rule): the chain and the anchor still verify."""
    lines = events.read_text().splitlines()
    last = json.loads(lines[-1])
    prefix = "{" + f'"t":{last["t"] + 1},"seq":{last["seq"] + 1},' + body
    h = hashlib.sha256((last["h"] + prefix).encode()).hexdigest()
    events.write_text("\n".join(lines + [f'{prefix},"h":"{h}"}}']) + "\n")


def test_twigbench_fail_is_exit_1_and_a_hidden_fail_is_exit_2(tmp_path):
    b = tmp_path / "bench"
    b.mkdir()
    shutil.copytree(SIM_BENCH / "A", b / "A")
    s = json.loads((SIM_BENCH / "summary.json").read_text())
    s["verdicts"] = {"A": "PASS"}
    s["scenarios"] = [v for v in s["scenarios"] if v["scenario"] == "A"]
    (b / "summary.json").write_text(json.dumps(s, indent=2))
    assert _gate(b, "linux-sim").exit_code == 0
    # the ledger honestly records lost telemetry: scenario A's criteria now fail
    _append_chained(b / "A" / "events.jsonl", '"ev":"drop","app":"ecu_thermal","lost":3')
    g = _gate(b, "linux-sim")
    assert g.exit_code == 2 and "TG004" in _rules(g, "error")    # summary.json still says PASS: refused
    s["verdicts"]["A"] = s["scenarios"][0]["verdict"] = "FAIL"
    (b / "summary.json").write_text(json.dumps(s, indent=2))
    v = json.loads((b / "A" / "verdict.json").read_text())
    v["verdict"] = "FAIL"
    (b / "A" / "verdict.json").write_text(json.dumps(v, indent=2))
    g = _gate(b, "linux-sim")
    assert g.exit_code == 1 and "TG011" in _rules(g, "error") and "TG002" in _rules(g, "pass")
    assert g.scenarios[0]["verdict"] == "FAIL"
    # required scenarios
    assert gate.run(str(SIM_BENCH), _policy(scenarios={"required": ["Z"]})).exit_code == 1


# ---------------------------------------------------------------- reports --
def _check_sarif(doc: dict) -> None:
    """The SARIF 2.1.0 shape code scanning needs (structural, without the schema file)."""
    assert doc["version"] == "2.1.0" and "sarif-2.1.0" in doc["$schema"]
    assert isinstance(doc["runs"], list) and len(doc["runs"]) == 1
    run = doc["runs"][0]
    drv = run["tool"]["driver"]
    assert drv["name"] == "twig-gate" and drv["version"]
    ids = [r["id"] for r in drv["rules"]]
    assert len(ids) == len(set(ids)) == len(gate.RULES)
    for r in drv["rules"]:
        assert r["shortDescription"]["text"] and r["fullDescription"]["text"] and r["name"]
        assert r["defaultConfiguration"]["level"] in ("error", "warning", "note")
    for res in run["results"]:
        assert res["ruleId"] in ids and ids[res["ruleIndex"]] == res["ruleId"]
        assert res["level"] in ("error", "warning") and res["message"]["text"]
        assert res["locations"], "code scanning needs a location for every result"
        for loc in res["locations"]:
            pl = loc["physicalLocation"]
            assert pl["artifactLocation"]["uri"]
            if "region" in pl:
                assert isinstance(pl["region"]["startLine"], int) and pl["region"]["startLine"] >= 1
    inv = run["invocations"][0]
    assert isinstance(inv["executionSuccessful"], bool) and inv["exitCode"] in (0, 1, 2)


def test_sarif_junit_json_and_markdown(tmp_path):
    out = tmp_path / "out"
    rc = gate.main([str(SIM_DEMO), "--require-platform", "qnx", "--sarif", str(out / "g.sarif"),
                    "--junit", str(out / "g.xml"), "--json", str(out / "g.json"), "--markdown", str(out / "g.md"), "-q"])
    assert rc == 1
    sarif = json.loads((out / "g.sarif").read_text())
    _check_sarif(sarif)
    levels = {(r["ruleId"], r["level"]) for r in sarif["runs"][0]["results"]}
    assert ("TG006", "error") in levels and ("TG012", "warning") in levels
    root = ET.parse(out / "g.xml").getroot()
    assert root.tag == "testsuites"
    suite = root.find("testsuite")
    cases = suite.findall("testcase")
    assert int(suite.get("tests")) == len(cases) > 5
    assert int(suite.get("failures")) == len([c for c in cases if c.find("failure") is not None]) == 1
    assert int(suite.get("errors")) == 0
    j = json.loads((out / "g.json").read_text())
    assert j["exit_code"] == 1 and j["result"] == "FAIL" and j["simulation"] is True and j["gate"] == gate.GATE
    assert "SIMULATION" in (out / "g.md").read_text()
    # an invalid package: JUnit errors, SARIF still well formed, the run marked unsuccessful
    d = _copy(SIM_DEMO, tmp_path)
    _edit_one_number(d / "events.jsonl")
    gate.main([str(d), "--sarif", str(out / "bad.sarif"), "--junit", str(out / "bad.xml"), "-q"])
    bad = json.loads((out / "bad.sarif").read_text())
    _check_sarif(bad)
    assert bad["runs"][0]["invocations"][0] == {"executionSuccessful": False, "exitCode": 2}
    assert int(ET.parse(out / "bad.xml").getroot().get("errors")) >= 1
    # the passing QNX run: valid SARIF with nothing but warnings
    if QNX_DEMOS:
        gate.main([str(QNX_DEMOS[0]), "--require-platform", "qnx", "--sarif", str(out / "q.sarif"), "-q"])
        q = json.loads((out / "q.sarif").read_text())
        _check_sarif(q)
        assert all(r["level"] == "warning" for r in q["runs"][0]["results"])
